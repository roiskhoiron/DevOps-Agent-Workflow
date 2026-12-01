from datetime import UTC, datetime

import pytest

from agent.governance.domain.events import GateApproved, GateRejected, GateRequested
from agent.governance.domain.gate import Gate, GateStatus
from agent.governance.domain.values import GateKind
from agent.shared.errors import DomainError

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def owner_gate() -> Gate:
    return Gate.request(
        gate_id="gate-ops-12-owner",
        kind=GateKind.OWNER_APPROVAL,
        reason="persetujuan pemilik DevOps sebelum PR siap review",
        now=T0,
        run_id="run-ops-12",
        ticket_id="OPS-12",
        allowed_approvers=["sari"],
    )


def test_request_emits_event_and_is_pending() -> None:
    gate = owner_gate()
    assert [type(e) for e in gate.pull_events()] == [GateRequested]
    assert gate.is_pending and gate.approval is None


def test_request_needs_id_and_reason() -> None:
    with pytest.raises(DomainError):
        Gate.request(gate_id="", kind=GateKind.ESCALATION, reason="x", now=T0)
    with pytest.raises(DomainError):
        Gate.request(gate_id="g1", kind=GateKind.ESCALATION, reason="  ", now=T0)


def test_only_allowed_approver_decides() -> None:
    gate = owner_gate()
    with pytest.raises(DomainError):
        gate.approve("budi", "", T0)
    with pytest.raises(DomainError):
        gate.approve("   ", "", T0)
    gate.approve("sari", "setuju", T0)
    assert gate.status is GateStatus.APPROVED and gate.approval is not None
    assert gate.approval.approver == "sari" and gate.approval.approved


def test_anyone_named_may_decide_when_no_approver_list() -> None:
    gate = Gate.request(gate_id="g1", kind=GateKind.RISKY_CHANGE, reason="restart nginx", now=T0)
    gate.approve("budi", "", T0)
    assert gate.status is GateStatus.APPROVED


def test_rejection_requires_reason() -> None:
    gate = owner_gate()
    with pytest.raises(DomainError):
        gate.reject("sari", "  ", T0)
    gate.reject("sari", "rollback belum jelas", T0)
    assert gate.status is GateStatus.REJECTED and gate.approval is not None and not gate.approval.approved


def test_decided_once() -> None:
    gate = owner_gate()
    gate.approve("sari", "", T0)
    with pytest.raises(DomainError):
        gate.reject("sari", "berubah pikiran", T0)
    with pytest.raises(DomainError):
        gate.approve("sari", "", T0)


def test_rebuild_from_events() -> None:
    gate = owner_gate()
    gate.reject("sari", "kurang uji rollback", T0)
    log = gate.pull_events()
    assert [type(e) for e in log] == [GateRequested, GateRejected]
    rebuilt = Gate.from_events(log)
    assert rebuilt.status is GateStatus.REJECTED and rebuilt.ticket_id == "OPS-12"
    with pytest.raises(DomainError):
        Gate.from_events([GateApproved(occurred_at=T0, gate_id="x", approver="a", note="")])
    with pytest.raises(DomainError):
        Gate.from_events([log[0], GateApproved(occurred_at=T0, gate_id="other", approver="sari", note="")])
