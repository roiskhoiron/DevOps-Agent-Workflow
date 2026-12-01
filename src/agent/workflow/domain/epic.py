"""Epic aggregate root (a batch of tickets run under one SkillFlow). Owns its Tickets.

Invariants:
- an Epic has at least one Ticket and ticket ids are unique;
- a Ticket moves only along the kanban (Todo -> In Progress -> Ready To Review -> Done/Todo);
- only a human moves a Ticket to Done, and never while a Gate is pending;
- a Ticket does not reach Ready To Review, or advance in the flow, while a Gate is pending;
- an excluded Ticket ("dikeluarkan dari batch") takes no more handoffs, moves or steps.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from agent.shared.errors import DomainError
from agent.shared.events import DomainEvent
from agent.shared.ids import TicketId
from agent.workflow.domain.events import HandoffProduced, TicketMoved
from agent.workflow.domain.flow import FlowStep, SkillFlow
from agent.workflow.domain.values import Actor, EpicId, Handoff, RetryLimit, TicketStatus

S = TicketStatus
ALLOWED_MOVES = {
    (S.TODO, S.IN_PROGRESS),
    (S.IN_PROGRESS, S.READY_TO_REVIEW),
    (S.READY_TO_REVIEW, S.TODO),  # rejected by review (rilis-tiket 3a)
    (S.READY_TO_REVIEW, S.DONE),
}
BLOCKED_WHILE_GATE_PENDING = {S.READY_TO_REVIEW, S.DONE}


class Ticket:
    """Entity inside the Epic. Change it only through the Epic."""

    def __init__(self, ticket_id: TicketId, title: str, status: TicketStatus = S.TODO) -> None:
        self.ticket_id = ticket_id
        self.title = title
        self.status = status
        self.position = 0  # index of the current FlowStep
        self.run_id: str | None = None  # Run working on the current step
        self.failed_rounds = 0
        self.pending_gates: set[str] = set()
        self.handoffs: list[Handoff] = []
        self.excluded_reason: str | None = None

    @property
    def excluded(self) -> bool:
        return self.excluded_reason is not None

    @property
    def has_pending_gate(self) -> bool:
        return bool(self.pending_gates)


class Epic:
    def __init__(
        self, epic_id: EpicId, flow: SkillFlow, tickets: Iterable[Ticket], retry_limit: RetryLimit
    ) -> None:
        self.epic_id = epic_id
        self.flow = flow
        self.retry_limit = retry_limit
        self._tickets: dict[TicketId, Ticket] = {}
        for t in tickets:
            if t.ticket_id in self._tickets:
                raise DomainError(f"tiket ganda dalam Epic: {t.ticket_id}")
            self._tickets[t.ticket_id] = t
        if not self._tickets:
            raise DomainError("Epic butuh minimal satu tiket")
        self._pending_events: list[DomainEvent] = []

    # --- queries ---
    @property
    def tickets(self) -> tuple[Ticket, ...]:
        return tuple(self._tickets.values())

    def ticket(self, ticket_id: TicketId) -> Ticket:
        try:
            return self._tickets[ticket_id]
        except KeyError:
            raise DomainError(f"tiket {ticket_id} bukan bagian dari Epic {self.epic_id}") from None

    def current_step(self, ticket_id: TicketId) -> FlowStep | None:
        t = self.ticket(ticket_id)
        return None if t.excluded or t.position >= len(self.flow) else self.flow.step_at(t.position)

    def active_tickets(self) -> tuple[Ticket, ...]:
        """Tickets still moving through the flow."""
        return tuple(t for t in self._tickets.values() if not t.excluded and t.position < len(self.flow))

    @property
    def finished(self) -> bool:
        return not self.active_tickets()

    def pull_events(self) -> list[DomainEvent]:
        events, self._pending_events = self._pending_events, []
        return events

    # --- commands ---
    def move_ticket(self, ticket_id: TicketId, to: TicketStatus, actor: Actor, now: datetime) -> None:
        t = self._active(ticket_id)
        if (t.status, to) not in ALLOWED_MOVES:
            raise DomainError(
                f"{ticket_id}: {t.status.value} -> {to.value} bukan perpindahan kanban yang sah"
            )
        if to is S.DONE and actor is not Actor.HUMAN:
            raise DomainError(f"{ticket_id}: hanya manusia yang memindah tiket ke Done")
        if to in BLOCKED_WHILE_GATE_PENDING and t.has_pending_gate:
            raise DomainError(f"{ticket_id}: masih ada Gate tertunda {sorted(t.pending_gates)}")
        event = TicketMoved(
            occurred_at=now,
            epic_id=str(self.epic_id),
            ticket_id=str(ticket_id),
            from_status=t.status,
            to_status=to,
            actor=actor.value,
        )
        t.status = to
        self._pending_events.append(event)

    def open_gate(self, ticket_id: TicketId, gate_id: str) -> None:
        t = self._active(ticket_id)
        if gate_id in t.pending_gates:
            raise DomainError(f"{ticket_id}: Gate {gate_id} sudah terbuka")
        t.pending_gates.add(gate_id)

    def close_gate(self, ticket_id: TicketId, gate_id: str) -> None:
        t = self.ticket(ticket_id)
        if gate_id not in t.pending_gates:
            raise DomainError(f"{ticket_id}: Gate {gate_id} tidak sedang terbuka")
        t.pending_gates.remove(gate_id)

    def record_handoff(self, handoff: Handoff, now: datetime) -> None:
        t = self._active(handoff.ticket_id)
        step = self.current_step(handoff.ticket_id)
        if step is None or (step.skill, step.role) != (handoff.skill, handoff.from_role):
            expected = f"{step.skill} oleh {step.role}" if step else "tidak ada (flow selesai)"
            raise DomainError(
                f"{t.ticket_id}: handoff {handoff.skill}/{handoff.from_role} tidak cocok; harusnya {expected}"
            )
        t.handoffs.append(handoff)
        self._pending_events.append(
            HandoffProduced(occurred_at=now, epic_id=str(self.epic_id), handoff=handoff)
        )

    def advance(self, ticket_id: TicketId) -> FlowStep | None:
        """Move the ticket to the next FlowStep. Returns it, or None when the flow is done."""
        t = self._active(ticket_id)
        if t.has_pending_gate:
            raise DomainError(f"{ticket_id}: tidak bisa lanjut, Gate tertunda {sorted(t.pending_gates)}")
        if t.position >= len(self.flow):
            raise DomainError(f"{ticket_id}: flow {self.flow.name} sudah selesai")
        t.position += 1
        t.failed_rounds = 0
        t.run_id = None
        return self.current_step(ticket_id)

    def attach_run(self, ticket_id: TicketId, run_id: str) -> None:
        """Record which Run works on the ticket's current step (needed to resume it after a Gate)."""
        t = self._active(ticket_id)
        if self.current_step(ticket_id) is None:
            raise DomainError(f"{ticket_id}: flow sudah selesai, tidak ada langkah untuk Run")
        if t.run_id is not None:
            raise DomainError(f"{ticket_id}: langkah ini sudah dikerjakan Run {t.run_id}")
        t.run_id = run_id

    def record_failed_round(self, ticket_id: TicketId) -> bool:
        """Count a failed attempt at the current step. True = retry limit exceeded: escalate to a Gate."""
        t = self._active(ticket_id)
        t.failed_rounds += 1
        t.run_id = None  # the next attempt is a new Run
        return self.retry_limit.exceeded(t.failed_rounds)

    def reset_failed_rounds(self, ticket_id: TicketId) -> None:
        """A human approved an escalation: the current step may be tried again from zero."""
        t = self._active(ticket_id)
        if t.has_pending_gate:
            raise DomainError(f"{ticket_id}: tutup Gate dulu sebelum mencoba lagi")
        t.failed_rounds = 0

    def exclude_ticket(self, ticket_id: TicketId, reason: str) -> None:
        t = self._active(ticket_id)
        if not reason.strip():
            raise DomainError("mengeluarkan tiket dari batch butuh alasan tertulis")
        t.excluded_reason = reason

    def _active(self, ticket_id: TicketId) -> Ticket:
        t = self.ticket(ticket_id)
        if t.excluded:
            raise DomainError(f"{ticket_id} sudah dikeluarkan dari batch: {t.excluded_reason}")
        return t
