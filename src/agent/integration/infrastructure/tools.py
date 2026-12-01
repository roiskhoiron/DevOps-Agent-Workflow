"""Tool adapters (ToolPort): read_file, list_dir, search_text, write_file, run_command, ticket_read,
ticket_update.

Each tool has a name, description, JSON schema and executor. The registry validates input against the
schema, resolves paths (symlinks included) to workspace-relative paths for the policy, redacts secrets,
and truncates large output (saying so). Governance decides *whether* a call runs; tools only run it.

Security notes:
- paths are resolved with symlinks before the policy sees them; an escape shows up as `../...` and is
  denied by PathScope;
- run_command never uses a shell, gets a minimal environment (no API keys), and is checked by
  hooks/guard.sh as a second, spec-defined layer before it runs;
- in dry-run, write_file / ticket_update / non-read-only commands are recorded, not performed; previews go
  under .agent/dry-run/.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import jsonschema

from agent.execution.application.ports import ToolAction, ToolInputError, ToolKind, ToolSpec
from agent.execution.domain.values import ToolCall, ToolResult, thaw
from agent.workflow.application.ports import TicketNotFound, TicketPlatformPort

SKIP_DIRS = {".git", ".agent", ".venv", "node_modules", "__pycache__", ".mypy_cache", ".ruff_cache"}
TICKET_STATUSES = ["todo", "in_progress", "ready_to_review", "done"]
PASS_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SSH_AUTH_SOCK", "USER")


@dataclass(frozen=True)
class Workspace:
    root: Path
    workflow_dir: Path
    state_dir: Path

    @classmethod
    def at(cls, root: Path, workflow_dir: Path) -> Workspace:
        r = root.resolve()
        return cls(r, workflow_dir.resolve(), r / ".agent")

    def rel(self, path: str) -> str:
        """Workspace-relative path after resolving symlinks; starts with '..' when it escapes."""
        candidate = Path(path) if os.path.isabs(path) else self.root / path
        return os.path.relpath(candidate.resolve(), self.root).replace(os.sep, "/")

    def expand(self, text: str) -> str:
        """The specs write `$AGENT_WORKFLOW_DIR/bin/...`; there is no shell, so expand it here."""
        w = str(self.workflow_dir)
        return text.replace("${AGENT_WORKFLOW_DIR}", w).replace("$AGENT_WORKFLOW_DIR", w)


class Tool(Protocol):
    spec: ToolSpec

    def action(self, args: Mapping[str, Any]) -> ToolAction: ...

    def run(self, args: Mapping[str, Any], dry_run: bool) -> tuple[str, bool]: ...


def _schema(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


def _spec(name: str, desc: str, kind: ToolKind, props: dict[str, Any], required: list[str]) -> ToolSpec:
    return ToolSpec(name, desc, _schema(props, required), kind)


@dataclass
class ReadFile:
    ws: Workspace
    max_bytes: int = 2_000_000
    spec: ToolSpec = field(init=False)

    def __post_init__(self) -> None:
        self.spec = _spec(
            "read_file", "Baca isi file teks di workspace.", "read", {"path": {"type": "string"}}, ["path"]
        )

    def action(self, args: Mapping[str, Any]) -> ToolAction:
        return ToolAction("read", paths=(self.ws.rel(args["path"]),))

    def run(self, args: Mapping[str, Any], dry_run: bool) -> tuple[str, bool]:
        target = self.ws.root / self.ws.rel(args["path"])
        if not target.is_file():
            return f"bukan file: {args['path']}", True
        with target.open("rb") as fh:
            return fh.read(self.max_bytes).decode("utf-8", errors="replace"), False


@dataclass
class ListDir:
    ws: Workspace
    limit: int = 500
    spec: ToolSpec = field(init=False)

    def __post_init__(self) -> None:
        self.spec = _spec(
            "list_dir", "Daftar isi folder di workspace.", "read", {"path": {"type": "string"}}, ["path"]
        )

    def action(self, args: Mapping[str, Any]) -> ToolAction:
        return ToolAction("read", paths=(self.ws.rel(args["path"]),))

    def run(self, args: Mapping[str, Any], dry_run: bool) -> tuple[str, bool]:
        target = self.ws.root / self.ws.rel(args["path"])
        if not target.is_dir():
            return f"bukan folder: {args['path']}", True
        entries = sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir())
        extra = (
            f"\n[{len(entries) - self.limit} entri lagi tidak ditampilkan]"
            if len(entries) > self.limit
            else ""
        )
        return "\n".join(entries[: self.limit]) + extra, False


@dataclass
class SearchText:
    ws: Workspace
    spec: ToolSpec = field(init=False)

    def __post_init__(self) -> None:
        self.spec = _spec(
            "search_text",
            "Cari pola regex di file teks di bawah sebuah folder (melewati .git, .agent, .venv).",
            "read",
            {
                "pattern": {"type": "string", "minLength": 1},
                "path": {"type": "string"},
                "max_matches": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            ["pattern", "path"],
        )

    def action(self, args: Mapping[str, Any]) -> ToolAction:
        try:
            re.compile(args["pattern"])
        except re.error as exc:
            raise ToolInputError(f"regex tidak valid: {exc}") from exc
        return ToolAction("read", paths=(self.ws.rel(args["path"]),))

    def run(self, args: Mapping[str, Any], dry_run: bool) -> tuple[str, bool]:
        pattern, limit = re.compile(args["pattern"]), int(args.get("max_matches", 100))
        base = self.ws.root / self.ws.rel(args["path"])
        hits: list[str] = []
        files = [base] if base.is_file() else sorted(_walk(base))
        for f in files:
            try:
                data = f.read_bytes()
            except OSError:
                continue
            if b"\x00" in data[:1024]:
                continue  # binary
            for n, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
                if pattern.search(line):
                    hits.append(f"{self.ws.rel(str(f))}:{n}: {line[:300]}")
                    if len(hits) >= limit:
                        return "\n".join(hits) + f"\n[berhenti di {limit} hasil]", False
        return "\n".join(hits) or "(tidak ada yang cocok)", False


def _walk(base: Path) -> Iterable[Path]:
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            yield Path(dirpath) / name


@dataclass
class WriteFile:
    ws: Workspace
    spec: ToolSpec = field(init=False)

    def __post_init__(self) -> None:
        self.spec = _spec(
            "write_file",
            "Tulis (timpa) file teks di workspace. Dalam dry-run hanya dicatat.",
            "write",
            {"path": {"type": "string"}, "content": {"type": "string"}},
            ["path", "content"],
        )

    def action(self, args: Mapping[str, Any]) -> ToolAction:
        return ToolAction("write", paths=(self.ws.rel(args["path"]),))

    def run(self, args: Mapping[str, Any], dry_run: bool) -> tuple[str, bool]:
        rel = self.ws.rel(args["path"])
        content = str(args["content"])
        if dry_run:
            preview = self.ws.state_dir / "dry-run" / "files" / rel
            _write(preview, content)
            return (
                f"dry-run: {rel} tidak ditulis; pratinjau di .agent/dry-run/files/{rel} "
                f"({len(content)} karakter)",
                False,
            )
        _write(self.ws.root / rel, content)
        return f"ditulis: {rel} ({len(content)} karakter)", False


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".agent-tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


@dataclass
class RunCommand:
    ws: Workspace
    guard: Path | None
    dry_run_safe: Callable[[str], bool]  # read-only commands that may run even in dry-run
    default_timeout: int = 120
    spec: ToolSpec = field(init=False)

    def __post_init__(self) -> None:
        self.spec = _spec(
            "run_command",
            "Jalankan satu perintah (tanpa shell) di root workspace. Hanya perintah di allowlist peranmu. "
            "Dalam dry-run, perintah yang mengubah sesuatu hanya dicatat.",
            "execute",
            {
                "command": {"type": "string", "minLength": 1},
                "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 1800},
            },
            ["command"],
        )

    def action(self, args: Mapping[str, Any]) -> ToolAction:
        return ToolAction("execute", command=self.ws.expand(args["command"]))

    def run(self, args: Mapping[str, Any], dry_run: bool) -> tuple[str, bool]:
        command = self.ws.expand(args["command"])
        if dry_run and not self.dry_run_safe(command):
            return f"dry-run: perintah tidak dijalankan: {command}", False
        refused = self._guard(command)
        if refused is not None:
            return f"DITOLAK oleh guard: {refused}", True
        env = {k: os.environ[k] for k in PASS_ENV if k in os.environ}
        env |= {"AGENT_WORKFLOW_DIR": str(self.ws.workflow_dir), "TERM": "dumb"}
        try:
            proc = subprocess.run(
                shlex.split(command),
                cwd=self.ws.root,
                env=env,
                capture_output=True,
                text=True,
                timeout=int(args.get("timeout_seconds", self.default_timeout)),
                check=False,
            )
        except FileNotFoundError:
            return f"perintah tidak ditemukan: {shlex.split(command)[0]}", True
        except subprocess.TimeoutExpired:
            return f"perintah melewati batas waktu: {command}", True
        output = f"$ {command}\nexit {proc.returncode}\n{proc.stdout}{proc.stderr}"
        return output, proc.returncode != 0

    def _guard(self, command: str) -> str | None:
        """hooks/guard.sh as a second layer: the same JSON a harness would send it."""
        if self.guard is None:
            return None
        payload = json.dumps(
            {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(self.ws.root)}
        )
        env = dict(os.environ) | {"AGENT_WORKFLOW_DIR": str(self.ws.workflow_dir)}
        proc = subprocess.run(
            ["bash", str(self.guard)],
            input=payload,
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
            check=False,
        )
        if proc.returncode == 0:
            return None
        return (proc.stderr.strip() or f"guard keluar dengan kode {proc.returncode}").removeprefix(
            "DIBLOKIR oleh guard: "
        )


@dataclass
class TicketRead:
    platform: TicketPlatformPort
    spec: ToolSpec = field(init=False)

    def __post_init__(self) -> None:
        self.spec = _spec(
            "ticket_read",
            "Baca tiket (judul, status, isi).",
            "ticket_read",
            {"ticket": {"type": "string"}},
            ["ticket"],
        )

    def action(self, args: Mapping[str, Any]) -> ToolAction:
        return ToolAction("ticket_read")

    def run(self, args: Mapping[str, Any], dry_run: bool) -> tuple[str, bool]:
        try:
            t = self.platform.read_ticket(args["ticket"])
        except TicketNotFound:
            return f"tiket tidak ditemukan: {args['ticket']}", True
        return f"KODE: {t.ticket_id}\nJudul: {t.title}\nStatus: {t.status}\n\n{t.body}", False


@dataclass
class TicketUpdate:
    platform: TicketPlatformPort
    spec: ToolSpec = field(init=False)

    def __post_init__(self) -> None:
        self.spec = _spec(
            "ticket_update",
            "Komentari tiket dan/atau geser statusnya (Todo, In Progress, Ready To Review; "
            "Done hanya manusia).",
            "ticket_write",
            {
                "ticket": {"type": "string"},
                "status": {"type": "string", "enum": TICKET_STATUSES},
                "comment": {"type": "string", "minLength": 1},
            },
            ["ticket"],
        )

    def action(self, args: Mapping[str, Any]) -> ToolAction:
        if "status" not in args and "comment" not in args:
            raise ToolInputError("isi status dan/atau comment")
        return ToolAction("ticket_write", ticket_status=args.get("status"))

    def run(self, args: Mapping[str, Any], dry_run: bool) -> tuple[str, bool]:
        what = ", ".join(f"{k}={args[k]!r}" for k in ("status", "comment") if k in args)
        if dry_run:
            return f"dry-run: tiket {args['ticket']} tidak diubah ({what})", False
        try:
            if "comment" in args:
                self.platform.comment_ticket(args["ticket"], args["comment"])
            if "status" in args:
                self.platform.move_ticket(args["ticket"], args["status"])
        except TicketNotFound:
            return f"tiket tidak ditemukan: {args['ticket']}", True
        return f"tiket {args['ticket']} diperbarui ({what})", False


class ToolRegistry:
    """ToolPort: schema validation, redaction and truncation around the individual tools."""

    def __init__(
        self, tools: Iterable[Tool], redact: Callable[[str], str], max_output_chars: int = 20_000
    ) -> None:
        self._tools = {t.spec.name: t for t in tools}
        self._redact, self._max = redact, max_output_chars

    def known(self) -> frozenset[str]:
        return frozenset(self._tools)

    def specs(self, names: Iterable[str]) -> tuple[ToolSpec, ...]:
        return tuple(self._tools[n].spec for n in names)

    def describe(self, call: ToolCall) -> ToolAction:
        tool = self._tools.get(call.name)
        if tool is None:
            raise ToolInputError(f"tool tidak dikenal: {call.name}")
        args = thaw(call.input)
        try:
            jsonschema.validate(args, tool.spec.input_schema)
        except jsonschema.ValidationError as exc:
            raise ToolInputError(exc.message) from exc
        return tool.action(args)

    def execute(self, call: ToolCall, *, dry_run: bool) -> ToolResult:
        self.describe(call)  # never run unvalidated input
        content, is_error = self._tools[call.name].run(thaw(call.input), dry_run)
        content = self._redact(content)
        truncated = len(content) > self._max
        if truncated:
            content = (
                content[: self._max]
                + f"\n[keluaran dipotong: {len(content) - self._max} karakter lagi tidak ditampilkan]"
            )
        return ToolResult(call.call_id, content, is_error, truncated)
