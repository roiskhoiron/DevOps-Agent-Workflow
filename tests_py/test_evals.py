"""Run every eval (evals/<role>/*.yaml) as part of the test suite."""

from pathlib import Path

import pytest
import yaml

from agent.interfaces.cli.evals import run_eval

REPO = Path(__file__).resolve().parents[1]
EVALS = sorted((REPO / "evals").glob("*/*.yaml"))
EVALS = [e for e in EVALS if e.parent.name != "scenarios"]


def test_there_is_an_eval_per_required_behaviour() -> None:
    assert {e.parent.name for e in EVALS} >= {"spv", "coder", "validator", "reviewer", "release", "qa"}


@pytest.mark.parametrize("path", EVALS, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_eval(path: Path) -> None:
    result = run_eval(yaml.safe_load(path.read_text()), REPO / "config" / "runtime.yaml")
    assert result.passed, result.failures
