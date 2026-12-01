import pytest

from agent.shared.errors import DomainError
from agent.shared.ids import TicketId
from agent.workflow.domain.flow import FlowStep, Role, SkillFlow
from agent.workflow.domain.values import EpicId, Handoff, HandoffStatus, RetryLimit, RoleName

CODER, REVIEWER = RoleName("coder"), RoleName("reviewer")


@pytest.mark.parametrize("bad", ["Coder", "c", "1coder", "co der", "../x", ""])
def test_role_name_is_a_slug(bad: str) -> None:
    with pytest.raises(DomainError):
        RoleName(bad)


def test_epic_id_validation() -> None:
    assert str(EpicId("batch-ops-12")) == "batch-ops-12"
    with pytest.raises(DomainError):
        EpicId("../x")


def test_retry_limit() -> None:
    limit = RetryLimit(2)
    assert not limit.exceeded(2) and limit.exceeded(3)
    with pytest.raises(DomainError):
        RetryLimit(-1)


def handoff(**kw: object) -> Handoff:
    args: dict[str, object] = {
        "ticket_id": TicketId("OPS-12"),
        "skill": "write-runbook",
        "from_role": CODER,
        "to_role": REVIEWER,
        "status": HandoffStatus.READY,
        "summary": "runbook ditulis",
        "outputs": ("docs/runbooks/web.md",),
    }
    return Handoff(**(args | kw))  # type: ignore[arg-type]


def test_handoff_schema() -> None:
    h = handoff()
    assert h.outputs == ("docs/runbooks/web.md",) and h.to_role == REVIEWER


@pytest.mark.parametrize(
    "kw",
    [
        {"summary": "  "},
        {"skill": ""},
        {"outputs": ("../outside.md",)},
        {"inputs": ("/etc/passwd",)},
    ],
)
def test_handoff_rejects_invalid(kw: dict[str, object]) -> None:
    with pytest.raises(DomainError):
        handoff(**kw)


def test_handoff_to_the_same_role_is_allowed() -> None:
    # develop-tiket: write-runbook (coder) hands off to write-playbook (coder)
    assert handoff(to_role=CODER, skill="write-runbook").to_role == CODER


def test_role_needs_instructions() -> None:
    with pytest.raises(DomainError):
        Role(CODER, "desc", "  ")


def test_skill_flow() -> None:
    flow = SkillFlow(
        "develop-tiket", (FlowStep("write-runbook", CODER), FlowStep("review-code", REVIEWER, "risky_change"))
    )
    assert len(flow) == 2 and flow.next_role(0) == REVIEWER and flow.next_role(1) is None
    assert flow.step_at(1).gate_before == "risky_change" and flow.roles == {CODER, REVIEWER}
    with pytest.raises(DomainError):
        flow.step_at(2)
    with pytest.raises(DomainError):
        SkillFlow("empty", ())
    with pytest.raises(DomainError):
        FlowStep("", CODER)
