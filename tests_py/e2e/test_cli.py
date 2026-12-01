"""Acceptance criterion 4: one full flow end to end in dry-run with the fake ModelPort, including a gate
pause, an approval, and a resume. Every command is a separate main() call (a fresh container), like
separate processes."""

import json
import subprocess
from pathlib import Path

import pytest

from agent.interfaces.cli.main import main

REPO = Path(__file__).resolve().parents[2]
SCENARIO = REPO / "evals" / "scenarios" / "happy-path.yaml"


@pytest.fixture
def ws(tmp_path: Path) -> Path:
    root = tmp_path / "infra"
    (root / "docs" / "tickets" / "OPS-1").mkdir(parents=True)
    (root / "docs" / "tickets" / "OPS-1" / "tiket.md").write_text(
        "# Pasang nginx\nAC: nginx aktif di staging.\n"
    )
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def agent(ws: Path, *args: str) -> int:
    return main(["--workspace", str(ws), "--provider", "fake", "--scenario", str(SCENARIO), *args])


def test_validate_config_passes_on_the_existing_specs(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate-config"]) == 0
    assert "validate-config: OK — 12 peran, 11 skill" in capsys.readouterr().out


def test_full_flow_gate_pause_approval_and_resume(ws: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert agent(ws, "run", "develop-tiket", "OPS-1") == 0
    out = capsys.readouterr().out
    assert "dry-run" in out and "menunggu Gate flow-develop-tiket-ops-1" in out
    gate = next(line.split()[-1] for line in out.splitlines() if "menunggu Gate" in line)
    epic = out.split()[1]

    assert agent(ws, "status") == 0
    status = capsys.readouterr().out
    assert f"Gate tertunda {gate} (owner_approval)" in status

    # a wrong approver cannot pass the gate when approvers are configured; anyone named can here
    assert agent(ws, "approve", gate, "--by", "sari", "--note", "setuju") == 0
    out = capsys.readouterr().out
    assert f"Gate {gate} (owner_approval): approved oleh sari" in out and "Selesai." in out

    handoffs = sorted((ws / ".agent/dry-run/docs/tickets/OPS-1/handoffs").glob("*.md"))
    assert len(handoffs) == 13 and handoffs[-1].name == "13-move-ticket.md"
    assert not (ws / "docs/runbooks/OPS-1.md").exists()  # dry-run: nothing written in the workspace
    assert (ws / ".agent/dry-run/files/docs/runbooks/OPS-1.md").exists()  # but previewed

    assert agent(ws, "logs", epic, "--json") == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    summaries = [x["summary"] for x in lines if "summary" in x]
    steps = [x for x in lines if "step" in x]
    assert len(summaries) == 13 and all(s["status"] == "completed" for s in summaries)
    assert {"run_id", "role", "tools", "duration_s", "input_tokens", "output_tokens", "cost_usd"} <= set(
        steps[0]
    )
    assert any(t["tool"] == "write_file" for s in steps for t in s["tools"])


def test_reject_requires_a_reason_and_excludes_the_ticket(
    ws: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    agent(ws, "run", "develop-tiket", "OPS-1")
    gate = next(line.split()[-1] for line in capsys.readouterr().out.splitlines() if "menunggu Gate" in line)
    assert agent(ws, "reject", gate, "--by", "sari") == 2  # no reason
    assert "alasan" in capsys.readouterr().err
    assert agent(ws, "reject", gate, "--by", "sari", "--note", "rollback belum jelas") == 0
    assert (
        "dikeluarkan: Gate owner_approval ditolak oleh sari: rollback belum jelas" in capsys.readouterr().out
    )


def test_unknown_ticket_and_flow_are_clear_errors(ws: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert agent(ws, "run", "develop-tiket", "OPS-404") == 2
    assert agent(ws, "run", "deploy-prod", "OPS-1") == 2
    err = capsys.readouterr().err
    assert "OPS-404" in err and "flow tidak dikenal: deploy-prod" in err


def test_apply_writes_into_the_workspace(ws: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert agent(ws, "run", "develop-tiket", "OPS-1", "--apply") == 0
    assert "APPLY" in capsys.readouterr().out
    assert (ws / "docs/runbooks/OPS-1.md").read_text().startswith("# Runbook OPS-1")
    assert (ws / "docs/tickets/OPS-1/handoffs/03-write-runbook.md").exists()
