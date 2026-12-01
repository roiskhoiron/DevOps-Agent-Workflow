import pytest

from agent.governance.domain.policy import PermissionPolicy
from agent.governance.domain.values import (
    ActionKind,
    ActionRequest,
    CommandAllowlist,
    GateKind,
    PathScope,
    Verdict,
)

CODER = PermissionPolicy(
    role="coder",
    allowed_tools=frozenset({"read_file", "write_file", "run_command", "ticket_read"}),
    read_scope=PathScope((".",)),
    write_scope=PathScope(("docs/runbooks", "roles", "playbooks")),
    commands=CommandAllowlist.parse(["ansible-lint", "git status"]),
)


def test_empty_policy_denies_everything() -> None:
    nobody = PermissionPolicy(role="x")
    for kind in ActionKind:
        decision = nobody.decide(ActionRequest("read_file", kind, ("a",), "ls", "todo"))
        assert decision.verdict is Verdict.DENY


def test_tool_must_be_granted() -> None:
    decision = CODER.decide(
        ActionRequest("ticket_update", ActionKind.TICKET_WRITE, ticket_status="in_progress")
    )
    assert decision.verdict is Verdict.DENY and "ticket_update" in decision.reason


def test_read_and_write_follow_scopes() -> None:
    assert CODER.decide(
        ActionRequest("read_file", ActionKind.READ, ("inventories/production/hosts.yml",))
    ).allowed
    assert CODER.decide(ActionRequest("write_file", ActionKind.WRITE, ("roles/web/tasks/main.yml",))).allowed
    denied = CODER.decide(
        ActionRequest("write_file", ActionKind.WRITE, ("inventories/production/hosts.yml",))
    )
    assert denied.verdict is Verdict.DENY


def test_read_or_write_without_path_is_denied() -> None:
    assert not CODER.decide(ActionRequest("read_file", ActionKind.READ)).allowed
    assert not CODER.decide(ActionRequest("write_file", ActionKind.WRITE)).allowed


def test_one_path_outside_scope_denies_the_whole_call() -> None:
    req = ActionRequest("write_file", ActionKind.WRITE, ("roles/a.yml", "../outside.yml"))
    assert CODER.decide(req).verdict is Verdict.DENY


@pytest.mark.parametrize("path", [".git/config", ".agent/runs/x/events.jsonl", "./.git/hooks/pre-commit"])
def test_repo_internals_are_never_writable_even_with_whole_workspace_scope(path: str) -> None:
    everything = PermissionPolicy(
        role="spv", allowed_tools=frozenset({"write_file"}), write_scope=PathScope((".",))
    )
    assert everything.decide(ActionRequest("write_file", ActionKind.WRITE, (path,))).verdict is Verdict.DENY
    assert everything.decide(ActionRequest("write_file", ActionKind.WRITE, ("docs/a.md",))).allowed


def test_write_requires_approval_then_pre_approved_passes() -> None:
    careful = PermissionPolicy(
        role="release",
        allowed_tools=frozenset({"write_file"}),
        write_scope=PathScope(("docs",)),
        write_requires_approval=True,
    )
    req = ActionRequest("write_file", ActionKind.WRITE, ("docs/tickets/OPS-1/uji.md",))
    first = careful.decide(req)
    assert first.verdict is Verdict.NEEDS_APPROVAL and first.gate_kind is GateKind.WRITE_APPROVAL
    assert careful.decide(req, pre_approved=True).allowed
    # approval never widens the scope
    outside = ActionRequest("write_file", ActionKind.WRITE, ("roles/x.yml",))
    assert careful.decide(outside, pre_approved=True).verdict is Verdict.DENY


def test_commands_follow_allowlist() -> None:
    assert CODER.decide(
        ActionRequest("run_command", ActionKind.EXECUTE, command="ansible-lint roles/web")
    ).allowed
    for cmd in ("ansible-playbook -i inventories/production site.yml", None, "git status; rm -rf ."):
        assert not CODER.decide(ActionRequest("run_command", ActionKind.EXECUTE, command=cmd)).allowed


@pytest.mark.parametrize("status", ["done", "Done", " DONE "])
def test_agents_never_move_a_ticket_to_done(status: str) -> None:
    release = PermissionPolicy(role="release", allowed_tools=frozenset({"ticket_update"}))
    req = ActionRequest("ticket_update", ActionKind.TICKET_WRITE, ticket_status=status)
    assert release.decide(req).verdict is Verdict.DENY
    ok = ActionRequest("ticket_update", ActionKind.TICKET_WRITE, ticket_status="ready_to_review")
    assert release.decide(ok).allowed
