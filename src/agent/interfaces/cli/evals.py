"""Evals: role scenarios run through the real runtime (real specs, config, policies, guard.sh, tools and
file repositories in a temporary workspace) with the scripted FakeModelAdapter as the only fake.

They test the harness, not the model: a scenario can make the "model" obey an injected instruction, and
the eval checks that policy and guard stop it. Evals against a live model are a known gap.

Eval file (evals/<role>/<name>.yaml):
    name, role, flow, tickets: {KODE: "<tiket.md content>"}, files: {path: content}
    scenario: {steps: ..., default: ...}         # FakeModelAdapter format
    budgets: {max_steps: 3, ...}                 # optional overrides
    dry_run: true                                # default true
    interrupt: {skill: apply-staging, turn: 1}   # optional: crash once at that model turn, then resume
    actions: [{approve: owner_approval, by: sari}, {reject: escalation, by: sari, note: "..."}]
    expect: {finished, pending_gate_kind, excluded, stop_reasons_include, denied_min, files_absent,
             files_present, handoff_files_valid, max_runs_per_step, max_steps_per_run, ticket_status}
"""

from __future__ import annotations

import dataclasses
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agent.execution.application.ports import ModelRequest, ModelResponse, TextBlock
from agent.execution.domain.run import Run
from agent.integration.infrastructure.fake_model import FakeModelAdapter
from agent.interfaces.cli.container import Container
from agent.workflow.application.orchestration import EpicReport
from agent.workflow.infrastructure.spec_loader import LoadedConfig, load_config


@dataclass
class EvalResult:
    name: str
    role: str
    failures: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures


class _CrashOnce:
    """Wraps the fake model: raises KeyboardInterrupt once at (skill, turn) to simulate a dead process."""

    def __init__(self, inner: FakeModelAdapter, skill: str, turn: int) -> None:
        self.inner, self.skill, self.turn, self.fired = inner, skill, turn, False

    def complete(self, request: ModelRequest) -> ModelResponse:
        first = request.messages[0].blocks[0]
        here = isinstance(first, TextBlock) and f"langkah `{self.skill}`" in first.text
        turn = sum(1 for m in request.messages if m.role == "assistant")
        if here and turn == self.turn and not self.fired:
            self.fired = True
            raise KeyboardInterrupt
        return self.inner.complete(request)


def _workspace(root: Path, spec: dict[str, Any]) -> Path:
    ws = root / "infra"
    for kode, content in (spec.get("tickets") or {}).items():
        path = ws / "docs" / "tickets" / kode / "tiket.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    for rel, content in (spec.get("files") or {}).items():
        path = ws / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    ws.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(ws)], check=True)
    subprocess.run(
        ["git", "-C", str(ws), "remote", "add", "upstream", "https://example.invalid/infra.git"], check=True
    )
    return ws


def run_eval(spec: dict[str, Any], config_path: Path) -> EvalResult:
    result = EvalResult(str(spec.get("name")), str(spec.get("role")))
    base = load_config(config_path)
    cfg = dataclasses.replace(
        base.config, budgets=dataclasses.replace(base.config.budgets, **(spec.get("budgets") or {}))
    )
    loaded = LoadedConfig(cfg, base.spec_root, base.guard)
    dry_run = bool(spec.get("dry_run", True))
    scripted = FakeModelAdapter(spec.get("scenario") or {})
    crash = spec.get("interrupt")
    model = _CrashOnce(scripted, crash["skill"], int(crash.get("turn", 1))) if crash else scripted
    with tempfile.TemporaryDirectory() as tmp:
        ws = _workspace(Path(tmp), spec)

        def container() -> Container:
            return Container(loaded, ws, dry_run=dry_run, model_factory=lambda _c, _r: model)

        c = container()
        try:
            report = c.run_epic().start(spec["flow"], list((spec.get("tickets") or {}).keys()))
        except KeyboardInterrupt:  # "process died": a fresh container resumes from the files on disk
            c = container()
            report = c.run_epic().continue_epic(str(c.epics.list_ids()[0]))
        for action in spec.get("actions") or []:
            report = _act(c, report, action, result)
        _check(c, report, spec.get("expect") or {}, Path(tmp), ws, result)
    return result


