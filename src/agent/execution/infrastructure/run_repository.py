"""File RunRepository: .agent/runs/<run_id>/events.jsonl, append-only. Run state is rebuilt from it."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from agent.execution.domain import events as run_events
from agent.integration.infrastructure.codec import EventCodec
from agent.integration.infrastructure.jsonl import append_jsonl, events_of, read_jsonl, safe_name
from agent.shared.errors import DomainError
from agent.shared.events import DomainEvent
from agent.shared.ids import RunId

RUN_CODEC = EventCodec(events_of(run_events))


class FileRunRepository:
    def __init__(self, state_dir: Path) -> None:
        self.root = state_dir / "runs"

    def _log(self, run_id: RunId) -> Path:
        return self.root / safe_name(str(run_id)) / "events.jsonl"

    def append(self, run_id: RunId, events: Sequence[DomainEvent]) -> None:
        append_jsonl(self._log(run_id), (RUN_CODEC.to_record(e) for e in events))

    def load(self, run_id: RunId) -> list[DomainEvent]:
        records = read_jsonl(self._log(run_id))
        if not records:
            raise DomainError(f"Run {run_id} tidak ditemukan")
        return [RUN_CODEC.from_record(r) for r in records]

    def exists(self, run_id: RunId) -> bool:
        return self._log(run_id).exists()

    def list_ids(self) -> list[RunId]:
        return sorted((RunId(p.parent.name) for p in self.root.glob("*/events.jsonl")), key=str)
