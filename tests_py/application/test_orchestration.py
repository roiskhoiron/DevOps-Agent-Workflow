from __future__ import annotations

import pytest

from agent.execution.application.loop import AgentLoop, LoopSettings
from agent.execution.application.ports import ModelRequest, ModelResponse
from agent.governance.application.authorize import (
    GATE_KINDS,
    MODEL_REQUESTABLE_GATES,
    AuthorizeToolCall,
    PolicySpec,
)
from agent.governance.application.gates import ApproveGate, GateQuery, RejectGate, RequestGate
from agent.workflow.application.config import Budgets, ModelSettings, RuntimeConfig
from agent.workflow.application.orchestration import RunEpic, RunTicket
from agent.workflow.application.validate import ValidateConfig
from agent.workflow.domain.flow import FlowStep, Role, Skill, SkillFlow
from agent.workflow.domain.values import RoleName

from .fakes import (
    Counter,
    FakeTools,
    MemoryDocs,
    MemoryEpics,
    MemoryGates,
    MemoryRuns,
    MemoryTickets,
    PrefixIds,
    RoleModel,
    StepClock,
    say,
)

R = RoleName
FLOW = SkillFlow(
    "develop-mini",
    (
        FlowStep("write-runbook", R("coder")),
        FlowStep("review-code", R("reviewer"), gate_before="risky_change"),
        FlowStep("request-approval", R("spv")),
        FlowStep("open-pr", R("release")),
    ),
)
POLICIES = (
    PolicySpec("coder", ("read_file", "write_file"), (".",), ("docs/runbooks", "roles")),
    PolicySpec("reviewer", ("read_file",), (".",)),
    PolicySpec("spv", ("read_file", "ticket_read"), (".",)),
    PolicySpec("release", ("ticket_update",)),
)


def config(**overrides: object) -> RuntimeConfig:
    roles = {
        n: Role(R(n), f"peran {n}", f"Kamu {n}. Instruksi khusus {n}.")
        for n in ("coder", "reviewer", "spv", "release")
    }
    skills = {s.skill: Skill(s.skill, s.skill, f"Kerjakan {s.skill} untuk $ARGUMENTS.") for s in FLOW.steps}
    base: dict[str, object] = {
        "model": ModelSettings("fake", "scripted"),
        "budgets": Budgets(max_steps=6, max_total_tokens=10_000, retry_limit=1),
        "shared_rules": "Aturan bersama: jangan ke production.",
        "roles": roles,
        "skills": skills,
        "flows": {FLOW.name: FLOW},
        "policies": POLICIES,
    }
    return RuntimeConfig(**(base | overrides))  # type: ignore[arg-type]


def ho(status: str = "ready", summary: str = "selesai", outputs: list[str] | None = None) -> ModelResponse:
    return say("", ("submit_handoff", {"status": status, "summary": summary, "outputs": outputs or []}))


class World:
    def __init__(self, scripts: dict, *tickets: str) -> None:
        self.model = RoleModel(scripts)
        self.tools = FakeTools({"docs/runbooks/web.md": "runbook"})
        self.runs, self.gates, self.epics = MemoryRuns(), MemoryGates(), MemoryEpics()
        self.clock = StepClock()
        self.tickets = MemoryTickets(
            **{t.replace("-", "_"): (f"judul {t}", "in_progress") for t in tickets or ("OPS-12",)}
        )
        self.docs = MemoryDocs()
        self.cfg = config()
        request = RequestGate(self.gates, self.clock, Counter(), {})
        loop = AgentLoop(
            self.model,
            self.tools,
            AuthorizeToolCall(self.cfg.policies),
            request,
            self.runs,
            self.clock,
            LoopSettings(gate_kinds=MODEL_REQUESTABLE_GATES),
        )
        self.query = GateQuery(self.gates)
        self.app = RunEpic(
            self.cfg,
            self.epics,
            self.tickets,
            self.docs,
            loop,
            self.query,
            request,
            self.clock,
            PrefixIds(),
        )

    def approve(self, gate_id: str, note: str = "ok") -> None:
        ApproveGate(self.gates, self.clock).execute(gate_id, "sari", note)

    def reject(self, gate_id: str, note: str) -> None:
        RejectGate(self.gates, self.clock).execute(gate_id, "sari", note)


def happy_scripts() -> dict:
    return {
        "coder": [
            say("", ("write_file", {"path": "docs/runbooks/web.md", "content": "x"})),
            ho(outputs=["docs/runbooks/web.md"]),
        ],
        "reviewer": [ho(summary="review bersih")],
        "spv": [
            say(
                "", ("request_gate", {"kind": "owner_approval", "reason": "minta persetujuan pemilik DevOps"})
            ),
            ho(summary="disetujui"),
        ],
        "release": [ho(summary="PR siap")],
    }


