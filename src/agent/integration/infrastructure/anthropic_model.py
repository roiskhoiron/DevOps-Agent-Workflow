"""AnthropicModelAdapter: ModelPort over the Anthropic Messages API (anti-corruption layer).

This is the only module that imports the provider SDK. It translates the runtime's own message types to
the Messages API and back; no SDK type leaves this file.

- Timeouts and retries: the SDK's own retries are off; this adapter retries only transient failures
  (timeouts, connection errors, 408, 429, 5xx incl. 529 overloaded) with exponential backoff + jitter.
  Anything else (400, 401, 403, 404, 422) fails at once as a non-transient ModelError.
- Thinking blocks are never sent back. The runtime trims old tool output near the context limit, which
  edits earlier turns; replaying thinking blocks after such an edit is rejected with a 400 by models that
  bind thinking to the conversation, while dropping all of them is allowed. Cost: the model's hidden
  reasoning is not carried between turns (docs/known-gaps.md).
- Network allowlist: the API host (base URL) must be in the configured allowlist.
- The API key is read by the SDK from the environment (ANTHROPIC_API_KEY or an `ant auth` profile);
  it is never logged or passed to tools.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlparse

import anthropic

from agent.execution.application.ports import (
    Message,
    ModelError,
    ModelRequest,
    ModelResponse,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
)
from agent.execution.domain.values import TokenUsage, ToolCall, thaw

TRANSIENT_STATUS = {408, 429}
StopKind = Literal["end_turn", "tool_use", "max_tokens", "other"]
STOP_MAP: dict[str, StopKind] = {"end_turn": "end_turn", "tool_use": "tool_use", "max_tokens": "max_tokens"}
REFUSAL_FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass(frozen=True)
class AnthropicSettings:
    model: str
    timeout_seconds: float = 120.0
    max_retries: int = 3
    effort: str | None = None
    refusal_fallback: bool = False
    base_delay: float = 1.0
    max_delay: float = 30.0


def to_api_messages(messages: tuple[Message, ...]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        content: list[dict[str, Any]] = []
        for b in m.blocks:
            if isinstance(b, TextBlock):
                if b.text:
                    content.append({"type": "text", "text": b.text})
            elif isinstance(b, ToolUseBlock):
                content.append(
                    {
                        "type": "tool_use",
                        "id": b.call.call_id,
                        "name": b.call.name,
                        "input": thaw(b.call.input),
                    }
                )
            elif isinstance(b, ToolResultBlock):
                content.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": b.result.call_id,
                        "content": b.result.content,
                        "is_error": b.result.is_error,
                    }
                )
        out.append({"role": m.role, "content": content or [{"type": "text", "text": "(kosong)"}]})
    return out


def from_api_response(resp: Any) -> ModelResponse:
    texts: list[str] = []
    calls: list[ToolCall] = []
    for block in resp.content:
        kind = getattr(block, "type", None)
        if kind == "text":
            texts.append(block.text)
        elif kind == "tool_use":
            calls.append(ToolCall(block.id, block.name, dict(block.input or {})))
        # thinking / fallback / other blocks are not part of the runtime's conversation
    u = resp.usage
    input_tokens = (
        (u.input_tokens or 0)
        + (getattr(u, "cache_creation_input_tokens", None) or 0)
        + (getattr(u, "cache_read_input_tokens", None) or 0)
    )
    stop = resp.stop_reason
    if stop == "refusal":
        details = getattr(resp, "stop_details", None)
        category = getattr(details, "category", None) if details is not None else None
        texts.append(f"[permintaan ditolak oleh model: kategori {category or 'tidak disebut'}]")
    mapped: StopKind = STOP_MAP.get(str(stop), "other")
    return ModelResponse(
        "\n".join(texts), tuple(calls), TokenUsage(input_tokens, u.output_tokens or 0), mapped
    )


def is_transient(exc: Exception) -> bool:
    if isinstance(exc, anthropic.APITimeoutError | anthropic.APIConnectionError):
        return True
    if isinstance(exc, anthropic.APIStatusError):
        return exc.status_code in TRANSIENT_STATUS or exc.status_code >= 500
    return False


class AnthropicModelAdapter:
    def __init__(
        self,
        settings: AnthropicSettings,
        *,
        network_allowlist: tuple[str, ...],
        client: Any | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self._sleep = sleep
        self._client = client or anthropic.Anthropic(timeout=settings.timeout_seconds, max_retries=0)
        host = urlparse(str(getattr(self._client, "base_url", "https://api.anthropic.com"))).hostname or ""
        if host not in network_allowlist:
            raise ModelError(
                f"host API {host!r} tidak ada di network_allowlist {list(network_allowlist)}", transient=False
            )

    def complete(self, request: ModelRequest) -> ModelResponse:
        kwargs: dict[str, Any] = {
            "model": self.settings.model,
            "max_tokens": request.max_output_tokens,
            "system": request.system,
            "messages": to_api_messages(request.messages),
            "tools": [
                {"name": t.name, "description": t.description, "input_schema": thaw(t.input_schema)}
                for t in request.tools
            ],
            "cache_control": {"type": "ephemeral"},  # system prompt + tools are stable: cache the prefix
        }
        if self.settings.effort:
            kwargs["output_config"] = {"effort": self.settings.effort}
        attempt = 0
        while True:
            try:
                if self.settings.refusal_fallback:
                    resp = self._client.beta.messages.create(
                        betas=[REFUSAL_FALLBACK_BETA], fallbacks="default", **kwargs
                    )
                else:
                    resp = self._client.messages.create(**kwargs)
                return from_api_response(resp)
            except anthropic.AnthropicError as exc:
                if not is_transient(exc):
                    raise ModelError(f"{type(exc).__name__}: {exc}", transient=False) from exc
                if attempt >= self.settings.max_retries:
                    raise ModelError(
                        f"{type(exc).__name__} setelah {attempt + 1} percobaan: {exc}", transient=True
                    ) from exc
                delay = min(
                    self.settings.base_delay * (2**attempt) + random.uniform(0, 1), self.settings.max_delay
                )
                attempt += 1
                self._sleep(delay)
