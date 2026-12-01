from types import SimpleNamespace as NS
from typing import Any

import anthropic
import httpx2
import pytest

from agent.execution.application.ports import (
    Message,
    ModelError,
    ModelRequest,
    TextBlock,
    ToolResultBlock,
    ToolSpec,
    ToolUseBlock,
)
from agent.execution.domain.values import ToolCall, ToolResult
from agent.integration.infrastructure.anthropic_model import (
    AnthropicModelAdapter,
    AnthropicSettings,
    is_transient,
)

REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def status_error(cls: type[anthropic.APIStatusError], code: int) -> anthropic.APIStatusError:
    return cls(f"http {code}", response=httpx2.Response(code, request=REQ), body=None)


def ok_response(**kw: Any) -> NS:
    content = kw.get("content") or [
        NS(type="thinking", thinking=""),
        NS(type="text", text="saya baca dulu"),
        NS(type="tool_use", id="toolu_1", name="read_file", input={"path": "a.md"}),
    ]
    usage = NS(
        input_tokens=10, output_tokens=5, cache_creation_input_tokens=100, cache_read_input_tokens=1000
    )
    return NS(
        content=content, usage=usage, stop_reason=kw.get("stop", "tool_use"), stop_details=kw.get("details")
    )


class StubMessages:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes, self.calls = outcomes, []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def adapter(outcomes: list[Any], **settings: Any) -> tuple[AnthropicModelAdapter, StubMessages, list[float]]:
    stub = StubMessages(outcomes)
    client = NS(base_url="https://api.anthropic.com", messages=stub, beta=NS(messages=stub))
    sleeps: list[float] = []
    opts = {"model": "claude-opus-5-5", "max_retries": 3} | settings
    a = AnthropicModelAdapter(
        AnthropicSettings(**opts),
        network_allowlist=("api.anthropic.com",),
        client=client,
        sleep=sleeps.append,
    )
    return a, stub, sleeps


REQUEST = ModelRequest(
    "system prompt",
    (
        Message("user", (TextBlock("tugas"),)),
        Message(
            "assistant",
            (TextBlock(""), ToolUseBlock(ToolCall("c1", "read_file", {"path": "a.md", "o": {"x": [1]}}))),
        ),
        Message("user", (ToolResultBlock(ToolResult("c1", "isi", True)),)),
    ),
    (ToolSpec("read_file", "baca", {"type": "object", "properties": {}}, "read"),),
    4096,
)


def test_request_translation_and_response_mapping() -> None:
    a, stub, _ = adapter([ok_response()], effort="high")
    resp = a.complete(REQUEST)
    sent = stub.calls[0]
    assert (
        sent["model"] == "claude-opus-5-5"
        and sent["max_tokens"] == 4096
        and sent["system"] == "system prompt"
    )
    assert sent["cache_control"] == {"type": "ephemeral"} and sent["output_config"] == {"effort": "high"}
    assert (
        "thinking" not in sent and "tool_choice" not in sent
    )  # thinking can't be disabled; forced choice 400s
    assert sent["messages"][1]["content"] == [
        {"type": "tool_use", "id": "c1", "name": "read_file", "input": {"path": "a.md", "o": {"x": [1]}}}
    ]  # empty text dropped, input thawed to plain JSON
    assert sent["messages"][2]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "c1",
        "content": "isi",
        "is_error": True,
    }
    assert sent["tools"] == [
        {"name": "read_file", "description": "baca", "input_schema": {"type": "object", "properties": {}}}
    ]
    assert resp.text == "saya baca dulu" and resp.stop == "tool_use"
    assert resp.tool_calls == (ToolCall("toolu_1", "read_file", {"path": "a.md"}),)
    assert (
        resp.usage.input_tokens == 1110 and resp.usage.output_tokens == 5
    )  # cached input counts toward budget


def test_refusal_fallback_uses_the_beta_endpoint_with_default_fallbacks() -> None:
    a, stub, _ = adapter([ok_response()], refusal_fallback=True)
    a.complete(REQUEST)
    assert (
        stub.calls[0]["betas"] == ["server-side-fallback-2026-07-01"]
        and stub.calls[0]["fallbacks"] == "default"
    )


def test_refusal_is_reported_in_text() -> None:
    a, _, _ = adapter(
        [ok_response(content=[NS(type="text", text="")], stop="refusal", details=NS(category="cyber"))]
    )
    resp = a.complete(REQUEST)
    assert resp.stop == "other" and "ditolak oleh model: kategori cyber" in resp.text


@pytest.mark.parametrize(
    "exc",
    [
        anthropic.APITimeoutError(request=REQ),
        anthropic.APIConnectionError(request=REQ),
        status_error(anthropic.RateLimitError, 429),
        status_error(anthropic.InternalServerError, 500),
        status_error(anthropic.APIStatusError, 529),
        status_error(anthropic.APIStatusError, 408),
    ],
)
def test_transient_errors_are_retried_with_backoff(exc: Exception) -> None:
    assert is_transient(exc)
    a, stub, sleeps = adapter([exc, exc, ok_response()])
    assert a.complete(REQUEST).stop == "tool_use"
    assert len(stub.calls) == 3 and len(sleeps) == 2 and sleeps[0] < sleeps[1] + 1.0


def test_gives_up_after_max_retries_as_transient() -> None:
    exc = status_error(anthropic.RateLimitError, 429)
    a, stub, sleeps = adapter([exc] * 5, max_retries=2)
    with pytest.raises(ModelError) as err:
        a.complete(REQUEST)
    assert err.value.transient and len(stub.calls) == 3 and len(sleeps) == 2


@pytest.mark.parametrize(
    ("cls", "code"),
    [
        (anthropic.BadRequestError, 400),
        (anthropic.AuthenticationError, 401),
        (anthropic.PermissionDeniedError, 403),
        (anthropic.NotFoundError, 404),
    ],
)
def test_client_errors_fail_at_once(cls: type[anthropic.APIStatusError], code: int) -> None:
    exc = status_error(cls, code)
    assert not is_transient(exc)
    a, stub, sleeps = adapter([exc, ok_response()])
    with pytest.raises(ModelError) as err:
        a.complete(REQUEST)
    assert not err.value.transient and len(stub.calls) == 1 and sleeps == []


def test_api_host_must_be_in_the_network_allowlist() -> None:
    client = NS(base_url="https://evil.example.com", messages=StubMessages([]))
    with pytest.raises(ModelError, match="network_allowlist"):
        AnthropicModelAdapter(AnthropicSettings("m"), network_allowlist=("api.anthropic.com",), client=client)
