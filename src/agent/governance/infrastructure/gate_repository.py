"""File GateRepository: .agent/gates/<gate_id>.jsonl, append-only."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from agent.governance.domain import events as gate_events
from agent.integration.infrastructure.codec import EventCodec
from agent.integration.infrastructure.jsonl import append_jsonl, events_of, read_jsonl, safe_name
from agent.shared.events import DomainEvent

GATE_CODEC = EventCodec(events_of(gate_events))


class FileGateRepository:
    def __init__(self, state_dir: Path) -> None:
        self.root = state_dir / "gates"

    def _log(self, gate_id: str) -> Path:
        return self.root / f"{safe_name(gate_id)}.jsonl"

    def append(self, gate_id: str, events: Sequence[DomainEvent]) -> None:
        append_jsonl(self._log(gate_id), (GATE_CODEC.to_record(e) for e in events))

    def load(self, gate_id: str) -> list[DomainEvent]:
        return [GATE_CODEC.from_record(r) for r in read_jsonl(self._log(gate_id))]

    def exists(self, gate_id: str) -> bool:
        return bool(read_jsonl(self._log(gate_id)))

    def list_ids(self) -> list[str]:
        return sorted(p.stem for p in self.root.glob("*.jsonl"))
