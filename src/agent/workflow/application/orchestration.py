"""Orchestration: an Epic's tickets move through a SkillFlow, one FlowStep (one Role) at a time.

For each active ticket:
  1. pending Gates: still pending -> wait; decided -> close and act on the decision;
  2. a flow Gate before the step (FlowStep.gate_before) -> open it and wait;
  3. run the step's Role (new Run, or resume the attached one);
  4. outcome: handoff ready -> record, publish, advance; paused -> wait on its Gate;
     failed / invalid / needs an answer -> count a failed round; over the retry limit -> escalation Gate.

Each Role gets only what its step needs: shared rules, its own instructions, the skill, the ticket
reference, and the previous step's handoff.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from agent.execution.application.loop import AgentLoop, GateDecisionInput, ResumeRun, RunContext
from agent.execution.domain.run import Run
from agent.execution.domain.values import RunStatus, StopReason, TokenBudget
from agent.governance.application.gates import GateQuery, GateView, RequestGate
from agent.shared.clock import Clock
from agent.shared.errors import DomainError
from agent.shared.ids import RunId, TicketId
from agent.workflow.application.config import RuntimeConfig
from agent.workflow.application.ports import DocsPlatformPort, EpicRepository, TicketPlatformPort
from agent.workflow.application.prompts import finish_tool_spec, system_prompt, task_message
from agent.workflow.domain.epic import Epic, Ticket
from agent.workflow.domain.flow import FlowStep, SkillFlow
from agent.workflow.domain.values import Actor, EpicId, Handoff, HandoffStatus, RetryLimit, TicketStatus

FLOW_GATE, ESCALATION_GATE = "flow-", "esc-"


class Progress(StrEnum):
    ADVANCED = "advanced"
    RETRY = "retry"
    WAITING = "waiting"  # on a Gate
    EXCLUDED = "excluded"
    FINISHED = "finished"


@dataclass(frozen=True)
class TicketReport:
    ticket_id: str
    status: str
    next_step: str | None
    pending_gates: tuple[str, ...]
    excluded_reason: str | None
    handoffs: int


@dataclass(frozen=True)
class EpicReport:
    epic_id: str
    flow: str
    finished: bool
    tickets: tuple[TicketReport, ...]
    warnings: tuple[str, ...] = ()

    @property
    def pending_gates(self) -> tuple[str, ...]:
        return tuple(g for t in self.tickets for g in t.pending_gates)


def parse_handoff(raw: str, ticket: Ticket, step: FlowStep, flow: SkillFlow) -> tuple[Handoff | None, str]:
    """The Run's summary is the submit_handoff input (JSON). Returns (handoff, problem)."""
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("bukan objek JSON")
        handoff = Handoff(
            ticket_id=ticket.ticket_id,
            skill=step.skill,
            from_role=step.role,
            to_role=flow.next_role(ticket.position),
            status=HandoffStatus(data["status"]),
            summary=str(data["summary"]),
            inputs=tuple(str(p) for p in data.get("inputs", [])),
            outputs=tuple(str(p) for p in data.get("outputs", [])),
        )
        return handoff, ""
    except (ValueError, KeyError, TypeError, DomainError) as exc:
        return None, f"handoff tidak valid (harus lewat submit_handoff): {exc}"


def handoff_markdown(h: Handoff, run_id: str) -> str:
    def bullets(paths: tuple[str, ...]) -> str:
        return "".join(f"- `{p}`\n" for p in paths) or "-\n"

    return "\n".join(
        [
            f"# Handoff {h.ticket_id} — {h.skill}",
            "",
            "| Dari | Ke | Status | Run |",
            "|---|---|---|---|",
            f"| {h.from_role} | {h.to_role or '(akhir flow)'} | {h.status.value} | {run_id} |",
            "",
            "## Ringkasan",
            h.summary,
            "",
            "## Inputs",
            bullets(h.inputs),
            "## Outputs",
            bullets(h.outputs),
        ]
    )


