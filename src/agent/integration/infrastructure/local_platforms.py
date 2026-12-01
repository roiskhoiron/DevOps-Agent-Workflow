"""Local, file-based ticket and docs platforms (the specs' "manual" ticket platform and default `repo`
docs platform). Used until a real platform adapter is configured.

Tickets: docs/tickets/<KODE>/tiket.md (optional YAML frontmatter: title, status). The kanban status the
runtime sets and comments live in .agent/tickets/ (state, gitignored), so ticket files stay human-owned.
Docs:    published under docs/ in the workspace; in dry-run under .agent/dry-run/docs/.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import yaml

from agent.integration.infrastructure.jsonl import write_atomic
from agent.shared.errors import DomainError
from agent.shared.ids import TicketId
from agent.workflow.application.ports import TicketData, TicketNotFound

STATUSES = ("todo", "in_progress", "ready_to_review", "done")


def split_frontmatter(text: str) -> tuple[dict[str, object], str]:
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            meta = yaml.safe_load(text[4:end]) or {}
            if isinstance(meta, dict):
                return meta, text[end + 5 :]
    return {}, text


class LocalTicketPlatform:
    def __init__(self, workspace: Path, state_dir: Path) -> None:
        self.tickets_dir = workspace / "docs" / "tickets"
        self.state = state_dir / "tickets"

    def _file(self, ticket_id: str) -> Path:
        TicketId(ticket_id)  # validates the KODE (no path tricks)
        return self.tickets_dir / ticket_id / "tiket.md"

    def read_ticket(self, ticket_id: str) -> TicketData:
        path = self._file(ticket_id)
        if not path.is_file():
            raise TicketNotFound(f"{ticket_id}: tidak ada {path}")
        meta, body = split_frontmatter(path.read_text(encoding="utf-8"))
        title = str(
            meta.get("title") or next((ln[2:] for ln in body.splitlines() if ln.startswith("# ")), ticket_id)
        )
        state_file = self.state / f"{ticket_id}.json"
        status = str(meta.get("status") or "todo")
        if state_file.exists():
            status = json.loads(state_file.read_text(encoding="utf-8"))["status"]
        if status not in STATUSES:
            raise DomainError(
                f"{ticket_id}: status tidak dikenal {status!r} (pilihan: {', '.join(STATUSES)})"
            )
        return TicketData(ticket_id, title.strip(), body.strip(), status)

    def search_tickets(self, query: str) -> list[TicketData]:
        out = []
        for path in sorted(self.tickets_dir.glob("*/tiket.md")):
            try:
                t = self.read_ticket(path.parent.name)
            except (DomainError, TicketNotFound):
                continue
            if query.lower() in f"{t.title}\n{t.body}".lower():
                out.append(t)
        return out

    def comment_ticket(self, ticket_id: str, text: str) -> None:
        self.read_ticket(ticket_id)
        path = self.state / f"{ticket_id}.comments.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"\n## {datetime.now(UTC).isoformat(timespec='seconds')}\n{text}\n")

    def move_ticket(self, ticket_id: str, status: str) -> None:
        self.read_ticket(ticket_id)
        if status not in STATUSES:
            raise DomainError(f"status tidak dikenal: {status!r}")
        write_atomic(self.state / f"{ticket_id}.json", json.dumps({"status": status}))


class LocalDocsPlatform:
    def __init__(self, workspace: Path, state_dir: Path, *, dry_run: bool) -> None:
        self.root = (state_dir / "dry-run" / "docs") if dry_run else (workspace / "docs")
        self.workspace = workspace

    def _path(self, path: str) -> Path:
        parts = Path(path).parts
        if not path or Path(path).is_absolute() or ".." in parts:
            raise DomainError(f"path dokumen harus relatif di dalam docs/: {path!r}")
        return self.root / path

    def publish(self, path: str, content: str) -> str:
        target = self._path(path)
        write_atomic(target, content)
        return str(target.relative_to(self.workspace))

    def read(self, path: str) -> str:
        return self._path(path).read_text(encoding="utf-8")
