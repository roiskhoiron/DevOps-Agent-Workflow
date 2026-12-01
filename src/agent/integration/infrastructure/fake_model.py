"""FakeModelAdapter: a scripted ModelPort for dry runs, evals and CI (no network, no API key).

Scenario file (YAML):

    steps:                         # by step name (the skill of the current FlowStep)
      write-runbook:
        - text: "Saya tulis runbook dulu."
          tool_calls:
            - {name: write_file, input: {path: docs/runbooks/web.md, content: "..."}}
        - tool_calls:
            - name: submit_handoff
              input: {status: ready, summary: "runbook ditulis", outputs: [docs/runbooks/web.md]}
    default:                       # steps not listed above
      - tool_calls:
          - {name: submit_handoff, input: {status: ready, summary: "langkah {skill} untuk {ticket} selesai"}}

Stateless: the turn index is the number of assistant messages already in the conversation, so a Run that
is resumed in a new process (after `agent approve`) continues at the right turn. `{skill}` and `{ticket}`
are filled from the task message.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from agent.execution.application.ports import ModelError, ModelRequest, ModelResponse, TextBlock
from agent.execution.domain.values import TokenUsage, ToolCall

_TASK = re.compile(r"# Tugas: langkah `([^`]+)` untuk tiket (\S+)")


class FakeModelAdapter:
    def __init__(self, scenario: dict[str, Any]) -> None:
        steps = scenario.get("steps", {}) or {}
        if not isinstance(steps, dict):
            raise ModelError("skenario: 'steps' harus objek", transient=False)
        self._steps: dict[str, list[dict[str, Any]]] = steps
        self._default: list[dict[str, Any]] = scenario.get("default", []) or []

    @classmethod
    def from_file(cls, path: Path) -> FakeModelAdapter:
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise ModelError(f"skenario {path} tidak bisa dibaca: {exc}", transient=False) from exc
        return cls(data)

    def complete(self, request: ModelRequest) -> ModelResponse:
        first = request.messages[0].blocks[0] if request.messages and request.messages[0].blocks else None
        match = _TASK.search(first.text) if isinstance(first, TextBlock) else None
        skill, ticket = (match.group(1), match.group(2)) if match else ("?", "?")
        turns = self._steps.get(skill, self._default)
        index = sum(1 for m in request.messages if m.role == "assistant")
        if index >= len(turns):
            raise ModelError(f"skenario habis untuk langkah {skill} (giliran {index + 1})", transient=False)
        turn = turns[index]
        fill = {"skill": skill, "ticket": ticket}
        calls = tuple(
            ToolCall(f"fake-{skill}-{index}-{i}", str(c["name"]), _fill(c.get("input", {}), fill))
            for i, c in enumerate(turn.get("tool_calls", []) or [])
        )
        text = _fill(str(turn.get("text", "")), fill)
        chars = len(request.system) + sum(len(str(b)) for m in request.messages for b in m.blocks)
        usage = TokenUsage(chars // 4, max(1, len(text) // 4 + 20 * len(calls)))
        return ModelResponse(text, calls, usage, "tool_use" if calls else "end_turn")


def _fill(value: Any, fill: dict[str, str]) -> Any:
    if isinstance(value, str):
        for k, v in fill.items():
            value = value.replace("{" + k + "}", v)
        return value
    if isinstance(value, dict):
        return {k: _fill(v, fill) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, fill) for v in value]
    return value