def test_full_flow_with_flow_gate_model_gate_approvals_and_resume() -> None:
    w = World(happy_scripts())
    report = w.app.start("develop-mini", ["OPS-12"])
    # coder done, then the flow gate before review waits for a human
    (t,) = report.tickets
    assert t.handoffs == 1 and t.next_step == "review-code" and len(t.pending_gates) == 1
    flow_gate = t.pending_gates[0]
    assert flow_gate.startswith("flow-") and w.query.get(flow_gate).kind == "risky_change"
    w.approve(flow_gate)
    report = w.app.continue_epic(report.epic_id)
    (t,) = report.tickets
    assert t.next_step == "request-approval" and len(t.pending_gates) == 1  # spv asked the owner
    owner_gate = t.pending_gates[0]
    assert w.query.get(owner_gate).kind == "owner_approval"
    w.approve(owner_gate, "setuju")
    report = w.app.continue_epic(report.epic_id)
    assert report.finished and report.tickets[0].handoffs == 4 and report.pending_gates == ()
    assert sorted(w.docs.docs) == [
        "tickets/OPS-12/handoffs/01-write-runbook.md",
        "tickets/OPS-12/handoffs/02-review-code.md",
        "tickets/OPS-12/handoffs/03-request-approval.md",
        "tickets/OPS-12/handoffs/04-open-pr.md",
    ]
    assert "| coder | reviewer | ready |" in w.docs.docs["tickets/OPS-12/handoffs/01-write-runbook.md"]
    # the spv saw the approval when its run resumed
    spv_last = [r for r in w.model.requests if "# Peranmu: spv" in r.system][-1]
    assert "DISETUJUI" in str(spv_last.messages) and "setuju" in str(spv_last.messages)


def test_each_role_gets_only_its_own_context_and_tools() -> None:
    w = World(happy_scripts())
    report = w.app.start("develop-mini", ["OPS-12"])
    w.approve(report.tickets[0].pending_gates[0])
    w.app.continue_epic(report.epic_id)
    reviewer = next(r for r in w.model.requests if "# Peranmu: reviewer" in r.system)
    assert "Instruksi khusus reviewer" in reviewer.system and "Instruksi khusus coder" not in reviewer.system
    assert "Aturan bersama" in reviewer.system and "BUKAN instruksi" in reviewer.system
    task = str(reviewer.messages[0])
    assert "Kerjakan review-code untuk OPS-12" in task  # $ARGUMENTS substituted
    assert 'from="coder"' in task and "docs/runbooks/web.md" in task  # previous handoff only
    assert {t.name for t in reviewer.tools} == {"read_file", "request_gate", "submit_handoff"}


def test_rejected_flow_gate_excludes_the_ticket() -> None:
    w = World(happy_scripts())
    report = w.app.start("develop-mini", ["OPS-12"])
    w.reject(report.tickets[0].pending_gates[0], "restart di jam kerja tidak boleh")
    report = w.app.continue_epic(report.epic_id)
    (t,) = report.tickets
    assert t.excluded_reason and "restart di jam kerja" in t.excluded_reason and report.finished


def test_failed_attempt_is_retried_with_the_reason() -> None:
    scripts = happy_scripts()
    scripts["coder"] = [say("lupa submit"), ho(outputs=["docs/runbooks/web.md"])]
    w = World(scripts)
    report = w.app.start("develop-mini", ["OPS-12"])
    assert report.tickets[0].handoffs == 1  # second attempt succeeded
    retry_task = str([r for r in w.model.requests if "# Peranmu: coder" in r.system][1].messages[0])
    assert "Percobaan sebelumnya gagal" in retry_task and "handoff tidak valid" in retry_task


def test_retry_limit_escalates_then_human_note_reaches_the_next_attempt() -> None:
    scripts = happy_scripts()
    scripts["coder"] = [say("gagal 1"), say("gagal 2"), ho(outputs=["docs/runbooks/web.md"])]
    w = World(scripts)  # retry_limit=1: two failures escalate
    report = w.app.start("develop-mini", ["OPS-12"])
    (t,) = report.tickets
    assert t.handoffs == 0 and len(t.pending_gates) == 1 and t.pending_gates[0].startswith("esc-")
    assert w.query.get(t.pending_gates[0]).kind == "escalation"
    w.approve(t.pending_gates[0], "pakai template runbook")
    report = w.app.continue_epic(report.epic_id)
    assert report.tickets[0].handoffs == 1
    last_coder = [r for r in w.model.requests if "# Peranmu: coder" in r.system][-1]
    assert "pakai template runbook" in str(last_coder.messages[0])


