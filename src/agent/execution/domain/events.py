"""Events of the Run aggregate. The event log is the source of truth for Run state."""

from __future__ import annotations

from dataclasses import dataclass

from agent.execution.domain.step import Step
from agent.execution.domain.values import StopReason
from agent.shared.events import DomainEvent
from agent.shared.ids import RunId


@dataclass(frozen=True, kw_only=True)
class RunStarted(DomainEvent):
    run_id: RunId
    role: str
    task: str
    ticket_id: str | None
    max_steps: int
    max_total_tokens: int


@dataclass(frozen=True, kw_only=True)
class StepCompleted(DomainEvent):
    run_id: RunId
    step: Step


@dataclass(frozen=True, kw_only=True)
class RunPaused(DomainEvent):
    """The Run waits for a human decision on a Gate (StopReason.GATE_PENDING)."""

    run_id: RunId
    gate_id: str
    reason: str
    action_fingerprint: str | None = None  # the exact tool call waiting for approval, if any


@dataclass(frozen=True, kw_only=True)
class RunResumed(DomainEvent):
    """A human decided the Gate; the decision is given to the model on the next turn."""

    run_id: RunId
    gate_id: str
    approved: bool
    note: str


@dataclass(frozen=True, kw_only=True)
class RunCompleted(DomainEvent):
    run_id: RunId
    summary: str


@dataclass(frozen=True, kw_only=True)
class RunFailed(DomainEvent):
    run_id: RunId
    reason: StopReason
    detail: str
