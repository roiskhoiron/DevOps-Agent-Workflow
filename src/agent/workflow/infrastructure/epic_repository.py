"""File EpicRepository: .agent/epics/<epic_id>/epic.json (snapshot, atomic) + events.jsonl."""

from __future__ import annotations

import json
from pathlib import Path

from agent.integration.infrastructure.codec import EventCodec, decode_as, encode
from agent.integration.infrastructure.jsonl import (
    append_jsonl,
    events_of,
    read_jsonl,
    safe_name,
    write_atomic,
)
from agent.shared.errors import DomainError
from agent.shared.events import DomainEvent
from agent.shared.ids import TicketId
from agent.workflow.domain import events as epic_events
from agent.workflow.domain.epic import Epic, Ticket
from agent.workflow.domain.flow import SkillFlow
from agent.workflow.domain.values import EpicId, Handoff, RetryLimit, TicketStatus

EPIC_CODEC = EventCodec(events_of(epic_events))


class FileEpicRepository:
    """Snapshot of the Epic aggregate (self-contained: includes its flow) plus its event log."""

    def __init__(self, state_dir: Path) -> None:
        self.root = state_dir / "epics"

    def _dir(self, epic_id: EpicId) -> Path:
        return self.root / safe_name(str(epic_id))

    def save(self, epic: Epic) -> None:
        d = self._dir(epic.epic_id)
        append_jsonl(d / "events.jsonl", (EPIC_CODEC.to_record(e) for e in epic.pull_events()))
        snapshot = {
            "epic_id": str(epic.epic_id),
            "retry_limit": epic.retry_limit.max_failed_rounds,
            "flow": encode(epic.flow),
            "tickets": [
                {
                    "ticket_id": t.ticket_id.value,
                    "title": t.title,
                    "status": t.status.value,
                    "position": t.position,
                    "run_id": t.run_id,
                    "failed_rounds": t.failed_rounds,
                    "pending_gates": sorted(t.pending_gates),
                    "handoffs": [encode(h) for h in t.handoffs],
                    "excluded_reason": t.excluded_reason,
                }
                for t in epic.tickets
            ],
        }
        write_atomic(d / "epic.json", json.dumps(snapshot, ensure_ascii=False, indent=2))

    def load(self, epic_id: EpicId) -> Epic:
        path = self._dir(epic_id) / "epic.json"
        if not path.exists():
            raise DomainError(f"Epic {epic_id} tidak ditemukan")
        data = json.loads(path.read_text(encoding="utf-8"))
        flow = decode_as(SkillFlow, data["flow"])
        tickets = []
        for raw in data["tickets"]:
            t = Ticket(TicketId(raw["ticket_id"]), raw["title"], TicketStatus(raw["status"]))
            t.position, t.run_id, t.failed_rounds = raw["position"], raw["run_id"], raw["failed_rounds"]
            t.pending_gates = set(raw["pending_gates"])
            t.handoffs = [decode_as(Handoff, h) for h in raw["handoffs"]]
            t.excluded_reason = raw["excluded_reason"]
            tickets.append(t)
        return Epic(EpicId(data["epic_id"]), flow, tickets, RetryLimit(data["retry_limit"]))

    def exists(self, epic_id: EpicId) -> bool:
        return (self._dir(epic_id) / "epic.json").exists()

    def list_ids(self) -> list[EpicId]:
        return sorted((EpicId(p.parent.name) for p in self.root.glob("*/epic.json")), key=str)

    def events(self, epic_id: EpicId) -> list[DomainEvent]:
        return [EPIC_CODEC.from_record(r) for r in read_jsonl(self._dir(epic_id) / "events.jsonl")]
