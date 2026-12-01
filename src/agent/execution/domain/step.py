"""Step: one model turn and the tool calls it made, with their results."""

from __future__ import annotations

from dataclasses import dataclass, field

from agent.execution.domain.values import TokenUsage, ToolCall, ToolResult
from agent.shared.errors import DomainError


@dataclass(frozen=True)
class Step:
    number: int
    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_results: tuple[ToolResult, ...] = ()
    usage: TokenUsage = field(default_factory=TokenUsage)
    notes: tuple[str, ...] = ()  # e.g. "context trimmed: dropped 3 old tool results"

    def __post_init__(self) -> None:
        if self.number < 1:
            raise DomainError("nomor Step mulai dari 1")
        call_ids = [c.call_id for c in self.tool_calls]
        if len(set(call_ids)) != len(call_ids):
            raise DomainError("call_id ganda dalam satu Step")
        result_ids = [r.call_id for r in self.tool_results]
        if sorted(result_ids) != sorted(call_ids):
            raise DomainError("setiap ToolCall harus punya tepat satu ToolResult, dan sebaliknya")

    @property
    def requested_tools(self) -> bool:
        return bool(self.tool_calls)
