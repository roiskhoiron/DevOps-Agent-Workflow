from datetime import UTC, datetime, timedelta

import pytest

from agent.execution.domain.events import (
    RunCompleted,
    RunFailed,
    RunPaused,
    RunResumed,
    RunStarted,
    StepCompleted,
)
from agent.execution.domain.run import Run
from agent.execution.domain.step import Step
from agent.execution.domain.values import RunStatus, StopReason, TokenBudget, TokenUsage
from agent.shared.errors import DomainError
from agent.shared.ids import RunId

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def new_run(max_steps: int = 3, tokens: int = 1000) -> Run:
    return Run.start(
        run_id=RunId("run-ops-12"),
        role="coder",
        task="tulis runbook OPS-12",
        ticket_id="OPS-12",
        max_steps=max_steps,
        budget=TokenBudget(tokens),
        now=T0,
    )


def step(n: int, used: int = 10) -> Step:
    return Step(n, f"turn {n}", usage=TokenUsage(used, 0))


def test_start_emits_run_started() -> None:
    run = new_run()
    events = run.pull_events()
    assert [type(e) for e in events] == [RunStarted]
    assert run.status is RunStatus.RUNNING and run.next_step_number == 1
    assert run.pull_events() == []  # pulled once


@pytest.mark.parametrize("kwargs", [{"role": ""}, {"task": "  "}])
def test_start_requires_role_and_task(kwargs: dict[str, str]) -> None:
    args = {"role": "coder", "task": "x"} | kwargs
    with pytest.raises(DomainError):
        Run.start(run_id=RunId("run-1"), ticket_id=None, max_steps=1, budget=TokenBudget(1), now=T0, **args)


def test_max_steps_must_be_positive() -> None:
    with pytest.raises(DomainError):
        new_run(max_steps=0)


def test_steps_are_numbered_without_gaps() -> None:
    run = new_run()
    run.record_step(step(1), T0)
    with pytest.raises(DomainError):
        run.record_step(step(3), T0)
    with pytest.raises(DomainError):
        run.record_step(step(1), T0)
    run.record_step(step(2), T0)
    assert [s.number for s in run.steps] == [1, 2]


def test_cannot_exceed_max_steps() -> None:
    run = new_run(max_steps=2)
    run.record_step(step(1), T0)
    run.record_step(step(2), T0)
    assert run.max_steps_reached()
    with pytest.raises(DomainError):
        run.record_step(step(3), T0)


def test_usage_accumulates_and_budget_is_checked() -> None:
    run = new_run(tokens=25)
    run.record_step(step(1, 10), T0)
    assert not run.budget_exhausted()
    run.record_step(step(2, 20), T0)
    assert run.usage.total == 30 and run.budget_exhausted()


def test_cannot_add_step_after_stop() -> None:
    run = new_run()
    run.complete("selesai", T0)
    with pytest.raises(DomainError):
        run.record_step(step(1), T0)
    run2 = new_run()
    run2.fail(StopReason.FATAL_ERROR, "boom", T0)
    with pytest.raises(DomainError):
        run2.record_step(step(1), T0)


def test_cannot_add_step_while_gate_pending() -> None:
    run = new_run()
    run.pause_for_gate("gate-1", "risky change", T0)
    assert run.status is RunStatus.PAUSED and run.stop_reason is StopReason.GATE_PENDING
    assert run.pending_gate == "gate-1"
    with pytest.raises(DomainError):
        run.record_step(step(1), T0)
    with pytest.raises(DomainError):
        run.complete("too early", T0)


def test_resume_only_for_the_pending_gate() -> None:
    run = new_run()
    with pytest.raises(DomainError):
        run.resume("gate-1", True, "", T0)  # not paused
    run.pause_for_gate("gate-1", "x", T0)
    with pytest.raises(DomainError):
        run.resume("gate-2", True, "", T0)
    run.resume("gate-1", False, "tolak: restart tidak boleh", T0)
    assert run.status is RunStatus.RUNNING and run.stop_reason is None and run.pending_gate is None
    assert run.decisions[-1].approved is False and "restart" in run.decisions[-1].note
    run.record_step(step(1), T0)


