"""In-memory adapters and a scripted fake model for application-layer tests."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from agent.execution.application.ports import (
    ModelError,
    ModelRequest,
    ModelResponse,
    ToolAction,
    ToolInputError,
    ToolSpec,
)
from agent.execution.domain.values import TokenUsage, ToolCall, ToolResult
from agent.shared.events import DomainEvent
from agent.shared.ids import RunId


class StepClock:
    def __init__(self) -> None:
        self._t = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

    def now(self) -> datetime:
        self._t += timedelta(seconds=1)
        return self._t


class MemoryRuns:
    def __init__(self) -> None:
        self.logs: dict[str, list[DomainEvent]] = {}

    def append(self, run_id: RunId, events: Sequence[DomainEvent]) -> None:
        self.logs.setdefault(str(run_id), []).extend(events)

    def load(self, run_id: RunId) -> list[DomainEvent]:
        return list(self.logs[str(run_id)])

    def exists(self, run_id: RunId) -> bool:
        return str(run_id) in self.logs

    def list_ids(self) -> list[RunId]:
        return [RunId(r) for r in self.logs]


class MemoryGates:
    def __init__(self) -> None:
        self.logs: dict[str, list[DomainEvent]] = {}

    def append(self, gate_id: str, events: Sequence[DomainEvent]) -> None:
        self.logs.setdefault(gate_id, []).extend(events)

    def load(self, gate_id: str) -> list[DomainEvent]:
        return list(self.logs[gate_id])

    def exists(self, gate_id: str) -> bool:
        return gate_id in self.logs

    def list_ids(self) -> list[str]:
        return list(self.logs)


class Counter:
    def __init__(self, prefix: str = "gate") -> None:
        self.n, self.prefix = 0, prefix

    def __call__(self) -> str:
        self.n += 1
        return f"{self.prefix}-{self.n:03d}"


def say(text: str = "", *calls: tuple[str, dict[str, Any]], tokens: int = 10) -> ModelResponse:
    """A scripted model turn. Call ids are assigned by ScriptedModel."""
    return ModelResponse(
        text,
        tuple(ToolCall("?", n, i) for n, i in calls),
        TokenUsage(tokens, 0),
        "tool_use" if calls else "end_turn",
    )


Turn = ModelResponse | Callable[[ModelRequest], ModelResponse] | Exception


@dataclass
class ScriptedModel:
    """Returns the scripted turns in order; records every request. Not a mock of a provider."""

    turns: list[Turn]
    requests: list[ModelRequest] = field(default_factory=list)

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        if not self.turns:
            raise ModelError("script habis", transient=False)
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        response = turn(request) if callable(turn) else turn
        n = len(self.requests)
        calls = tuple(ToolCall(f"call-{n}-{i}", c.name, c.input) for i, c in enumerate(response.tool_calls))
        return ModelResponse(response.text, calls, response.usage, response.stop)


SCHEMAS: dict[str, tuple[str, list[str]]] = {
    "read_file": ("read", ["path"]),
    "write_file": ("write", ["path", "content"]),
    "run_command": ("execute", ["command"]),
    "ticket_read": ("ticket_read", ["ticket"]),
    "ticket_update": ("ticket_write", ["ticket", "status"]),
    "explode": ("read", ["path"]),
}


@dataclass
class FakeTools:
    files: dict[str, str] = field(default_factory=dict)
    executed: list[tuple[str, bool]] = field(default_factory=list)  # (tool, dry_run)

    def known(self) -> frozenset[str]:
        return frozenset(SCHEMAS)

    def specs(self, names: Iterable[str]) -> tuple[ToolSpec, ...]:
        out = []
        for n in names:
            kind, req = SCHEMAS[n]
            out.append(ToolSpec(n, f"fake {n}", {"type": "object", "required": req}, kind))  # type: ignore[arg-type]
        return tuple(out)

    def describe(self, call: ToolCall) -> ToolAction:
        if call.name not in SCHEMAS:
            raise ToolInputError(f"tool tidak dikenal: {call.name}")
        kind, req = SCHEMAS[call.name]
        missing = [k for k in req if k not in call.input]
        if missing:
            raise ToolInputError(f"field wajib hilang: {missing}")
        return ToolAction(
            kind,  # type: ignore[arg-type]
            paths=(str(call.input["path"]),) if "path" in call.input else (),
            command=call.input.get("command"),
            ticket_status=call.input.get("status"),
        )

    def execute(self, call: ToolCall, *, dry_run: bool) -> ToolResult:
        self.executed.append((call.name, dry_run))
        if call.name == "explode":
            raise RuntimeError("disk penuh")
        if call.name == "read_file":
            return ToolResult(call.call_id, self.files.get(str(call.input["path"]), "(kosong)"))
        if call.name == "write_file" and not dry_run:
            self.files[str(call.input["path"])] = str(call.input["content"])
        return ToolResult(call.call_id, f"ok {call.name}" + (" (dry-run)" if dry_run else ""))


# --- workflow fakes ---------------------------------------------------------------------------------

from agent.workflow.application.ports import TicketData, TicketNotFound  # noqa: E402
from agent.workflow.domain.epic import Epic  # noqa: E402
from agent.workflow.domain.values import EpicId  # noqa: E402


class MemoryEpics:
    def __init__(self) -> None:
        self.epics: dict[str, Epic] = {}
        self.events: list[DomainEvent] = []

    def save(self, epic: Epic) -> None:
        self.events.extend(epic.pull_events())
        self.epics[str(epic.epic_id)] = epic

    def load(self, epic_id: EpicId) -> Epic:
        return self.epics[str(epic_id)]

    def exists(self, epic_id: EpicId) -> bool:
        return str(epic_id) in self.epics

    def list_ids(self) -> list[EpicId]:
        return [EpicId(e) for e in self.epics]


class MemoryTickets:
    def __init__(self, **tickets: tuple[str, str]) -> None:  # KODE=(title, status)
        self.data = {
            k.replace("_", "-"): TicketData(k.replace("_", "-"), t, f"isi {t}", s)
            for k, (t, s) in tickets.items()
        }
        self.comments: list[tuple[str, str]] = []

    def read_ticket(self, ticket_id: str) -> TicketData:
        if ticket_id not in self.data:
            raise TicketNotFound(ticket_id)
        return self.data[ticket_id]

    def search_tickets(self, query: str) -> list[TicketData]:
        return [t for t in self.data.values() if query.lower() in t.title.lower()]

    def comment_ticket(self, ticket_id: str, text: str) -> None:
        self.comments.append((ticket_id, text))

    def move_ticket(self, ticket_id: str, status: str) -> None:
        t = self.data[ticket_id]
        self.data[ticket_id] = TicketData(t.ticket_id, t.title, t.body, status)


class MemoryDocs:
    def __init__(self) -> None:
        self.docs: dict[str, str] = {}

    def publish(self, path: str, content: str) -> str:
        self.docs[path] = content
        return f"docs/{path}"

    def read(self, path: str) -> str:
        return self.docs[path]


@dataclass
class RoleModel:
    """Scripted turns per role; the role is read from the system prompt ("# Peranmu: <role>")."""

    scripts: dict[str, list[Turn]]
    requests: list[ModelRequest] = field(default_factory=list)

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        role = request.system.split("# Peranmu: ", 1)[1].split("\n", 1)[0].strip()
        turns = self.scripts.get(role) or []
        if not turns:
            raise ModelError(f"tidak ada skrip untuk peran {role}", transient=False)
        turn = turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        response = turn(request) if callable(turn) else turn
        n = len(self.requests)
        calls = tuple(ToolCall(f"call-{n}-{i}", c.name, c.input) for i, c in enumerate(response.tool_calls))
        return ModelResponse(response.text, calls, response.usage, response.stop)


class PrefixIds:
    """new_id(prefix) -> '<prefix>-<n>', like the real generator but deterministic."""

    def __init__(self) -> None:
        self.n = 0

    def __call__(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}-{self.n}"
