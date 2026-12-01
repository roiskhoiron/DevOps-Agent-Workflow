"""Value objects of the execution context. All immutable."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from agent.shared.errors import DomainError


def freeze(value: Any) -> Any:
    """Deep-freeze JSON-like data: dicts become read-only mappings, lists become tuples."""
    if isinstance(value, Mapping):
        return MappingProxyType({str(k): freeze(v) for k, v in value.items()})
    if isinstance(value, list | tuple):
        return tuple(freeze(v) for v in value)
    return value


def thaw(value: Any) -> Any:
    """Inverse of `freeze`, for serialization: plain dicts and lists."""
    if isinstance(value, Mapping):
        return {k: thaw(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [thaw(v) for v in value]
    return value


class StopReason(StrEnum):
    COMPLETED = "completed"
    MAX_STEPS = "max_steps"
    TOKEN_BUDGET = "token_budget"
    GATE_PENDING = "gate_pending"
    POLICY_DENIED = "policy_denied"
    FATAL_ERROR = "fatal_error"


class RunStatus(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"  # waiting for a human on a Gate
    STOPPED = "stopped"


@dataclass(frozen=True)
class ToolCall:
    """A tool the model asked to run: id (to pair with its result), name, JSON input."""

    call_id: str
    name: str
    input: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.call_id:
            raise DomainError("ToolCall butuh call_id")
        if not self.name:
            raise DomainError("ToolCall butuh nama tool")
        object.__setattr__(self, "input", freeze(dict(self.input)))


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False
    truncated: bool = False

    def __post_init__(self) -> None:
        if not self.call_id:
            raise DomainError("ToolResult butuh call_id")


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0

    def __post_init__(self) -> None:
        if self.input_tokens < 0 or self.output_tokens < 0:
            raise DomainError("TokenUsage tidak boleh negatif")

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(self.input_tokens + other.input_tokens, self.output_tokens + other.output_tokens)


@dataclass(frozen=True)
class TokenBudget:
    """Maximum tokens (input + output, summed over all steps) a Run may spend."""

    max_total_tokens: int

    def __post_init__(self) -> None:
        if self.max_total_tokens <= 0:
            raise DomainError("TokenBudget harus lebih dari 0")

    def allows(self, usage: TokenUsage) -> bool:
        return usage.total <= self.max_total_tokens

    def remaining(self, usage: TokenUsage) -> int:
        return max(0, self.max_total_tokens - usage.total)