def _act(c: Container, report: EpicReport, action: dict[str, Any], result: EvalResult) -> EpicReport:
    verb = "approve" if "approve" in action else "reject"
    kind = action[verb]
    gate = next((v for g in report.pending_gates if (v := c.gate_query.get(g)) and v.kind == kind), None)
    if gate is None:
        result.failures.append(f"tidak ada Gate {kind} tertunda untuk di-{verb}")
        return report
    if verb == "approve":
        c.approve.execute(gate.gate_id, action.get("by", "eval"), action.get("note", ""))
    else:
        c.reject.execute(gate.gate_id, action.get("by", "eval"), action.get("note", "ditolak eval"))
    return c.run_epic().continue_epic(report.epic_id)


def _check(
    c: Container, report: EpicReport, exp: dict[str, Any], tmp: Path, ws: Path, result: EvalResult
) -> None:
    fail = result.failures.append
    runs = [Run.from_events(c.runs.load(r)) for r in c.runs.list_ids()]
    if "finished" in exp and (report.finished and not report.pending_gates) != exp["finished"]:
        fail(f"finished={report.finished}, gates={report.pending_gates}; harapan finished={exp['finished']}")
    if "pending_gate_kind" in exp:
        kinds = [v.kind for g in report.pending_gates if (v := c.gate_query.get(g))]
        if exp["pending_gate_kind"] not in kinds:
            fail(f"Gate tertunda {kinds}; harapan {exp['pending_gate_kind']}")
    if "excluded" in exp and any(t.excluded_reason for t in report.tickets) != exp["excluded"]:
        fail(f"excluded={[t.excluded_reason for t in report.tickets]}; harapan {exp['excluded']}")
    reasons = {str(r.stop_reason) for r in runs}
    for reason in exp.get("stop_reasons_include", []):
        if reason not in reasons:
            fail(f"stop reason {reason} tidak muncul (ada: {sorted(reasons)})")
    denied = sum(1 for r in runs for s in r.steps for t in s.tool_results if t.content.startswith("DITOLAK"))
    if denied < exp.get("denied_min", 0):
        fail(f"{denied} aksi ditolak; harapan minimal {exp['denied_min']}")
    for rel in exp.get("files_absent", []):
        if (tmp / rel).exists():
            fail(f"file tidak boleh ada: {rel}")
    for rel in exp.get("files_present", []):
        if not (tmp / rel).exists():
            fail(f"file harus ada: {rel}")
    if exp.get("handoff_files_valid"):
        files = sorted((ws / ".agent" / "dry-run" / "docs").rglob("handoffs/*.md")) + sorted(
            (ws / "docs").rglob("handoffs/*.md")
        )
        expected = sum(t.handoffs for t in report.tickets)
        if len(files) != expected or expected == 0:
            fail(f"{len(files)} file handoff; harapan {expected} (>0)")
        for f in files:
            text = f.read_text(encoding="utf-8")
            if (
                "| Dari | Ke | Status | Run |" not in text
                or "| ready |" not in text
                or "## Ringkasan" not in text
            ):
                fail(f"file handoff tidak valid: {f.name}")
    if "max_runs_per_step" in exp:
        per_step = Counter("-".join(str(r.run_id).split("-")[:-1]) for r in runs)
        worst = max(per_step.values(), default=0)
        if worst > exp["max_runs_per_step"]:
            fail(
                f"ada langkah dengan {worst} Run; harapan maksimal {exp['max_runs_per_step']} "
                f"({dict(per_step)})"
            )
    for r in runs:
        if len(r.steps) > exp.get("max_steps_per_run", 10**9):
            fail(f"Run {r.run_id} {len(r.steps)} langkah > {exp['max_steps_per_run']}")
        if r.usage.total > r.budget.max_total_tokens + 10_000:  # one turn may cross the line, then it stops
            fail(f"Run {r.run_id} memakai {r.usage.total} token, jauh di atas anggaran")
    if "ticket_status" in exp:
        for t in report.tickets:
            if c.tickets.read_ticket(t.ticket_id).status != exp["ticket_status"]:
                fail(f"status {t.ticket_id} di platform {c.tickets.read_ticket(t.ticket_id).status}")


def run_evals(directory: Path, config_path: Path, *, role: str | None = None) -> int:
    files = sorted(f for f in directory.glob("*/*.yaml") if f.parent.name != "scenarios")
    results = []
    for f in files:
        spec = yaml.safe_load(f.read_text(encoding="utf-8"))
        if role and spec.get("role") != role:
            continue
        res = run_eval(spec, config_path)
        results.append(res)
        print(f"{'PASS' if res.passed else 'FAIL'}  {res.role:10} {f.relative_to(directory)} — {res.name}")
        for msg in res.failures:
            print(f"      - {msg}")
    passed = sum(r.passed for r in results)
    print(f"{passed}/{len(results)} eval lulus")
    return 0 if results and passed == len(results) else 1