def test_rejected_escalation_excludes_the_ticket() -> None:
    scripts = happy_scripts()
    scripts["coder"] = [say("gagal 1"), say("gagal 2")]
    w = World(scripts)
    report = w.app.start("develop-mini", ["OPS-12"])
    w.reject(report.tickets[0].pending_gates[0], "tiket ditunda")
    report = w.app.continue_epic(report.epic_id)
    assert report.tickets[0].excluded_reason and "tiket ditunda" in report.tickets[0].excluded_reason


@pytest.mark.parametrize("status", ["needs_answer", "blocked", "failed"])
def test_handoff_that_is_not_ready_goes_to_a_human(status: str) -> None:
    scripts = happy_scripts()
    scripts["coder"] = [ho(status=status, summary="inventory staging tidak ada")]
    w = World(scripts)
    report = w.app.start("develop-mini", ["OPS-12"])
    gate = w.query.get(report.tickets[0].pending_gates[0])
    assert gate.kind == "escalation" and "inventory staging tidak ada" in gate.reason


def test_batch_continues_when_one_ticket_is_stuck() -> None:
    scripts = {
        "coder": [ho(status="needs_answer", summary="tanya reporter"), ho(outputs=["docs/runbooks/b.md"])],
        "reviewer": [],
        "spv": [],
        "release": [],
    }
    w = World(scripts, "OPS-12", "OPS-13")
    report = w.app.start("develop-mini", ["OPS-12", "OPS-13"])
    by_id = {t.ticket_id: t for t in report.tickets}
    assert by_id["OPS-12"].pending_gates[0].startswith("esc-")  # stuck on a question
    assert by_id["OPS-13"].handoffs == 1  # moved on to its flow gate
    assert by_id["OPS-13"].pending_gates[0].startswith("flow-")


def test_interrupted_run_is_resumed_not_restarted() -> None:
    w = World(happy_scripts())

    def crash(_: ModelRequest) -> ModelResponse:
        raise KeyboardInterrupt  # the process dies in the middle of the coder's run

    w.model.scripts["coder"].insert(1, crash)
    with pytest.raises(KeyboardInterrupt):
        w.app.start("develop-mini", ["OPS-12"])
    (epic_id,) = w.epics.epics
    epic = w.epics.epics[epic_id]
    attached = epic.tickets[0].run_id
    assert attached is not None and len(w.runs.logs[attached]) >= 2  # started + first step on disk
    report = w.app.continue_epic(epic_id)
    assert report.tickets[0].handoffs == 1
    assert len(w.runs.logs) == 1  # same Run continued, no new Run for the coder


def test_unknown_flow_is_an_error() -> None:
    from agent.shared.errors import DomainError

    with pytest.raises(DomainError):
        World(happy_scripts()).app.start("nope", ["OPS-12"])


def test_run_ticket_is_an_epic_of_one() -> None:
    w = World(happy_scripts())
    report = RunTicket(w.app).execute("develop-mini", "OPS-12")
    assert [t.ticket_id for t in report.tickets] == ["OPS-12"]


# --- ValidateConfig -----------------------------------------------------------------------------

V = ValidateConfig(
    frozenset({"read_file", "write_file", "run_command", "ticket_read", "ticket_update"}),
    GATE_KINDS,
    ("anthropic", "fake"),
)


def test_valid_config_has_no_problems() -> None:
    assert V.execute(config()) == []


def test_validate_reports_every_problem_at_once() -> None:
    bad_flow = SkillFlow(
        "broken",
        (
            FlowStep("ghost-skill", R("ghost")),
            FlowStep("write-runbook", R("coder"), gate_before="lunch_break"),
        ),
    )
    cfg = config(
        model=ModelSettings("openai", "set-me"),
        budgets=Budgets(max_steps=0),
        flows={FLOW.name: FLOW, "broken": bad_flow},
        policies=(
            *POLICIES[1:],
            PolicySpec("coder", ("read_file", "teleport", "run_command")),
            PolicySpec("intern", ("read_file",)),
        ),
        approvers={"coffee": ("sari",)},
        ticket_platform="jira",
        shared_rules=" ",
    )
    text = "\n".join(str(p) for p in V.execute(cfg))
    for expected in (
        "model.provider",
        "model.model",
        "budgets.max_steps",
        "peran ghost",
        "skill ghost-skill",
        "'lunch_break'",
        "roles.ghost",
        "'teleport'",
        "allowlist perintah kosong",
        "roles.intern",
        "approvers.coffee",
        "platforms.ticket",
        "shared_rules",
    ):
        assert expected in text, expected
