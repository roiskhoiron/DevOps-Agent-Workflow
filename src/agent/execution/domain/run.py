"""Run aggregate root. Owns its Steps. State is rebuilt from events (append-only log).

Invariants:
- a Run cannot add a Step after it stopped, or while it waits on a Gate;
- Steps are numbered 1, 2, 3 ... without gaps, and never more than `max_steps`;
- a paused Run resumes only with a decision for the Gate it is waiting on;
- a Run stops once: completed, or failed with a reason other than completed/gate_pending;
- an approval covers only the action it was asked for (`approved_actions` holds their fingerprints).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from agent.execution.domain.events import (
    RunCompleted,
    RunFailed,
    RunPaused,
    RunResumed,
    RunStarted,
    StepCompleted,
)
from agent.execution.domain.step import Step
from agent.execution.domain.values import RunStatus, StopReason, TokenBudget, TokenUsage
from agent.shared.errors import DomainError
from agent.shared.events import DomainEvent
from agent.shared.ids import RunId

RunEvent = RunStarted | StepCompleted | RunPaused | RunResumed | RunCompleted | RunFailed


class Run:
    def __init__(self, started: RunStarted) -> None:
        if started.max_steps < 1:
            raise DomainError("max_steps minimal 1")
        self.run_id = started.run_id
        self.role = started.role
        self.task = started.task
        self.ticket_id = started.ticket_id
        self.max_steps = started.max_steps
        self.budget = TokenBudget(started.max_total_tokens)
        self.started_at = started.occurred_at
        self._steps: list[Step] = []
        self._usage = TokenUsage()
        self._status = RunStatus.RUNNING
        self._stop_reason: StopReason | None = None
        self._pending_gate: str | None = None
        self._decisions: list[RunResumed] = []
        self._decision_after_step: list[tuple[int, RunResumed]] = []
        self._pending_action: str | None = None
        self._approved_actions: set[str] = set()
        self._summary = ""
        self._pending_events: list[DomainEvent] = []

    # --- construction ---
    @classmethod
    def start(
        cls,
        *,
        run_id: RunId,
        role: str,
        task: str,
        ticket_id: str | None,
        max_steps: int,
        budget: TokenBudget,
        now: datetime,
    ) -> Run:
        if not role:
            raise DomainError("Run butuh peran (role)")
        if not task.strip():
            raise DomainError("Run butuh tugas (task)")
        event = RunStarted(
            occurred_at=now,
            run_id=run_id,
            role=role,
            task=task,
            ticket_id=ticket_id,
            max_steps=max_steps,
            max_total_tokens=budget.max_total_tokens,
        )
        run = cls(event)
        run._pending_events.append(event)
        return run

    @classmethod
    def from_events(cls, events: Iterable[DomainEvent]) -> Run:
        it = iter(events)
        first = next(it, None)
        if not isinstance(first, RunStarted):
            raise DomainError("log Run harus diawali RunStarted")
        run = cls(first)
        for event in it:
            if getattr(event, "run_id", None) != run.run_id:
                raise DomainError(f"event untuk Run lain di log {run.run_id}")
            run._apply(event)
        return run

    # --- state ---
    @property
    def status(self) -> RunStatus:
        return self._status

    @property
    def stop_reason(self) -> StopReason | None:
        return self._stop_reason

    @property
    def steps(self) -> tuple[Step, ...]:
        return tuple(self._steps)

    @property
    def usage(self) -> TokenUsage:
        return self._usage

    @property
    def pending_gate(self) -> str | None:
        return self._pending_gate

    @property
    def decisions(self) -> tuple[RunResumed, ...]:
        return tuple(self._decisions)

    def decisions_after(self, step_number: int) -> tuple[RunResumed, ...]:
        """Gate decisions taken after Step `step_number` (0 = before the first Step)."""
        return tuple(d for n, d in self._decision_after_step if n == step_number)

    @property
    def approved_actions(self) -> frozenset[str]:
        """Fingerprints of tool calls a human approved on a Gate during this Run."""
        return frozenset(self._approved_actions)

    @property
    def summary(self) -> str:
        return self._summary

    @property
    def next_step_number(self) -> int:
        return len(self._steps) + 1

    def max_steps_reached(self) -> bool:
        return len(self._steps) >= self.max_steps

    def budget_exhausted(self) -> bool:
        return not self.budget.allows(self._usage)

    def pull_events(self) -> list[DomainEvent]:
        """New events since the last call, to append to the log."""
        events, self._pending_events = self._pending_events, []
        return events

    # --- commands ---
    def record_step(self, step: Step, now: datetime) -> None:
        self._require(RunStatus.RUNNING, "menambah Step")
        if step.number != self.next_step_number:
            raise DomainError(f"Step berikutnya harus nomor {self.next_step_number}, bukan {step.number}")
        if self.max_steps_reached():
            raise DomainError(f"Run sudah mencapai max_steps ({self.max_steps})")
        self._raise(StepCompleted(occurred_at=now, run_id=self.run_id, step=step))

    def pause_for_gate(
        self, gate_id: str, reason: str, now: datetime, action_fingerprint: str | None = None
    ) -> None:
        self._require(RunStatus.RUNNING, "menunggu Gate")
        if not gate_id:
            raise DomainError("pause_for_gate butuh gate_id")
        self._raise(
            RunPaused(
                occurred_at=now,
                run_id=self.run_id,
                gate_id=gate_id,
                reason=reason,
                action_fingerprint=action_fingerprint,
            )
        )

    def resume(self, gate_id: str, approved: bool, note: str, now: datetime) -> None:
        self._require(RunStatus.PAUSED, "dilanjutkan")
        if gate_id != self._pending_gate:
            raise DomainError(f"Run menunggu Gate {self._pending_gate}, bukan {gate_id}")
        self._raise(
            RunResumed(occurred_at=now, run_id=self.run_id, gate_id=gate_id, approved=approved, note=note)
        )

    def complete(self, summary: str, now: datetime) -> None:
        self._require(RunStatus.RUNNING, "diselesaikan")
        self._raise(RunCompleted(occurred_at=now, run_id=self.run_id, summary=summary))

    def fail(self, reason: StopReason, detail: str, now: datetime) -> None:
        if self._status is RunStatus.STOPPED:
            raise DomainError(f"Run {self.run_id} sudah berhenti ({self._stop_reason})")
        if reason in (StopReason.COMPLETED, StopReason.GATE_PENDING):
            raise DomainError(f"{reason.value} bukan alasan gagal; pakai complete() atau pause_for_gate()")
        self._raise(RunFailed(occurred_at=now, run_id=self.run_id, reason=reason, detail=detail))

    # --- event sourcing ---
    def _require(self, status: RunStatus, action: str) -> None:
        if self._status is not status:
            raise DomainError(f"Run {self.run_id} berstatus {self._status.value}: tidak bisa {action}")

    def _raise(self, event: DomainEvent) -> None:
        self._apply(event)
        self._pending_events.append(event)

    def _apply(self, event: DomainEvent) -> None:
        if isinstance(event, StepCompleted):
            self._steps.append(event.step)
            self._usage = self._usage + event.step.usage
        elif isinstance(event, RunPaused):
            self._status, self._stop_reason, self._pending_gate = (
                RunStatus.PAUSED,
                StopReason.GATE_PENDING,
                event.gate_id,
            )
            self._pending_action = event.action_fingerprint
        elif isinstance(event, RunResumed):
            if event.approved and self._pending_action:
                self._approved_actions.add(self._pending_action)
            self._status, self._stop_reason, self._pending_gate = RunStatus.RUNNING, None, None
            self._pending_action = None
            self._decisions.append(event)
            self._decision_after_step.append((len(self._steps), event))
        elif isinstance(event, RunCompleted):
            self._status, self._stop_reason, self._summary = (
                RunStatus.STOPPED,
                StopReason.COMPLETED,
                event.summary,
            )
        elif isinstance(event, RunFailed):
            self._status, self._stop_reason, self._summary = RunStatus.STOPPED, event.reason, event.detail
        elif isinstance(event, RunStarted):
            raise DomainError("RunStarted hanya boleh di awal log")
        else:
            raise DomainError(f"event tidak dikenal untuk Run: {type(event).__name__}")
