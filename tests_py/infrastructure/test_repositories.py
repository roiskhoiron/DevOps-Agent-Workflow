from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent.execution.domain.run import Run
from agent.execution.domain.step import Step
from agent.execution.domain.values import StopReason, TokenBudget, TokenUsage, ToolCall, ToolResult
from agent.execution.infrastructure.run_repository import FileRunRepository
from agent.governance.domain.gate import Gate, GateStatus
from agent.governance.domain.values import GateKind
from agent.governance.infrastructure.gate_repository import FileGateRepository
from agent.integration.infrastructure.codec import CodecError, EventCodec
from agent.shared.errors import DomainError
from agent.shared.ids import RunId, TicketId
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
from agent.workflow.infrastructure.epic_repository import FileEpicRepository

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def full_run() -> Run:
    run = Run.start(
        run_id=RunId("run-ops-12-a"),
        role="coder",
        task="tugas",
        ticket_id="OPS-12",
        max_steps=5,
        budget=TokenBudget(1000),
        now=T0,
    )
    call = ToolCall("c1", "write_file", {"path": "roles/a.yml", "nested": {"list": [1, {"x": None}]}})
    run.record_step(
        Step(1, "teks", (call,), (ToolResult("c1", "ok", False, True),), TokenUsage(5, 7), ("note",)), T0
    )
    run.pause_for_gate("gate-1", "persetujuan", T0, action_fingerprint="fp1")
    run.resume("gate-1", True, "ok", T0)
    run.fail(StopReason.MAX_STEPS, "limit", T0)
    return run


def test_run_log_round_trips_every_event(tmp_path: Path) -> None:
    repo = FileRunRepository(tmp_path)
    run = full_run()
    events = run.pull_events()
    repo.append(run.run_id, events[:2])
    repo.append(run.run_id, events[2:])  # appended in two writes
    loaded = repo.load(run.run_id)
    assert loaded == events
    rebuilt = Run.from_events(loaded)
    assert rebuilt.steps == run.steps and rebuilt.approved_actions == {"fp1"}
    assert rebuilt.stop_reason is StopReason.MAX_STEPS
    assert repo.exists(run.run_id) and repo.list_ids() == [run.run_id]
    assert (tmp_path / "runs" / "run-ops-12-a" / "events.jsonl").read_text().count("\n") == len(events)


def test_partial_last_line_is_ignored_so_the_run_resumes(tmp_path: Path) -> None:
    repo = FileRunRepository(tmp_path)
    run = full_run()
    events = run.pull_events()
    repo.append(run.run_id, events[:2])
    log = tmp_path / "runs" / "run-ops-12-a" / "events.jsonl"
    with log.open("a") as fh:
        fh.write('{"type": "RunPaused", "data": {"run_id"')  # crash mid-write
    assert repo.load(run.run_id) == events[:2]


def test_unknown_run_and_unsafe_names(tmp_path: Path) -> None:
    repo = FileRunRepository(tmp_path)
    with pytest.raises(DomainError):
        repo.load(RunId("run-missing"))
    gates = FileGateRepository(tmp_path)
    for bad in ("../x", "A-1", "a/b", ""):
        with pytest.raises(DomainError):
            gates.append(bad, [])


def test_codec_rejects_unknown_event_types() -> None:
    codec = EventCodec([])
    with pytest.raises(CodecError):
        codec.from_record({"type": "RunStarted", "data": {}})


def test_gate_log_round_trip(tmp_path: Path) -> None:
    repo = FileGateRepository(tmp_path)
    gate = Gate.request(
        gate_id="flow-batch-1-ops-12-1",
        kind=GateKind.RISKY_CHANGE,
        reason="restart",
        now=T0,
        ticket_id="OPS-12",
        allowed_approvers=["sari"],
    )
    repo.append(gate.gate_id, gate.pull_events())
    gate.approve("sari", "ok", T0)
    repo.append(gate.gate_id, gate.pull_events())
    loaded = Gate.from_events(repo.load(gate.gate_id))
    assert loaded.status is GateStatus.APPROVED and loaded.allowed_approvers == {"sari"}
    assert repo.list_ids() == ["flow-batch-1-ops-12-1"] and repo.exists(gate.gate_id)
    assert not repo.exists("gate-none")


def test_epic_snapshot_round_trip_with_events(tmp_path: Path) -> None:
    flow = SkillFlow(
        "develop-tiket",
        (
            FlowStep("write-runbook", RoleName("coder")),
            FlowStep("open-pr", RoleName("release"), "owner_approval"),
        ),
    )
    epic = Epic(
        EpicId("batch-a"),
        flow,
        [Ticket(TicketId("OPS-12"), "judul", TicketStatus.TODO), Ticket(TicketId("OPS-13"), "b")],
        RetryLimit(2),
    )
    epic.move_ticket(TicketId("OPS-12"), TicketStatus.IN_PROGRESS, Actor.AGENT, T0)
    epic.attach_run(TicketId("OPS-12"), "run-x")
    h = Handoff(
        TicketId("OPS-12"),
        "write-runbook",
        RoleName("coder"),
        RoleName("release"),
        HandoffStatus.READY,
        "ok",
        ("a.md",),
        ("docs/runbooks/a.md",),
    )
    epic.record_handoff(h, T0)
    epic.advance(TicketId("OPS-12"))
    epic.open_gate(TicketId("OPS-12"), "flow-1")
    epic.record_failed_round(TicketId("OPS-13"))
    epic.exclude_ticket(TicketId("OPS-13"), "butuh jawaban")
    repo = FileEpicRepository(tmp_path)
    repo.save(epic)
    loaded = repo.load(EpicId("batch-a"))
    a, b = loaded.tickets
    assert loaded.flow == flow and a.position == 1 and a.status is TicketStatus.IN_PROGRESS
    assert a.handoffs == [h] and a.pending_gates == {"flow-1"} and a.run_id is None
    assert b.excluded_reason == "butuh jawaban" and b.failed_rounds == 1
    assert [type(e) for e in repo.events(EpicId("batch-a"))] == [TicketMoved, HandoffProduced]
    repo.save(loaded)  # saving again appends no duplicate events
    assert len(repo.events(EpicId("batch-a"))) == 2
    assert repo.list_ids() == [EpicId("batch-a")]
    with pytest.raises(DomainError):
        repo.load(EpicId("batch-missing"))
