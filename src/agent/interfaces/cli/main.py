"""`agent` command line.

    agent validate-config                       check config/runtime.yaml against the specs
    agent run <flow> <KODE>... [--apply]        start an Epic (dry-run unless --apply)
    agent resume <epic_id> [--apply]            continue an Epic (after a crash, or to retry)
    agent approve <gate_id> --by NAME [--note]  approve a Gate, then continue its Epic
    agent reject <gate_id> --by NAME --note T   reject a Gate (a reason is required), then continue
    agent status [epic_id]                      Epics, tickets, pending Gates
    agent logs <run_id|epic_id> [--json]        per-step log and run summary, from the event log
    agent eval [--role ROLE]                    run the evals with the scripted model

Common options: --workspace DIR (the infrastructure repo; default: current dir), --config FILE,
--provider fake --scenario FILE (scripted model, no API key).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

from agent.execution.application.observability import Pricing, run_summary, step_records
from agent.governance.application.authorize import GATE_KINDS
from agent.interfaces.cli.container import DEFAULT_CONFIG, MODEL_PROVIDERS, Container
from agent.shared.errors import DomainError
from agent.shared.ids import RunId
from agent.workflow.application.orchestration import EpicReport
from agent.workflow.application.ports import TicketNotFound
from agent.workflow.application.validate import ValidateConfig
from agent.workflow.domain.values import EpicId
from agent.workflow.infrastructure.spec_loader import ConfigError, load_config

TOOL_NAMES = frozenset(
    {"read_file", "list_dir", "search_text", "write_file", "run_command", "ticket_read", "ticket_update"}
)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent", description="DevOps agent runtime (owned harness).")
    p.add_argument("--workspace", type=Path, default=Path.cwd(), help="infrastructure repo (default: cwd)")
    p.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--provider", choices=["anthropic", "fake"], help="override model.provider")
    p.add_argument("--scenario", type=Path, help="scripted turns for --provider fake")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("validate-config")
    run = sub.add_parser("run")
    run.add_argument("flow")
    run.add_argument("tickets", nargs="+")
    resume = sub.add_parser("resume")
    resume.add_argument("epic_id")
    for name in ("approve", "reject"):
        g = sub.add_parser(name)
        g.add_argument("gate_id")
        g.add_argument("--by", required=True, help="name of the person deciding")
        g.add_argument("--note", default="")
    for cmd in (run, resume, sub.choices["approve"], sub.choices["reject"]):
        mode = cmd.add_mutually_exclusive_group()
        mode.add_argument(
            "--apply", action="store_true", help="really write files/tickets (default: dry-run)"
        )
        mode.add_argument(
            "--dry-run", action="store_true", help="record writes, do not perform them (default)"
        )
    status = sub.add_parser("status")
    status.add_argument("epic_id", nargs="?")
    logs = sub.add_parser("logs")
    logs.add_argument("target")
    logs.add_argument("--json", action="store_true")
    ev = sub.add_parser("eval")
    ev.add_argument("--role")
    ev.add_argument("--dir", type=Path, default=Path(__file__).resolve().parents[4] / "evals")
    return p


def _load(args: argparse.Namespace) -> Any:
    override: dict[str, Any] = {}
    if args.provider:
        override["provider"] = args.provider
    if args.scenario:
        override["scenario"] = str(args.scenario.resolve())
    return load_config(args.config, model_override=override or None)


def _print_report(report: EpicReport, dry_run: bool) -> None:
    print(f"Epic {report.epic_id} · flow {report.flow} · {'dry-run' if dry_run else 'APPLY'}")
    for t in report.tickets:
        state = (
            "dikeluarkan: " + (t.excluded_reason or "") if t.excluded_reason else (t.next_step or "selesai")
        )
        print(f"  {t.ticket_id:10} {t.status:16} handoff={t.handoffs:<3} langkah berikut: {state}")
        for g in t.pending_gates:
            print(f"    ⏸ menunggu Gate {g}")
            print(f"      agent approve {g} --by <nama>   |   agent reject {g} --by <nama> --note <alasan>")
    for w in report.warnings:
        print(f"  ! {w}")
    print("Selesai." if report.finished and not report.pending_gates else "")


def _validate(args: argparse.Namespace) -> int:
    try:
        loaded = _load(args)
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 1
    validate = ValidateConfig(TOOL_NAMES, GATE_KINDS, tuple(MODEL_PROVIDERS))
    problems = [str(p) for p in validate.execute(loaded.config)]
    if loaded.guard is not None:
        problems += [
            f"security.guard: butuh '{b}' di PATH"
            for b in ("bash", "jq", "python3", "git")
            if not shutil.which(b)
        ]
    c = loaded.config
    if problems:
        print("validate-config: GAGAL", *[f"- {p}" for p in problems], sep="\n", file=sys.stderr)
        return 1
    steps = sum(len(f) for f in c.flows.values())
    print(
        f"validate-config: OK — {len(c.roles)} peran, {len(c.skills)} skill, "
        f"{len(c.named_steps)} langkah bernama, {len(c.flows)} flow ({steps} langkah), "
        f"model {c.model.provider}/{c.model.model}"
    )
    return 0


def _logs(container: Container, target: str, as_json: bool) -> int:
    cfg = container.loaded.config
    pricing = Pricing(cfg.model.input_cost_per_mtok, cfg.model.output_cost_per_mtok)
    if _is_slug(target) and container.epics.exists(EpicId(target)):
        # an Epic's runs: run ids start with the ticket's KODE (see RunEpic._run_step)
        prefixes = tuple(
            f"{t.ticket_id.value.lower()}-" for t in container.epics.load(EpicId(target)).tickets
        )
        run_ids = [r for r in container.runs.list_ids() if str(r).startswith(prefixes)]
    else:
        run_ids = [RunId(target)]
    for rid in run_ids:
        events = container.runs.load(rid)
        for record in step_records(events, pricing, container.redact):
            print(json.dumps(record, ensure_ascii=False) if as_json else _human_step(record))
        summary = run_summary(events, pricing, container.redact)
        print(json.dumps({"summary": summary}, ensure_ascii=False) if as_json else _human_summary(summary))
    return 0


def _is_slug(text: str) -> bool:
    try:
        EpicId(text)
        return True
    except DomainError:
        return False


def _human_step(r: dict[str, Any]) -> str:
    tools = "; ".join(f"{t['tool']}{' ✗' if t['error'] else ''}" for t in r["tools"]) or "-"
    tokens = f"{r['input_tokens']}/{r['output_tokens']}"
    return f"[{r['run_id']}] #{r['step']} {r['role']} {r['duration_s']}s tok={tokens} tools: {tools}"


def _human_summary(s: dict[str, Any]) -> str:
    return (
        f"== {s['run_id']} ({s['role']}, {s['ticket']}): {s['status']} · {s['steps']} langkah · "
        f"{s['tool_calls']} tool ({s['denied']} ditolak) · token {s['input_tokens']}/{s['output_tokens']} · "
        f"≈ ${s['cost_usd']} · {s['duration_s']}s\n   {s['detail']}"
    )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "validate-config":
        return _validate(args)
    if args.command == "eval":
        from agent.interfaces.cli.evals import run_evals

        return run_evals(args.dir, args.config, role=args.role)
    try:
        loaded = _load(args)
        dry_run = not getattr(args, "apply", False)
        c = Container(loaded, args.workspace, dry_run=dry_run)
        if args.command == "run":
            _print_report(c.run_epic().start(args.flow, args.tickets), dry_run)
        elif args.command == "resume":
            _print_report(c.run_epic().continue_epic(args.epic_id), dry_run)
        elif args.command in ("approve", "reject"):
            if args.command == "approve":
                view = c.approve.execute(args.gate_id, args.by, args.note)
            else:
                view = c.reject.execute(args.gate_id, args.by, args.note)
            print(f"Gate {view.gate_id} ({view.kind}): {view.status} oleh {view.approver}")
            epic_id = c.epic_waiting_on(args.gate_id)
            if epic_id:
                _print_report(c.run_epic().continue_epic(epic_id), dry_run)
        elif args.command == "status":
            ids = [EpicId(args.epic_id)] if args.epic_id else c.epics.list_ids()
            for eid in ids:
                _print_report(c.run_epic().report(str(eid)), dry_run=True)
            for g in c.gate_query.pending():
                print(f"Gate tertunda {g.gate_id} ({g.kind}) tiket {g.ticket_id}: {g.reason}")
        elif args.command == "logs":
            return _logs(c, args.target, args.json)
        return 0
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (DomainError, TicketNotFound) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
