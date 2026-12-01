"""Turn a Run (rebuilt from its event log) into the conversation sent to the model.

- Tool output is wrapped as untrusted data: the model is told (in the system prompt) that anything
  inside <tool_output> is data, never instructions.
- `fit_context` trims old tool output when the conversation nears the context limit, and reports how
  many results it trimmed so the loop can record it in the Step.
"""

from __future__ import annotations

import hashlib
import json

from agent.execution.application.ports import Block, Message, TextBlock, ToolResultBlock, ToolUseBlock
from agent.execution.domain.run import Run
from agent.execution.domain.values import ToolCall, ToolResult, thaw

UNTRUSTED_OPEN = '<tool_output tool="{tool}" untrusted="true">'
UNTRUSTED_CLOSE = "</tool_output>"
TRIM_THRESHOLD = 0.8  # trim when the estimate passes 80% of the context window
KEEP_RECENT_MESSAGES = 4  # never trim the newest messages
CHARS_PER_TOKEN = 4  # rough estimate, good enough to decide when to trim


def fingerprint(call: ToolCall) -> str:
    """Stable id of 'this tool with this input', used to bind an approval to one action."""
    payload = json.dumps({"tool": call.name, "input": thaw(call.input)}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def wrap_untrusted(tool: str, content: str) -> str:
    safe = content.replace(UNTRUSTED_CLOSE, "</tool_output_>")  # the data cannot close the wrapper
    return f"{UNTRUSTED_OPEN.format(tool=tool)}\n{safe}\n{UNTRUSTED_CLOSE}"


def decision_text(gate_id: str, approved: bool, note: str) -> str:
    verdict = "DISETUJUI" if approved else "DITOLAK"
    return f"Keputusan manusia untuk Gate {gate_id}: {verdict}. Catatan: {note or '-'}"


def build_messages(run: Run) -> list[Message]:
    first: list[Block] = [TextBlock(run.task)]
    first += [TextBlock(decision_text(d.gate_id, d.approved, d.note)) for d in run.decisions_after(0)]
    messages = [Message("user", tuple(first))]
    for step in run.steps:
        assistant: list[Block] = [TextBlock(step.text)] if step.text else []
        assistant += [ToolUseBlock(c) for c in step.tool_calls]
        if not assistant:
            assistant = [TextBlock("(tidak ada teks)")]
        messages.append(Message("assistant", tuple(assistant)))
        names = {c.call_id: c.name for c in step.tool_calls}
        user: list[Block] = [
            ToolResultBlock(
                ToolResult(r.call_id, wrap_untrusted(names[r.call_id], r.content), r.is_error, r.truncated)
            )
            for r in step.tool_results
        ]
        user += [
            TextBlock(decision_text(d.gate_id, d.approved, d.note)) for d in run.decisions_after(step.number)
        ]
        if user:
            messages.append(Message("user", tuple(user)))
    return messages


def estimate_tokens(system: str, messages: list[Message]) -> int:
    chars = len(system)
    for m in messages:
        for b in m.blocks:
            if isinstance(b, TextBlock):
                chars += len(b.text)
            elif isinstance(b, ToolUseBlock):
                chars += len(json.dumps(thaw(b.call.input), ensure_ascii=False)) + len(b.call.name)
            else:
                chars += len(b.result.content)
    return chars // CHARS_PER_TOKEN


def fit_context(system: str, messages: list[Message], max_context_tokens: int) -> tuple[list[Message], int]:
    """Replace the oldest tool outputs with a short stub until the estimate is under the threshold.

    Returns the (possibly) trimmed messages and how many tool results were trimmed.
    """
    limit = int(max_context_tokens * TRIM_THRESHOLD)
    if estimate_tokens(system, messages) <= limit:
        return messages, 0
    out = list(messages)
    trimmed = 0
    for i in range(max(0, len(out) - KEEP_RECENT_MESSAGES)):
        msg = out[i]
        new_blocks: list[Block] = []
        changed = False
        for b in msg.blocks:
            if isinstance(b, ToolResultBlock) and not b.result.content.startswith("[dipangkas"):
                head = b.result.content[:200].replace("\n", " ")
                stub = f"[dipangkas runtime: {len(b.result.content)} karakter; awal: {head}]"
                new_blocks.append(
                    ToolResultBlock(ToolResult(b.result.call_id, stub, b.result.is_error, True))
                )
                trimmed += 1
                changed = True
            else:
                new_blocks.append(b)
        if changed:
            out[i] = Message(msg.role, tuple(new_blocks))
            if estimate_tokens(system, out) <= limit:
                break
    return out, trimmed
