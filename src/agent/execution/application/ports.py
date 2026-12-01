"""Ports of the execution context. Adapters live in infrastructure; no provider SDK type appears here.

The message types below are the runtime's own model of a conversation. An adapter (e.g. the Anthropic
adapter) translates them to and from its provider's wire format.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from agent.execution.domain.values import TokenUsage, ToolCall, ToolResult
from agent.shared.events import DomainEvent
from agent.shared.ids import RunId

# --- model -----------------------------------------------------------------------------------------

ToolKind = Literal["read", "write", "execute", "ticket_read", "ticket_write", "control"]


@dataclass(frozen=True)
class ToolSpec:
    """What the model is told about a tool: name, description, JSON schema of its input."""

    name: str
    description: str
    input_schema: Mapping[str, Any]
    kind: ToolKind


@dataclass(frozen=True)
class TextBlock:
    text: str


@dataclass(frozen=True)
class ToolUseBlock:
    call: ToolCall


@dataclass(frozen=True)
class ToolResultBlock:
    result: ToolResult


Block = TextBlock | ToolUseBlock | ToolResultBlock


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    blocks: tuple[Block, ...]


@dataclass(frozen=True)
class ModelRequest:
    system: str
    messages: tuple[Message, ...]
    tools: tuple[ToolSpec, ...]
    max_output_tokens: int


@dataclass(frozen=True)
class ModelResponse:
    text: str
    tool_calls: tuple[ToolCall, ...] = ()
    usage: TokenUsage = field(default_factory=TokenUsage)
    stop: Literal["end_turn", "tool_use", "max_tokens", "other"] = "end_turn"


class ModelError(Exception):
    """The model call failed. `transient` errors (timeouts, rate limits, 5xx) were already retried."""

    def __init__(self, message: str, *, transient: bool) -> None:
        super().__init__(message)
        self.transient = transient


class ModelPort(Protocol):
    def complete(self, request: ModelRequest) -> ModelResponse: ...


# --- tools -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ToolAction:
    """What a tool call would do, so governance can decide before it runs."""

    kind: ToolKind
    paths: tuple[str, ...] = ()
    command: str | None = None
    ticket_status: str | None = None


class ToolInputError(Exception):
    """The tool input does not match the tool's JSON schema (or names an unknown tool)."""


class ToolPort(Protocol):
    def known(self) -> frozenset[str]: ...

    def specs(self, names: Iterable[str]) -> tuple[ToolSpec, ...]: ...

    def describe(self, call: ToolCall) -> ToolAction:
        """Validate the input and say what the call would touch. Raises ToolInputError."""
        ...

    def execute(self, call: ToolCall, *, dry_run: bool) -> ToolResult: ...


# --- governance, seen from execution (implemented by governance.application) ---------------------


@dataclass(frozen=True)
class Authorization:
    verdict: Literal["allow", "deny", "needs_approval"]
    reason: str
    gate_kind: str | None = None


class Authorizer(Protocol):
    def authorize(
        self,
        *,
        role: str,
        tool: str,
        action: ToolAction,
        pre_approved: bool,
    ) -> Authorization: ...


class GateRequester(Protocol):
    def request_gate(self, *, kind: str, reason: str, run_id: str, ticket_id: str | None) -> str:
        """Open a Gate and return its id."""
        ...


# --- persistence -----------------------------------------------------------------------------------


class RunRepository(Protocol):
    def append(self, run_id: RunId, events: Sequence[DomainEvent]) -> None: ...

    def load(self, run_id: RunId) -> list[DomainEvent]: ...

    def exists(self, run_id: RunId) -> bool: ...

    def list_ids(self) -> list[RunId]: ...
