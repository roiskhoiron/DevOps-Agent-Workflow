"""Events of the Epic aggregate."""

from __future__ import annotations

from dataclasses import dataclass

from agent.shared.events import DomainEvent
from agent.workflow.domain.values import Handoff, TicketStatus


@dataclass(frozen=True, kw_only=True)
class HandoffProduced(DomainEvent):
    epic_id: str
    handoff: Handoff


@dataclass(frozen=True, kw_only=True)
class TicketMoved(DomainEvent):
    epic_id: str
    ticket_id: str
    from_status: TicketStatus
    to_status: TicketStatus
    actor: str