def test_stops_only_once_and_with_valid_reason() -> None:
    run = new_run()
    for bad in (StopReason.COMPLETED, StopReason.GATE_PENDING):
        with pytest.raises(DomainError):
            run.fail(bad, "", T0)
    run.fail(StopReason.MAX_STEPS, "limit", T0)
    assert run.status is RunStatus.STOPPED and run.stop_reason is StopReason.MAX_STEPS
    with pytest.raises(DomainError):
        run.fail(StopReason.FATAL_ERROR, "again", T0)
    with pytest.raises(DomainError):
        run.complete("again", T0)


def test_paused_run_can_be_failed() -> None:
    run = new_run()
    run.pause_for_gate("gate-1", "x", T0)
    run.fail(StopReason.FATAL_ERROR, "dibatalkan", T0)
    assert run.status is RunStatus.STOPPED


def test_rebuild_from_events_gives_same_state() -> None:
    run = new_run()
    run.record_step(step(1), T0)
    run.pause_for_gate("gate-1", "x", T0 + timedelta(seconds=1))
    run.resume("gate-1", True, "ok", T0 + timedelta(seconds=2))
    run.record_step(step(2), T0)
    run.complete("handoff ready", T0)
    log = run.pull_events()
    assert [type(e) for e in log] == [
        RunStarted,
        StepCompleted,
        RunPaused,
        RunResumed,
        StepCompleted,
        RunCompleted,
    ]
    rebuilt = Run.from_events(log)
    assert rebuilt.status is RunStatus.STOPPED and rebuilt.stop_reason is StopReason.COMPLETED
    assert rebuilt.steps == run.steps and rebuilt.usage == run.usage and rebuilt.summary == "handoff ready"
    assert rebuilt.pull_events() == []  # replay raises nothing new


def test_rebuild_mid_run_resumes_at_next_step() -> None:
    run = new_run()
    run.record_step(step(1), T0)
    rebuilt = Run.from_events(run.pull_events())
    assert rebuilt.status is RunStatus.RUNNING and rebuilt.next_step_number == 2
    rebuilt.record_step(step(2), T0)


def test_log_must_start_with_run_started_and_belong_to_one_run() -> None:
    with pytest.raises(DomainError):
        Run.from_events([])
    with pytest.raises(DomainError):
        Run.from_events([RunCompleted(occurred_at=T0, run_id=RunId("run-1"), summary="")])
    run = new_run()
    foreign = RunFailed(occurred_at=T0, run_id=RunId("run-other"), reason=StopReason.FATAL_ERROR, detail="")
    with pytest.raises(DomainError):
        Run.from_events([*run.pull_events(), foreign])


def test_approval_covers_only_the_paused_action() -> None:
    run = new_run()
    run.pause_for_gate("gate-w1", "write docs", T0, action_fingerprint="fp-write-a")
    run.resume("gate-w1", True, "ok", T0)
    assert run.approved_actions == {"fp-write-a"}
    run.pause_for_gate("gate-w2", "write roles", T0, action_fingerprint="fp-write-b")
    run.resume("gate-w2", False, "tolak", T0)
    assert run.approved_actions == {"fp-write-a"}  # rejected one is not added
    assert Run.from_events(run.pull_events()).approved_actions == {"fp-write-a"}  # survives replay


def test_gate_without_action_approves_nothing_specific() -> None:
    run = new_run()
    run.pause_for_gate("gate-1", "owner approval", T0)
    run.resume("gate-1", True, "ok", T0)
    assert run.approved_actions == frozenset()


def test_decisions_are_placed_after_the_step_they_followed() -> None:
    run = new_run()
    run.pause_for_gate("g0", "before work", T0)
    run.resume("g0", True, "lanjut", T0)
    run.record_step(step(1), T0)
    run.pause_for_gate("g1", "risky", T0)
    run.resume("g1", False, "jangan", T0)
    assert [d.gate_id for d in run.decisions_after(0)] == ["g0"]
    assert [d.gate_id for d in run.decisions_after(1)] == ["g1"]
    assert Run.from_events(run.pull_events()).decisions_after(1)[0].note == "jangan"
