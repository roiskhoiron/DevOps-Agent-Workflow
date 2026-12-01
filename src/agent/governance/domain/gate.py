"""Gate aggregate: a pause only a human can resolve ("Selalu berhenti dan tanya", skills/_shared/rules.md).

Invariants:
- a Gate is decided once (approved or rejected), never re-opened;
- the approver is named, and must be one of `allowed_approvers` when that list is set
  (e.g. the "Pemilik DevOps" for owner approval);
- a rejection carries a reason ("Tolak + alasan", skills/request-approval/SKILL.md).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from agent.governance.domain.events import GateApproved, GateRejected, GateRequested
from agent.governance.domain.values import GateKind
from agent.shared.errors import DomainError
from agent.shared.events import DomainEvent


class GateStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(frozen=True)
class Approval:
    approver: str
    approved: bool
    note: str
    decided_at: datetime


class Gate:
    def __init__(self, requested: GateRequested) -> None:
        if not requested.gate_id:
            raise DomainError("Gate butuh gate_id")
        if not requested.reason.strip():
            raise DomainError("Gate butuh alasan (reason)")
        self.gate_id = requested.gate_id
        self.kind = requested.kind
        self.reason = requested.reason
        self.run_id = requested.run_id
        self.ticket_id = requested.ticket_id
        self.allowed_approvers = frozenset(requested.allowed_approvers)
        self.requested_at = requested.occurred_at
        self._status = GateStatus.PENDING
        self._approval: Approval | None = None
        self._pending_events: list[DomainEvent] = []

    @classmethod
    def request(
        cls,
        *,
        gate_id: str,
        kind: GateKind,
        reason: str,
        now: datetime,
        run_id: str | None = None,
        ticket_id: str | None = None,
        allowed_approvers: Iterable[str] = (),
    ) -> Gate:
        event = GateRequested(
            occurred_at=now,
            gate_id=gate_id,
            kind=kind,
            reason=reason,
            run_id=run_id,
            ticket_id=ticket_id,
            allowed_approvers=tuple(sorted(allowed_approvers)),
        )
        gate = cls(event)
        gate._pending_events.append(event)
        return gate

    @classmethod
    def from_events(cls, events: Iterable[DomainEvent]) -> Gate:
        it = iter(events)
        first = next(it, None)
        if not isinstance(first, GateRequested):
            raise DomainError("log Gate harus diawali GateRequested")
        gate = cls(first)
        for event in it:
            if getattr(event, "gate_id", None) != gate.gate_id:
                raise DomainError(f"event untuk Gate lain di log {gate.gate_id}")
            gate._apply(event)
        return gate

    @property
    def status(self) -> GateStatus:
        return self._status

    @property
    def is_pending(self) -> bool:
        return self._status is GateStatus.PENDING

    @property
    def approval(self) -> Approval | None:
        return self._approval

    def pull_events(self) -> list[DomainEvent]:
        events, self._pending_events = self._pending_events, []
        return events

    def approve(self, approver: str, note: str, now: datetime) -> None:
        self._check_decider(approver)
        self._raise(GateApproved(occurred_at=now, gate_id=self.gate_id, approver=approver.strip(), note=note))

    def reject(self, approver: str, note: str, now: datetime) -> None:
        self._check_decider(approver)
        if not note.strip():
            raise DomainError("penolakan Gate wajib menyebut alasan")
        self._raise(GateRejected(occurred_at=now, gate_id=self.gate_id, approver=approver.strip(), note=note))

    def _check_decider(self, approver: str) -> None:
        if not self.is_pending:
            raise DomainError(f"Gate {self.gate_id} sudah diputuskan ({self._status.value})")
        name = approver.strip()
        if not name:
            raise DomainError("keputusan Gate butuh nama penyetuju")
        if self.allowed_approvers and name not in self.allowed_approvers:
            raise DomainError(
                f"{name!r} tidak berwenang memutuskan Gate ini ({sorted(self.allowed_approvers)})"
            )

    def _raise(self, event: DomainEvent) -> None:
        self._apply(event)
        self._pending_events.append(event)

    def _apply(self, event: DomainEvent) -> None:
        if isinstance(event, GateApproved):
            self._status = GateStatus.APPROVED
            self._approval = Approval(event.approver, True, event.note, event.occurred_at)
        elif isinstance(event, GateRejected):
            self._status = GateStatus.REJECTED
            self._approval = Approval(event.approver, False, event.note, event.occurred_at)
        else:
            raise DomainError(f"event tidak dikenal untuk Gate: {type(event).__name__}")
