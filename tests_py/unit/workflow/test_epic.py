from datetime import UTC, datetime

import pytest

from agent.shared.errors import DomainError
from agent.shared.ids import TicketId
from agent.workflow.domain.epic import Epic, Ticket
from agent.workflow.domain.events import HandoffProduced, TicketMoved
from agent.workflow.domain.flow import FlowStep, SkillFlow
from agent.workflow.domain.values import (
    Actor,
    EpicId,
    Handoff,
    HandoffStatus,
    RetryLimit,
    RoleName,
    TicketStatus,
)

T0 = datetime(2026, 12, 1, 11, 0, tzinfo=UTC)
OPS12, OPS13 = TicketId("OPS-12"), TicketId("OPS-13")
CODER, REVIEWER = RoleName("coder"), RoleName("reviewer")
FLOW = SkillFlow("develop-tiket", (FlowStep("write-runbook", CODER), FlowStep("review-code", REVIEWER)))


def new_epic(*ids: TicketId, status: TicketStatus = TicketStatus.IN_PROGRESS) -> Epic:
    tickets = [Ticket(t, f"judul {t}", status) for t in (ids or (OPS12,))]
    return Epic(EpicId("batch-1"), FLOW, tickets, RetryLimit(2))


def ho(ticket: TicketId = OPS12, skill: str = "write-runbook", role: RoleName = CODER) -> Handoff:
    return Handoff(ticket, skill, role, REVIEWER if role == CODER else None, HandoffStatus.READY, "ok")


def test_epic_needs_unique_tickets() -> None:
    with pytest.raises(DomainError):
        Epic(EpicId("batch-1"), FLOW, [], RetryLimit())
    with pytest.raises(DomainError):
        Epic(EpicId("batch-1"), FLOW, [Ticket(OPS12, "a"), Ticket(OPS12, "b")], RetryLimit())


def test_unknown_ticket_is_rejected() -> None:
    with pytest.raises(DomainError):
        new_epic().ticket(OPS13)


def test_kanban_moves_and_event() -> None:
    epic = new_epic(status=TicketStatus.TODO)
    epic.move_ticket(OPS12, TicketStatus.IN_PROGRESS, Actor.AGENT, T0)
    epic.move_ticket(OPS12, TicketStatus.READY_TO_REVIEW, Actor.AGENT, T0)
    events = epic.pull_events()
    assert all(isinstance(e, TicketMoved) for e in events) and len(events) == 2
    with pytest.raises(DomainError):
        epic.move_ticket(OPS12, TicketStatus.IN_PROGRESS, Actor.AGENT, T0)  # not a kanban move
    epic.move_ticket(OPS12, TicketStatus.TODO, Actor.AGENT, T0)  # rejected by review


def test_skipping_columns_is_not_allowed() -> None:
    epic = new_epic(status=TicketStatus.TODO)
    with pytest.raises(DomainError):
        epic.move_ticket(OPS12, TicketStatus.READY_TO_REVIEW, Actor.AGENT, T0)


def test_only_humans_move_to_done() -> None:
    epic = new_epic(status=TicketStatus.READY_TO_REVIEW)
    with pytest.raises(DomainError):
        epic.move_ticket(OPS12, TicketStatus.DONE, Actor.AGENT, T0)
    epic.move_ticket(OPS12, TicketStatus.DONE, Actor.HUMAN, T0)
    assert epic.ticket(OPS12).status is TicketStatus.DONE


def test_ticket_cannot_be_done_while_gate_pending() -> None:
    epic = new_epic(status=TicketStatus.READY_TO_REVIEW)
    epic.open_gate(OPS12, "gate-1")
    with pytest.raises(DomainError):
        epic.move_ticket(OPS12, TicketStatus.DONE, Actor.HUMAN, T0)
    epic.close_gate(OPS12, "gate-1")
    epic.move_ticket(OPS12, TicketStatus.DONE, Actor.HUMAN, T0)


