import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from agent.governance.application.authorize import GATE_KINDS
from agent.workflow.application.validate import ValidateConfig
from agent.workflow.infrastructure.spec_loader import ConfigError, load_config

REPO = Path(__file__).resolve().parents[2]
TOOLS = frozenset(
    {"read_file", "list_dir", "search_text", "write_file", "run_command", "ticket_read", "ticket_update"}
)


def test_existing_specs_load_and_validate_cleanly() -> None:
    loaded = load_config(REPO / "config" / "runtime.yaml")
    c = loaded.config
    assert set(c.roles) == {
        p.stem for p in (REPO / "agents").glob("*.md")
    }  # every role file, nothing invented
    assert set(c.skills) == {p.parent.name for p in (REPO / "skills").glob("*/SKILL.md")} - set(c.flows)
    assert set(c.flows) == {"validate-tiket", "develop-tiket", "rilis-tiket", "branch-manager", "audit-issue"}
    assert c.roles["coder"].instructions.startswith("Kamu **Coder**")  # body of agents/coder.md
    assert "Documentation first" in c.shared_rules or "documentation first" in c.shared_rules.lower()
    assert c.skill_for("validate-tiket", "write-report") != c.skill_for("audit-issue", "write-report")
    assert c.skill_for("develop-tiket", "write-runbook") is c.skills["write-runbook"]
    qa = c.policy_for("qa")
    assert qa is not None and f"{REPO}/bin/lock.sh" in qa.commands  # $AGENT_WORKFLOW_DIR expanded
    assert loaded.guard == REPO / "hooks" / "guard.sh"
    assert ValidateConfig(TOOLS, GATE_KINDS, ("anthropic",)).execute(c) == []


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    for d in ("agents", "skills", "hooks", "config"):
        shutil.copytree(REPO / d, tmp_path / d)
    return tmp_path


def edit(root: Path, fn: Callable[[dict[str, Any]], None]) -> Path:
    path = root / "config" / "runtime.yaml"
    data = yaml.safe_load(path.read_text())
    fn(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True))
    return path


def problems_of(path: Path) -> str:
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    return "\n".join(exc.value.problems)


def test_missing_role_file_and_name_mismatch(copy: Path) -> None:
    (copy / "agents" / "qa.md").unlink()
    text = (copy / "agents" / "hoe.md").read_text().replace("name: hoe", "name: kepala")
    (copy / "agents" / "hoe.md").write_text(text)
    out = problems_of(copy / "config" / "runtime.yaml")
    assert (
        "agents/qa.md: file spesifikasi tidak ada" in out
        and "roles.hoe: name di agents/hoe.md adalah 'kepala'" in out
    )


def test_step_not_in_the_flow_spec_is_rejected(copy: Path) -> None:
    path = edit(
        copy,
        lambda d: d["flows"]["rilis-tiket"]["steps"].append(
            {"skill": "deploy-production", "role": "release"}
        ),
    )
    assert "langkah deploy-production tidak disebut di skills/rilis-tiket/SKILL.md" in problems_of(path)


def test_spec_path_outside_the_repo_is_rejected(copy: Path) -> None:
    path = edit(copy, lambda d: d["roles"]["coder"].update(spec="../../etc/passwd"))
    assert "harus di dalam repo workflow" in problems_of(path)


def test_bad_types_are_reported_together(copy: Path) -> None:
    def broken(d: dict) -> None:
        d["roles"]["coder"]["tools"] = "read_file"
        d["flows"]["audit-issue"]["steps"][0] = {"skill": 3}
        d["security"]["guard"] = "hooks/none.sh"
        d["version"] = 2

    out = problems_of(edit(copy, broken))
    for expected in (
        "roles.coder.tools: harus daftar string",
        "flows.audit-issue[1]",
        "security.guard",
        "version",
    ):
        assert expected in out


def test_unknown_model_field_and_bad_yaml(copy: Path) -> None:
    path = edit(copy, lambda d: d["model"].update(temperature=0.2))
    assert "field tidak dikenal" in problems_of(path)
    path.write_text("version: 1\nroles: [unclosed")
    assert "YAML rusak" in problems_of(path)
    with pytest.raises(ConfigError):
        load_config(copy / "config" / "missing.yaml")


def test_model_override_for_dry_runs(copy: Path) -> None:
    loaded = load_config(
        copy / "config" / "runtime.yaml", model_override={"provider": "fake", "scenario": "s.yaml"}
    )
    assert loaded.config.model.provider == "fake" and loaded.config.model.scenario == "s.yaml"
