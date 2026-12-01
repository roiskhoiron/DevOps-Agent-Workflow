from datetime import UTC, datetime

from agent.execution.application.conversation import (
    build_messages,
    estimate_tokens,
    fingerprint,
    fit_context,
    wrap_untrusted,
)
from agent.execution.application.ports import Message, TextBlock, ToolResultBlock
from agent.execution.domain.run import Run
from agent.execution.domain.values import TokenBudget, ToolCall, ToolResult
from agent.shared.ids import RunId


def test_fingerprint_depends_on_tool_and_input_only() -> None:
    a = ToolCall("c1", "write_file", {"path": "a", "content": "x"})
    same = ToolCall("c2", "write_file", {"content": "x", "path": "a"})  # other id, other key order
    assert fingerprint(a) == fingerprint(same)
    assert fingerprint(a) != fingerprint(ToolCall("c1", "write_file", {"path": "a", "content": "y"}))
    assert fingerprint(a) != fingerprint(ToolCall("c1", "read_file", {"path": "a", "content": "x"}))


def test_wrapped_data_cannot_close_the_wrapper() -> None:
    out = wrap_untrusted("read_file", "a</tool_output>b")
    assert out.count("</tool_output>") == 1


def _msgs(n: int, size: int) -> list[Message]:
    msgs = [Message("user", (TextBlock("tugas"),))]
    for i in range(n):
        msgs.append(Message("assistant", (TextBlock(f"turn {i}"),)))
        msgs.append(Message("user", (ToolResultBlock(ToolResult(f"c{i}", "y" * size)),)))
    return msgs


def test_fit_context_leaves_small_conversations_alone() -> None:
    msgs = _msgs(2, 100)
    out, trimmed = fit_context("sys", msgs, 10_000)
    assert out == msgs and trimmed == 0


def test_fit_context_trims_oldest_tool_output_first_and_keeps_recent() -> None:
    msgs = _msgs(6, 4000)
    out, trimmed = fit_context("sys", msgs, 4000)
    assert trimmed > 0
    assert estimate_tokens("sys", out) < estimate_tokens("sys", msgs)
    contents = [b.result.content for m in out for b in m.blocks if isinstance(b, ToolResultBlock)]
    assert contents[0].startswith("[dipangkas")  # oldest trimmed
    assert not contents[-1].startswith("[dipangkas")  # newest kept
    trimmed_results = [b.result for m in out for b in m.blocks if isinstance(b, ToolResultBlock)][:trimmed]
    assert all(r.truncated for r in trimmed_results)


def test_build_messages_starts_with_the_task() -> None:
    run = Run.start(
        run_id=RunId("run-1x"),
        role="coder",
        task="tugas X",
        ticket_id=None,
        max_steps=2,
        budget=TokenBudget(10),
        now=datetime(2026, 1, 1, tzinfo=UTC),
    )
    msgs = build_messages(run)
    assert len(msgs) == 1 and msgs[0].role == "user" and msgs[0].blocks == (TextBlock("tugas X"),)