def test_no_ready_to_review_while_gate_pending() -> None:
    epic = new_epic()
    epic.open_gate(OPS12, "gate-owner")
    with pytest.raises(DomainError):
        epic.move_ticket(OPS12, TicketStatus.READY_TO_REVIEW, Actor.AGENT, T0)


def test_gate_open_close_rules() -> None:
    epic = new_epic()
    epic.open_gate(OPS12, "g1")
    with pytest.raises(DomainError):
        epic.open_gate(OPS12, "g1")
    epic.close_gate(OPS12, "g1")
    with pytest.raises(DomainError):
        epic.close_gate(OPS12, "g1")


def test_handoff_must_match_current_step() -> None:
    epic = new_epic()
    with pytest.raises(DomainError):
        epic.record_handoff(ho(skill="review-code", role=REVIEWER), T0)  # not yet
    epic.record_handoff(ho(), T0)
    assert isinstance(epic.pull_events()[0], HandoffProduced)
    assert epic.advance(OPS12) == FLOW.steps[1]
    epic.record_handoff(ho(skill="review-code", role=REVIEWER), T0)
    assert epic.advance(OPS12) is None and epic.finished
    with pytest.raises(DomainError):
        epic.record_handoff(ho(skill="review-code", role=REVIEWER), T0)  # flow done
    with pytest.raises(DomainError):
        epic.advance(OPS12)


def test_cannot_advance_while_gate_pending() -> None:
    epic = new_epic()
    epic.open_gate(OPS12, "g1")
    with pytest.raises(DomainError):
        epic.advance(OPS12)


def test_retry_limit_escalates_and_resets_on_advance() -> None:
    epic = new_epic()
    assert not epic.record_failed_round(OPS12)
    assert not epic.record_failed_round(OPS12)
    assert epic.record_failed_round(OPS12)  # 3 > 2: escalate
    epic.advance(OPS12)
    assert epic.ticket(OPS12).failed_rounds == 0


def test_excluded_ticket_takes_nothing_and_epic_continues() -> None:
    epic = new_epic(OPS12, OPS13)
    with pytest.raises(DomainError):
        epic.exclude_ticket(OPS12, " ")
    epic.exclude_ticket(OPS12, "butuh jawaban reporter")
    for action in (
        lambda: epic.record_handoff(ho(), T0),
        lambda: epic.advance(OPS12),
        lambda: epic.move_ticket(OPS12, TicketStatus.READY_TO_REVIEW, Actor.AGENT, T0),
        lambda: epic.open_gate(OPS12, "g"),
    ):
        with pytest.raises(DomainError):
            action()
    assert [t.ticket_id for t in epic.active_tickets()] == [OPS13]
    assert epic.current_step(OPS12) is None and not epic.finished


def test_run_is_attached_to_the_current_step_and_released_on_advance_or_failure() -> None:
    epic = new_epic()
    epic.attach_run(OPS12, "run-a")
    with pytest.raises(DomainError):
        epic.attach_run(OPS12, "run-b")  # one Run per step attempt
    epic.record_failed_round(OPS12)
    assert epic.ticket(OPS12).run_id is None
    epic.attach_run(OPS12, "run-b")
    epic.record_handoff(ho(), T0)
    epic.advance(OPS12)
    assert epic.ticket(OPS12).run_id is None
    epic.attach_run(OPS12, "run-c")
    epic.record_handoff(ho(skill="review-code", role=REVIEWER), T0)
    epic.advance(OPS12)
    with pytest.raises(DomainError):
        epic.attach_run(OPS12, "run-d")  # flow finished


def test_failed_rounds_reset_only_after_the_escalation_gate_is_closed() -> None:
    epic = new_epic()
    for _ in range(3):
        epic.record_failed_round(OPS12)
    epic.open_gate(OPS12, "esc-1")
    with pytest.raises(DomainError):
        epic.reset_failed_rounds(OPS12)
    epic.close_gate(OPS12, "esc-1")
    epic.reset_failed_rounds(OPS12)
    assert epic.ticket(OPS12).failed_rounds == 0
