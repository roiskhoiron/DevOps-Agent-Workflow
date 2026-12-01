"""The agent loop: model -> tool_use -> policy check -> execute -> tool_result -> record event -> repeat.

It stops with a StopReason: completed (finish tool or a turn without tool calls), max_steps,
token_budget, gate_pending (paused, resumable), policy_denied (too many denials), fatal_error.

Every state change goes through the Run aggregate and is appended to the RunRepository right away,
so an interrupted Run resumes from its last recorded event.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from agent.execution.application.conversation import build_messages, fingerprint, fit_context
from agent.execution.application.ports import (
    Authorizer,
    GateRequester,
    ModelError,
    ModelPort,
    ModelRequest,
    ModelResponse,
    RunRepository,
    ToolInputError,
    ToolPort,
    ToolSpec,
)
from agent.execution.domain.run import Run
from agent.execution.domain.step import Step
from agent.execution.domain.values import RunStatus, StopReason, ToolCall, ToolResult, thaw
from agent.shared.clock import Clock
from agent.shared.ids import RunId

GATE_TOOL = "request_gate"
DENIED = "DITOLAK"  # prefix of a tool result refused by policy; counted for StopReason.POLICY_DENIED


@dataclass(frozen=True)
class LoopSettings:
    max_output_tokens: int = 4096
    max_context_tokens: int = 150_000
    max_denials: int = 3
    dry_run: bool = True
    gate_kinds: tuple[str, ...] = ()  # kinds the model may request with request_gate


@dataclass(frozen=True)
class RunContext:
    """What the caller (workflow) decides for this Run: prompt, tools, and the tool that ends it."""

    system: str
    tool_names: tuple[str, ...]
    finish_tool: ToolSpec


@dataclass
class AgentLoop:
    model: ModelPort
    tools: ToolPort
    authorizer: Authorizer
    gates: GateRequester
    runs: RunRepository
    clock: Clock
    settings: LoopSettings

    def run(self, run: Run, ctx: RunContext) -> Run:
        self._save(run)
        if run.status is RunStatus.RUNNING and run.steps and not run.steps[-1].requested_tools:
            run.complete(run.steps[-1].text, self.clock.now())  # crashed after the last turn: finish it
        while run.status is RunStatus.RUNNING:
            if run.max_steps_reached():
                run.fail(StopReason.MAX_STEPS, f"berhenti setelah {run.max_steps} langkah", self.clock.now())
            elif run.budget_exhausted():
                run.fail(StopReason.TOKEN_BUDGET, f"token terpakai {run.usage.total}", self.clock.now())
            else:
                self._turn(run, ctx)
            self._save(run)
        return run

    # one model turn and its tool calls
    def _turn(self, run: Run, ctx: RunContext) -> None:
        messages, trimmed = fit_context(ctx.system, build_messages(run), self.settings.max_context_tokens)
        request = ModelRequest(ctx.system, tuple(messages), self._specs(ctx), self.settings.max_output_tokens)
        try:
            response = self.model.complete(request)
        except ModelError as exc:
            run.fail(StopReason.FATAL_ERROR, f"model gagal: {exc}", self.clock.now())
            return
        results, pause, finished = self._handle_calls(run, ctx, response)
        notes = (f"context trimmed: {trimmed} tool result lama dipangkas",) if trimmed else ()
        step = Step(
            run.next_step_number, response.text, response.tool_calls, tuple(results), response.usage, notes
        )
        run.record_step(step, self.clock.now())
        if pause is not None:
            gate_id, reason, action = pause
            run.pause_for_gate(gate_id, reason, self.clock.now(), action_fingerprint=action)
        elif finished is not None:
            run.complete(finished, self.clock.now())
        elif self._denials(run) >= self.settings.max_denials:
            run.fail(
                StopReason.POLICY_DENIED, f"{self._denials(run)} aksi ditolak kebijakan", self.clock.now()
            )
        elif not response.tool_calls:
            run.complete(response.text, self.clock.now())

    def _handle_calls(
        self, run: Run, ctx: RunContext, response: ModelResponse
    ) -> tuple[list[ToolResult], tuple[str, str, str | None] | None, str | None]:
        results: list[ToolResult] = []
        pause: tuple[str, str, str | None] | None = None
        finished: str | None = None
        for call in response.tool_calls:
            if pause is not None or finished is not None:
                results.append(
                    ToolResult(call.call_id, "tidak dijalankan: Run berhenti di aksi sebelumnya", True)
                )
            elif call.name == ctx.finish_tool.name:
                finished = json.dumps(thaw(call.input), ensure_ascii=False)
                results.append(ToolResult(call.call_id, "handoff diterima"))
            elif call.name == GATE_TOOL:
                result, pause = self._model_gate(run, call)
                results.append(result)
            else:
                result, pause = self._tool(run, ctx, call)
                results.append(result)
        return results, pause, finished

    def _model_gate(self, run: Run, call: ToolCall) -> tuple[ToolResult, tuple[str, str, str | None] | None]:
        kind, reason = str(call.input.get("kind", "")), str(call.input.get("reason", "")).strip()
        if kind not in self.settings.gate_kinds or not reason:
            allowed = ", ".join(self.settings.gate_kinds)
            return ToolResult(call.call_id, f"request_gate butuh kind ({allowed}) dan reason", True), None
        gate_id = self.gates.request_gate(
            kind=kind, reason=reason, run_id=str(run.run_id), ticket_id=run.ticket_id
        )
        return ToolResult(call.call_id, f"Gate {gate_id} dibuka; menunggu keputusan manusia"), (
            gate_id,
            reason,
            None,
        )

    def _tool(
        self, run: Run, ctx: RunContext, call: ToolCall
    ) -> tuple[ToolResult, tuple[str, str, str | None] | None]:
        if call.name not in ctx.tool_names:
            return ToolResult(
                call.call_id, f"{DENIED}: tool {call.name!r} tidak tersedia untuk peran ini", True
            ), None
        try:
            action = self.tools.describe(call)
        except ToolInputError as exc:
            return ToolResult(call.call_id, f"input tidak valid: {exc}", True), None
        fp = fingerprint(call)
        auth = self.authorizer.authorize(
            role=run.role, tool=call.name, action=action, pre_approved=fp in run.approved_actions
        )
        if auth.verdict == "deny":
            return ToolResult(call.call_id, f"{DENIED}: {auth.reason}", True), None
        if auth.verdict == "needs_approval":
            gate_id = self.gates.request_gate(
                kind=auth.gate_kind or "write_approval",
                reason=f"{auth.reason}: {call.name} {json.dumps(thaw(call.input), ensure_ascii=False)[:300]}",
                run_id=str(run.run_id),
                ticket_id=run.ticket_id,
            )
            note = (
                f"menunggu persetujuan manusia (Gate {gate_id}); ulangi panggilan yang sama setelah disetujui"
            )
            return ToolResult(call.call_id, note), (gate_id, auth.reason, fp)
        try:
            return self.tools.execute(call, dry_run=self.settings.dry_run), None
        except Exception as exc:  # a broken tool must not crash the Run; the model sees the error
            return ToolResult(call.call_id, f"tool gagal: {type(exc).__name__}: {exc}", True), None

    def _specs(self, ctx: RunContext) -> tuple[ToolSpec, ...]:
        gate = ToolSpec(
            GATE_TOOL,
            "Berhenti dan tanya manusia (rules.md → Selalu berhenti dan tanya). "
            "Run berhenti sampai diputuskan.",
            {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": list(self.settings.gate_kinds)},
                    "reason": {"type": "string", "description": "ringkasan + satu saran"},
                },
                "required": ["kind", "reason"],
                "additionalProperties": False,
            },
            "control",
        )
        return (*self.tools.specs(ctx.tool_names), gate, ctx.finish_tool)

    @staticmethod
    def _denials(run: Run) -> int:
        return sum(
            1 for s in run.steps for r in s.tool_results if r.is_error and r.content.startswith(DENIED)
        )

    def _save(self, run: Run) -> None:
        events = run.pull_events()
        if events:
            self.runs.append(run.run_id, events)


@dataclass
class ResumeRun:
    """Continue a Run from its event log: after a Gate decision, or after an interruption."""

    loop: AgentLoop

    def execute(self, run_id: RunId, ctx: RunContext, decision: GateDecisionInput | None = None) -> Run:
        run = Run.from_events(self.loop.runs.load(run_id))
        if run.status is RunStatus.PAUSED:
            if decision is None:
                return run  # still waiting for a human
            run.resume(decision.gate_id, decision.approved, decision.note, self.loop.clock.now())
        if run.status is RunStatus.STOPPED:
            return run
        return self.loop.run(run, ctx)


@dataclass(frozen=True)
class GateDecisionInput:
    gate_id: str
    approved: bool
    note: str
