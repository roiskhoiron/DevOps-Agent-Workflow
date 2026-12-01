"""Gate use cases: RequestGate, ApproveGate, RejectGate, and a read-only GateQuery."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from agent.governance.domain.gate import Gate, GateStatus
from agent.governance.domain.values import GateKind
from agent.shared.clock import Clock
from agent.shared.errors import DomainError
from agent.shared.events import DomainEvent


class GateRepository(Protocol):
    def append(self, gate_id: str, events: Sequence[DomainEvent]) -> None: ...

    def load(self, gate_id: str) -> list[DomainEvent]: ...

    def exists(self, gate_id: str) -> bool: ...

    def list_ids(self) -> list[str]: ...


@dataclass(frozen=True)
class GateView:
    gate_id: str
    kind: str
    status: str
    reason: str
    run_id: str | None
    ticket_id: str | None
    approver: str | None = None
    note: str = ""

    @property
    def pending(self) -> bool:
        return self.status == GateStatus.PENDING.value

    @property
    def approved(self) -> bool:
        return self.status == GateStatus.APPROVED.value


def _view(gate: Gate) -> GateView:
    a = gate.approval
    return GateView(
        gate.gate_id,
        gate.kind.value,
        gate.status.value,
        gate.reason,
        gate.run_id,
        gate.ticket_id,
        a.approver if a else None,
        a.note if a else "",
    )


@dataclass
class RequestGate:
    """Open a Gate. Implements execution's GateRequester port."""

    gates: GateRepository
    clock: Clock
    new_id: Callable[[], str]
    approvers: Mapping[str, Sequence[str]]  # gate kind -> who may decide (empty = anyone named)

    def request_gate(
        self, *, kind: str, reason: str, run_id: str, ticket_id: str | None, gate_id: str | None = None
    ) -> str:
        gid = gate_id or self.new_id()
        if self.gates.exists(gid):
            raise DomainError(f"Gate {gid} sudah ada")
        gate = Gate.request(
            gate_id=gid,
            kind=GateKind(kind),
            reason=reason,
            now=self.clock.now(),
            run_id=run_id or None,
            ticket_id=ticket_id,
            allowed_approvers=self.approvers.get(kind, ()),
        )
        self.gates.append(gid, gate.pull_events())
        return gid


@dataclass
class GateQuery:
    gates: GateRepository

    def get(self, gate_id: str) -> GateView | None:
        if not self.gates.exists(gate_id):
            return None
        return _view(Gate.from_events(self.gates.load(gate_id)))

    def pending(self) -> list[GateView]:
        views = (self.get(g) for g in self.gates.list_ids())
        return [v for v in views if v is not None and v.pending]


@dataclass
class ApproveGate:
    gates: GateRepository
    clock: Clock

    def execute(self, gate_id: str, approver: str, note: str = "") -> GateView:
        gate = _load(self.gates, gate_id)
        gate.approve(approver, note, self.clock.now())
        self.gates.append(gate_id, gate.pull_events())
        return _view(gate)


@dataclass
class RejectGate:
    gates: GateRepository
    clock: Clock

    def execute(self, gate_id: str, approver: str, note: str) -> GateView:
        gate = _load(self.gates, gate_id)
        gate.reject(approver, note, self.clock.now())
        self.gates.append(gate_id, gate.pull_events())
        return _view(gate)


def _load(gates: GateRepository, gate_id: str) -> Gate:
    if not gates.exists(gate_id):
        raise DomainError(f"Gate {gate_id} tidak ditemukan")
    return Gate.from_events(gates.load(gate_id))
