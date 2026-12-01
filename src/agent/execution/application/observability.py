"""Observability derived from a Run's event log: one JSON-ready record per Step, and a run summary.

Nothing here is stored separately: logs and state both come from the same append-only events.
`redact` is applied to every input/output summary (tool input may contain secrets, e.g. file content).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from agent.execution.domain.events import (
    RunCompleted,
    RunFailed,
    RunPaused,
    RunResumed,
    RunStarted,
    StepCompleted,
)
from agent.execution.domain.values import thaw
from agent.shared.events import DomainEvent

SUMMARY_CHARS = 200


@dataclass(frozen=True)
class Pricing:
    input_per_mtok: float = 0.0
    output_per_mtok: float = 0.0

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return round(input_tokens / 1e6 * self.input_per_mtok + output_tokens / 1e6 * self.output_per_mtok, 6)


def _short(text: str) -> str:
    one_line = " ".join(text.split())
    return one_line if len(one_line) <= SUMMARY_CHARS else one_line[:SUMMARY_CHARS] + "…"


def step_records(
    events: Sequence[DomainEvent], pricing: Pricing, redact: Callable[[str], str]
) -> list[dict[str, Any]]:
    started = next((e for e in events if isinstance(e, RunStarted)), None)
    if started is None:
        return []
    records: list[dict[str, Any]] = []
    previous = started.occurred_at
    for event in events:
        if isinstance(event, StepCompleted):
            step = event.step
            results = {r.call_id: r for r in step.tool_results}
            tools = [
                {
                    "tool": c.name,
                    "input": _short(redact(json.dumps(thaw(c.input), ensure_ascii=False))),
                    "output": _short(redact(results[c.call_id].content)),
                    "error": results[c.call_id].is_error,
                    "truncated": results[c.call_id].truncated,
                }
                for c in step.tool_calls
            ]
            records.append(
                {
                    "run_id": str(event.run_id),
                    "role": started.role,
                    "ticket": started.ticket_id,
                    "step": step.number,
                    "at": event.occurred_at.isoformat(),
                    "duration_s": round((event.occurred_at - previous).total_seconds(), 3),
                    "text": _short(redact(step.text)),
                    "tools": tools,
                    "input_tokens": step.usage.input_tokens,
                    "output_tokens": step.usage.output_tokens,
                    "cost_usd": pricing.cost(step.usage.input_tokens, step.usage.output_tokens),
                    "notes": list(step.notes),
                }
            )
        previous = event.occurred_at
    return records


def run_summary(
    events: Sequence[DomainEvent], pricing: Pricing, redact: Callable[[str], str]
) -> dict[str, Any]:
    started = next((e for e in events if isinstance(e, RunStarted)), None)
    if started is None:
        return {}
    steps = [e.step for e in events if isinstance(e, StepCompleted)]
    tin, tout = sum(s.usage.input_tokens for s in steps), sum(s.usage.output_tokens for s in steps)
    status, detail = "running", ""
    for e in events:
        if isinstance(e, RunPaused):
            status, detail = "paused (gate_pending)", f"menunggu {e.gate_id}"
        elif isinstance(e, RunResumed):
            status, detail = "running", ""
        elif isinstance(e, RunCompleted):
            status, detail = "completed", e.summary
        elif isinstance(e, RunFailed):
            status, detail = f"failed ({e.reason.value})", e.detail
    return {
        "run_id": str(started.run_id),
        "role": started.role,
        "ticket": started.ticket_id,
        "status": status,
        "detail": _short(redact(detail)),
        "steps": len(steps),
        "tool_calls": sum(len(s.tool_calls) for s in steps),
        "denied": sum(1 for s in steps for r in s.tool_results if r.content.startswith("DITOLAK")),
        "input_tokens": tin,
        "output_tokens": tout,
        "cost_usd": pricing.cost(tin, tout),
        "duration_s": round((events[-1].occurred_at - started.occurred_at).total_seconds(), 3),
    }
