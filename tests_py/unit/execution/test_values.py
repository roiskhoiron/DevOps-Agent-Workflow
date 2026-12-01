import pytest

from agent.execution.domain.step import Step
from agent.execution.domain.values import TokenBudget, TokenUsage, ToolCall, ToolResult, thaw
from agent.shared.errors import DomainError


def test_tool_call_input_is_deeply_immutable() -> None:
    call = ToolCall("c1", "read_file", {"path": "a.md", "opts": {"lines": [1, 2]}})
    with pytest.raises(TypeError):
        call.input["path"] = "b.md"  # type: ignore[index]
    with pytest.raises(TypeError):
        call.input["opts"]["lines"] = []
    assert call.input["opts"]["lines"] == (1, 2)


def test_tool_call_copy_is_detached_from_caller_dict() -> None:
    raw = {"path": "a.md"}
    call = ToolCall("c1", "read_file", raw)
    raw["path"] = "evil.md"
    assert call.input["path"] == "a.md"


def test_thaw_restores_plain_json() -> None:
    call = ToolCall("c1", "x", {"a": {"b": [1, {"c": 2}]}})
    assert thaw(call.input) == {"a": {"b": [1, {"c": 2}]}}


@pytest.mark.parametrize(("cid", "name"), [("", "read_file"), ("c1", "")])
def test_tool_call_requires_id_and_name(cid: str, name: str) -> None:
    with pytest.raises(DomainError):
        ToolCall(cid, name, {})


def test_token_usage_adds_and_rejects_negative() -> None:
    assert (TokenUsage(10, 5) + TokenUsage(1, 2)).total == 18
    with pytest.raises(DomainError):
        TokenUsage(-1, 0)


def test_token_budget() -> None:
    budget = TokenBudget(100)
    assert budget.allows(TokenUsage(60, 40))
    assert not budget.allows(TokenUsage(60, 41))
    assert budget.remaining(TokenUsage(90, 20)) == 0
    with pytest.raises(DomainError):
        TokenBudget(0)


def test_step_pairs_every_call_with_exactly_one_result() -> None:
    call = ToolCall("c1", "read_file", {"path": "a"})
    Step(1, "ok", (call,), (ToolResult("c1", "isi"),))
    with pytest.raises(DomainError):
        Step(1, "missing result", (call,), ())
    with pytest.raises(DomainError):
        Step(1, "result without call", (), (ToolResult("c9", "x"),))
    with pytest.raises(DomainError):
        Step(
            1,
            "duplicate ids",
            (call, ToolCall("c1", "list_dir")),
            (ToolResult("c1", "a"), ToolResult("c1", "b")),
        )
    with pytest.raises(DomainError):
        Step(0, "numbered from 1")