@dataclass
class RunEpic:
    config: RuntimeConfig
    epics: EpicRepository
    tickets: TicketPlatformPort
    docs: DocsPlatformPort
    loop: AgentLoop
    gate_query: GateQuery
    gate_request: RequestGate
    clock: Clock
    new_id: Callable[[str], str]
    _notes: dict[str, str] = field(default_factory=dict)  # retry/escalation notes for the next attempt
    _warnings: list[str] = field(default_factory=list)

    # --- public use cases ---
    def start(self, flow_name: str, ticket_ids: Sequence[str]) -> EpicReport:
        flow = self._flow(flow_name)
        tickets = []
        for tid in ticket_ids:
            data = self.tickets.read_ticket(tid)
            tickets.append(Ticket(TicketId(tid), data.title, TicketStatus(data.status)))
        epic_id = EpicId(self.new_id(f"{flow.name}-{str(ticket_ids[0]).lower()}"))
        epic = Epic(epic_id, flow, tickets, RetryLimit(self.config.budgets.retry_limit))
        self.epics.save(epic)
        return self._drive(epic)

    def continue_epic(self, epic_id: str) -> EpicReport:
        return self._drive(self.epics.load(EpicId(epic_id)))

    def report(self, epic_id: str) -> EpicReport:
        return self._report(self.epics.load(EpicId(epic_id)))

    # --- driving ---
    def _drive(self, epic: Epic) -> EpicReport:
        self._warnings = []
        limit = len(epic.flow) * (epic.retry_limit.max_failed_rounds + 2) * 2 + 5
        for _ in range(limit):
            progressed = False
            for ticket in epic.active_tickets():
                result = self._advance(epic, ticket)
                self.epics.save(epic)
                progressed = progressed or result in (Progress.ADVANCED, Progress.RETRY)
            if not progressed:
                break
        return self._report(epic)

    def _advance(self, epic: Epic, t: Ticket) -> Progress:
        for gate_id in sorted(t.pending_gates):
            view = self.gate_query.get(gate_id)
            if view is None or view.pending:
                return Progress.WAITING
            epic.close_gate(t.ticket_id, gate_id)
            outcome = self._after_gate(epic, t, view)
            if outcome is not None:
                return outcome
        step = epic.current_step(t.ticket_id)
        if step is None:
            return Progress.FINISHED
        if step.gate_before and t.run_id is None:
            waiting = self._flow_gate(epic, t, step)
            if waiting is not None:
                return waiting
        return self._run_step(epic, t, step)

    def _flow_gate(self, epic: Epic, t: Ticket, step: FlowStep) -> Progress | None:
        gate_id = f"{FLOW_GATE}{epic.epic_id}-{t.ticket_id.value.lower()}-{t.position}"
        view = self.gate_query.get(gate_id)
        if view is None:
            self.gate_request.request_gate(
                kind=step.gate_before or "",
                reason=f"Gate {step.gate_before} sebelum {step.skill} ({step.role}) untuk {t.ticket_id}",
                run_id="",
                ticket_id=t.ticket_id.value,
                gate_id=gate_id,
            )
            epic.open_gate(t.ticket_id, gate_id)
            return Progress.WAITING
        if view.pending:
            return Progress.WAITING
        if not view.approved:
            epic.exclude_ticket(t.ticket_id, f"Gate {view.kind} ditolak oleh {view.approver}: {view.note}")
            return Progress.EXCLUDED
        return None

    def _after_gate(self, epic: Epic, t: Ticket, view: GateView) -> Progress | None:
        if view.gate_id.startswith(FLOW_GATE):
            return None  # _flow_gate reads the decision
        if view.gate_id.startswith(ESCALATION_GATE):
            if not view.approved:
                epic.exclude_ticket(t.ticket_id, f"eskalasi ditolak oleh {view.approver}: {view.note}")
                return Progress.EXCLUDED
            epic.reset_failed_rounds(t.ticket_id)
            self._notes[t.ticket_id.value] = f"arahan manusia setelah eskalasi: {view.note or '-'}"
            return None
        if t.run_id is not None and view.run_id == t.run_id:
            step = epic.current_step(t.ticket_id)
            if step is None:
                return Progress.FINISHED
            decision = GateDecisionInput(view.gate_id, view.approved, view.note)
            run = ResumeRun(self.loop).execute(RunId(t.run_id), self._context(step), decision)
            return self._after_run(epic, t, step, run)
        return None

    def _run_step(self, epic: Epic, t: Ticket, step: FlowStep) -> Progress:
        ctx = self._context(step)
        if t.run_id is not None:  # interrupted earlier: continue from the log
            run = ResumeRun(self.loop).execute(RunId(t.run_id), ctx)
        else:
            skill = self.config.skill_for(epic.flow.name, step.skill)
            if skill is None:
                raise DomainError(f"skill {step.skill} tidak dikenal untuk flow {epic.flow.name}")
            previous = t.handoffs[-1] if t.handoffs else None
            note = self._notes.pop(t.ticket_id.value, None)
            budgets = self.config.budgets
            run = Run.start(
                run_id=RunId(self.new_id(f"{t.ticket_id.value.lower()}-{t.position}")),
                role=step.role.value,
                task=task_message(step, skill, t, previous, note),
                ticket_id=t.ticket_id.value,
                max_steps=budgets.max_steps,
                budget=TokenBudget(budgets.max_total_tokens),
                now=self.clock.now(),
            )
            epic.attach_run(t.ticket_id, str(run.run_id))
            self.epics.save(epic)  # a crash from here on resumes this Run
            run = self.loop.run(run, ctx)
        return self._after_run(epic, t, step, run)

    def _after_run(self, epic: Epic, t: Ticket, step: FlowStep, run: Run) -> Progress:
        if run.status is RunStatus.PAUSED:
            if run.pending_gate and run.pending_gate not in t.pending_gates:
                epic.open_gate(t.ticket_id, run.pending_gate)
            return Progress.WAITING
        if run.status is RunStatus.RUNNING:  # pragma: no cover - the loop never returns a running Run
            return Progress.WAITING
        problem = f"Run {run.run_id} berhenti: {run.stop_reason} — {run.summary}"
        if run.stop_reason is StopReason.COMPLETED:
            handoff, problem = parse_handoff(run.summary, t, step, epic.flow)
            if handoff is not None and handoff.status is HandoffStatus.READY:
                epic.record_handoff(handoff, self.clock.now())
                position = t.position
                self.docs.publish(
                    f"tickets/{t.ticket_id}/handoffs/{position + 1:02d}-{step.skill}.md",
                    handoff_markdown(handoff, str(run.run_id)),
                )
                self._sync_status(epic, t)
                return Progress.ADVANCED if epic.advance(t.ticket_id) else Progress.FINISHED
            if handoff is not None:  # needs an answer, blocked, or failed: a human decides
                epic.record_failed_round(t.ticket_id)
                return self._escalate(epic, t, f"{step.skill}: {handoff.status.value} — {handoff.summary}")
        self._notes[t.ticket_id.value] = problem
        exceeded = epic.record_failed_round(t.ticket_id)
        if exceeded:
            return self._escalate(epic, t, f"{step.skill}: melewati batas percobaan — {problem}")
        return Progress.RETRY

    def _escalate(self, epic: Epic, t: Ticket, reason: str) -> Progress:
        gate_id = self.gate_request.request_gate(
            kind="escalation",
            reason=reason,
            run_id="",
            ticket_id=t.ticket_id.value,
            gate_id=self.new_id(f"{ESCALATION_GATE}{t.ticket_id.value.lower()}-{t.position}"),
        )
        epic.open_gate(t.ticket_id, gate_id)
        return Progress.WAITING

    def _sync_status(self, epic: Epic, t: Ticket) -> None:
        """The ticket platform is the source of the kanban status; mirror it into the Epic."""
        data = self.tickets.read_ticket(t.ticket_id.value)
        target = TicketStatus(data.status)
        if target is t.status:
            return
        actor = Actor.HUMAN if target is TicketStatus.DONE else Actor.AGENT
        try:
            epic.move_ticket(t.ticket_id, target, actor, self.clock.now())
        except DomainError as exc:
            self._warnings.append(f"status {t.ticket_id} di platform tidak diikuti: {exc}")

    # --- helpers ---
    def _context(self, step: FlowStep) -> RunContext:
        role = self.config.roles[step.role.value]
        policy = self.config.policy_for(step.role.value)
        tools = tuple(n for n in (policy.tools if policy else ()) if n in self.loop.tools.known())
        return RunContext(system_prompt(self.config.shared_rules, role), tools, finish_tool_spec())

    def _flow(self, name: str) -> SkillFlow:
        try:
            return self.config.flows[name]
        except KeyError:
            raise DomainError(f"flow tidak dikenal: {name} (ada: {sorted(self.config.flows)})") from None

    def _report(self, epic: Epic) -> EpicReport:
        rows = []
        for t in epic.tickets:
            step = epic.current_step(t.ticket_id)
            rows.append(
                TicketReport(
                    t.ticket_id.value,
                    t.status.value,
                    step.skill if step else None,
                    tuple(sorted(t.pending_gates)),
                    t.excluded_reason,
                    len(t.handoffs),
                )
            )
        return EpicReport(
            str(epic.epic_id), epic.flow.name, epic.finished, tuple(rows), tuple(self._warnings)
        )


@dataclass
class RunTicket:
    """One ticket = an Epic of one."""

    epic: RunEpic

    def execute(self, flow_name: str, ticket_id: str) -> EpicReport:
        return self.epic.start(flow_name, [ticket_id])
