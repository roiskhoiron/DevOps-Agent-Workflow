"""Events of the Gate aggregate."""

from __future__ import annotations

from dataclasses import dataclass

from agent.governance.domain.values import GateKind
from agent.shared.events import DomainEvent


@dataclass(frozen=True, kw_only=True)
class GateRequested(DomainEvent):
    gate_id: str
    kind: GateKind
    reason: str
    run_id: str | None
    ticket_id: str | None
    allowed_approvers: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class GateApproved(DomainEvent):
    gate_id: str
    approver: str
    note: str


@dataclass(frozen=True, kw_only=True)
class GateRejected(DomainEvent):
    gate_id: str
    approver: str
    note: str
