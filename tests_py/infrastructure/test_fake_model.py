from pathlib import Path

import pytest

from agent.execution.application.ports import Message, ModelError, ModelRequest, TextBlock
from agent.integration.infrastructure.fake_model import FakeModelAdapter

SCENARIO = {
    "steps": {
        "write-runbook": [
            {
                "text": "tulis",
                "tool_calls": [
                    {"name": "write_file", "input": {"path": "docs/runbooks/{ticket}.md", "content": "x"}}
                ],
            },
            {
                "tool_calls": [
                    {"name": "submit_handoff", "input": {"status": "ready", "summary": "{skill} ok"}}
                ]
            },
        ]
    },
    "default": [
        {
            "tool_calls": [
                {"name": "submit_handoff", "input": {"status": "ready", "summary": "langkah {skill}"}}
            ]
        }
    ],
}


def fake_request(skill: str, assistant_turns: int) -> ModelRequest:
    msgs = [Message("user", (TextBlock(f"# Tugas: langkah `{skill}` untuk tiket OPS-12\n\n..."),))]
    for _ in range(assistant_turns):
        msgs += [Message("assistant", (TextBlock("x"),)), Message("user", (TextBlock("y"),))]
    return ModelRequest("sys", tuple(msgs), (), 100)


def test_fake_model_is_scripted_per_step_and_stateless() -> None:
    fake = FakeModelAdapter(SCENARIO)
    first = fake.complete(fake_request("write-runbook", 0))
    assert first.tool_calls[0].input["path"] == "docs/runbooks/OPS-12.md" and first.stop == "tool_use"
    again = FakeModelAdapter(SCENARIO).complete(
        fake_request("write-runbook", 1)
    )  # new process, same position
    assert (
        again.tool_calls[0].name == "submit_handoff"
        and again.tool_calls[0].input["summary"] == "write-runbook ok"
    )
    assert (
        fake.complete(fake_request("review-code", 0)).tool_calls[0].input["summary"] == "langkah review-code"
    )
    with pytest.raises(ModelError, match="skenario habis"):
        fake.complete(fake_request("write-runbook", 2))
    assert first.usage.input_tokens > 0


def test_fake_model_from_file(tmp_path: Path) -> None:
    p = tmp_path / "s.yaml"
    p.write_text("default:\n  - text: halo\n")
    assert FakeModelAdapter.from_file(p).complete(fake_request("x", 0)).text == "halo"
    p.write_text("steps: [1, 2]")
    with pytest.raises(ModelError):
        FakeModelAdapter.from_file(p)
