from datetime import UTC, datetime, timedelta

from agent.execution.application.observability import Pricing, run_summary, step_records
from agent.execution.domain.run import Run
from agent.execution.domain.step import Step
from agent.execution.domain.values import StopReason, TokenBudget, TokenUsage, ToolCall, ToolResult
from agent.shared.ids import RunId

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def events() -> list:
    run = Run.start(
        run_id=RunId("ops-1-2-abc"),
        role="coder",
        task="t",
        ticket_id="OPS-1",
        max_steps=5,
        budget=TokenBudget(10_000),
        now=T0,
    )
    call = ToolCall("c1", "write_file", {"path": "a.yml", "content": "password: rahasia\n" + "x" * 500})
    run.record_step(
        Step(1, "tulis", (call,), (ToolResult("c1", "DITOLAK: scope", True),), TokenUsage(1000, 200)),
        T0 + timedelta(seconds=3),
    )
    run.record_step(Step(2, "selesai", usage=TokenUsage(500, 100)), T0 + timedelta(seconds=5))
    run.fail(StopReason.POLICY_DENIED, "terlalu banyak ditolak", T0 + timedelta(seconds=6))
    return run.pull_events()


def fake_redact(text: str) -> str:
    return text.replace("rahasia", "[RAHASIA]")


def test_step_records_have_the_required_fields_and_are_redacted() -> None:
    records = step_records(events(), Pricing(15.0, 75.0), fake_redact)
    first = records[0]
    assert first["run_id"] == "ops-1-2-abc" and first["role"] == "coder" and first["step"] == 1
    assert first["duration_s"] == 3.0 and records[1]["duration_s"] == 2.0
    assert first["input_tokens"] == 1000 and first["output_tokens"] == 200
    assert first["cost_usd"] == round(1000 / 1e6 * 15 + 200 / 1e6 * 75, 6)
    tool = first["tools"][0]
    assert tool["tool"] == "write_file" and tool["error"] and "rahasia" not in tool["input"]
    assert len(tool["input"]) <= 201  # summarized


def test_run_summary() -> None:
    s = run_summary(events(), Pricing(15.0, 75.0), fake_redact)
    assert s["status"] == "failed (policy_denied)" and s["steps"] == 2 and s["denied"] == 1
    assert s["input_tokens"] == 1500 and s["output_tokens"] == 300 and s["duration_s"] == 6.0
    assert step_records([], Pricing(), fake_redact) == [] and run_summary([], Pricing(), fake_redact) == {}
