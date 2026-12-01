"""Load RuntimeConfig from config/runtime.yaml and the existing spec files. Nothing is hardcoded:
roles come from agents/<peran>.md, skills from skills/<nama>/SKILL.md, named steps from the flow's
SKILL.md, shared rules from skills/_shared/*.md.

Structural problems (missing file, bad YAML, wrong field type) are collected and raised together as a
ConfigError. Semantic checks (does every step have a role, policy, known tool...) are ValidateConfig's job.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from agent.governance.application.authorize import PolicySpec
from agent.integration.infrastructure.local_platforms import split_frontmatter
from agent.shared.errors import DomainError
from agent.workflow.application.config import Budgets, ModelSettings, RuntimeConfig
from agent.workflow.domain.flow import FlowStep, Role, Skill, SkillFlow
from agent.workflow.domain.values import RoleName


class ConfigError(Exception):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("konfigurasi tidak valid:\n" + "\n".join(f"- {p}" for p in problems))
        self.problems = problems


@dataclass(frozen=True)
class LoadedConfig:
    config: RuntimeConfig
    spec_root: Path  # the workflow repository (where agents/ and skills/ live)
    guard: Path | None


class _Problems:
    def __init__(self) -> None:
        self.items: list[str] = []

    def add(self, msg: str) -> None:
        self.items.append(msg)


def _read_spec(root: Path, rel: str, problems: _Problems) -> tuple[dict[str, Any], str] | None:
    path = (root / rel).resolve()
    if not str(path).startswith(str(root.resolve())):
        problems.add(f"{rel}: path spesifikasi harus di dalam repo workflow")
        return None
    if not path.is_file():
        problems.add(f"{rel}: file spesifikasi tidak ada")
        return None
    try:
        return split_frontmatter(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        problems.add(f"{rel}: frontmatter YAML rusak: {exc}")
        return None


def _strs(value: Any, where: str, problems: _Problems) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        problems.add(f"{where}: harus daftar string")
        return ()
    return tuple(value)


def _section(data: Mapping[str, Any], key: str, problems: _Problems) -> dict[str, Any]:
    value = data.get(key, {})
    if not isinstance(value, dict):
        problems.add(f"{key}: harus objek")
        return {}
    return value


def load_config(config_path: Path, *, model_override: dict[str, Any] | None = None) -> LoadedConfig:
    problems = _Problems()
    root = config_path.resolve().parent.parent
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError([f"{config_path}: tidak ada"]) from None
    except yaml.YAMLError as exc:
        raise ConfigError([f"{config_path}: YAML rusak: {exc}"]) from None
    if not isinstance(data, dict):
        raise ConfigError([f"{config_path}: isinya harus objek YAML"])
    if data.get("version") != 1:
        problems.add("version: harus 1")

    model_raw = _section(data, "model", problems) | (model_override or {})
    budgets_raw = _section(data, "budgets", problems)
    try:
        model = ModelSettings(**model_raw)
        budgets = Budgets(**budgets_raw)
    except TypeError as exc:
        raise ConfigError(
            [*problems.items, f"model/budgets: field tidak dikenal atau kurang: {exc}"]
        ) from None

    expand = str(root)

    def expand_cmd(c: str) -> str:
        return c.replace("${AGENT_WORKFLOW_DIR}", expand).replace("$AGENT_WORKFLOW_DIR", expand)

    shared_parts = []
    for rel in _strs(_section(data, "specs", problems).get("shared_rules"), "specs.shared_rules", problems):
        loaded = _read_spec(root, rel, problems)
        if loaded:
            shared_parts.append(f"<!-- {rel} -->\n{loaded[1].strip()}")

    roles: dict[str, Role] = {}
    policies: list[PolicySpec] = []
    for name, raw in _section(data, "roles", problems).items():
        if not isinstance(raw, dict):
            problems.add(f"roles.{name}: harus objek")
            continue
        loaded = _read_spec(root, str(raw.get("spec", "")), problems)
        if loaded is None:
            continue
        meta, body = loaded
        if meta.get("name") != name:
            problems.add(f"roles.{name}: name di {raw.get('spec')} adalah {meta.get('name')!r}")
            continue
        try:
            roles[name] = Role(RoleName(name), str(meta.get("description", "")), body.strip())
        except DomainError as exc:
            problems.add(f"roles.{name}: {exc}")
            continue
        policies.append(
            PolicySpec(
                role=name,
                tools=_strs(raw.get("tools"), f"roles.{name}.tools", problems),
                read=_strs(raw.get("read"), f"roles.{name}.read", problems),
                write=_strs(raw.get("write"), f"roles.{name}.write", problems),
                commands=tuple(
                    expand_cmd(c) for c in _strs(raw.get("commands"), f"roles.{name}.commands", problems)
                ),
                write_requires_approval=bool(raw.get("write_requires_approval", False)),
            )
        )

    skills: dict[str, Skill] = {}
    named_steps: dict[str, Skill] = {}
    flows: dict[str, SkillFlow] = {}
    for flow_name, raw in _section(data, "flows", problems).items():
        if not isinstance(raw, dict) or not isinstance(raw.get("steps"), list):
            problems.add(f"flows.{flow_name}: butuh spec dan daftar steps")
            continue
        flow_spec = _read_spec(root, str(raw.get("spec", "")), problems)
        steps: list[FlowStep] = []
        for i, step in enumerate(raw["steps"], 1):
            where = f"flows.{flow_name}[{i}]"
            if (
                not isinstance(step, dict)
                or not isinstance(step.get("skill"), str)
                or not isinstance(step.get("role"), str)
            ):
                problems.add(f"{where}: butuh skill dan role (string)")
                continue
            skill_name = step["skill"]
            own = root / "skills" / skill_name / "SKILL.md"
            if own.is_file():
                if skill_name not in skills:
                    loaded = _read_spec(root, f"skills/{skill_name}/SKILL.md", problems)
                    if loaded:
                        meta, body = loaded
                        skills[skill_name] = Skill(skill_name, str(meta.get("description", "")), body.strip())
            elif flow_spec is not None:
                body = flow_spec[1]
                if f"/{skill_name}" not in body and f"`{skill_name}`" not in body:
                    problems.add(f"{where}: langkah {skill_name} tidak disebut di {raw.get('spec')}")
                named_steps[f"{flow_name}/{skill_name}"] = Skill(
                    skill_name,
                    f"langkah {skill_name} dari skill flow {flow_name}",
                    f"Kerjakan HANYA langkah `/{skill_name}` dari skill flow `{flow_name}` di bawah ini; "
                    f"langkah lain dikerjakan peran/langkah lain.\n\n{body.strip()}",
                )
            try:
                steps.append(FlowStep(skill_name, RoleName(step["role"]), step.get("gate_before")))
            except DomainError as exc:
                problems.add(f"{where}: {exc}")
        try:
            flows[flow_name] = SkillFlow(flow_name, tuple(steps))
        except DomainError as exc:
            problems.add(f"flows.{flow_name}: {exc}")

    platforms = _section(data, "platforms", problems)
    security = _section(data, "security", problems)
    guard_rel = security.get("guard")
    guard = (root / str(guard_rel)).resolve() if guard_rel else None
    if guard is not None and not guard.is_file():
        problems.add(f"security.guard: {guard_rel} tidak ada")
    approvers = {
        str(k): _strs(v, f"approvers.{k}", problems) for k, v in _section(data, "approvers", problems).items()
    }
    if problems.items:
        raise ConfigError(problems.items)
    config = RuntimeConfig(
        model=model,
        budgets=budgets,
        shared_rules="\n\n".join(shared_parts),
        roles=roles,
        skills=skills,
        flows=flows,
        policies=tuple(policies),
        approvers=approvers,
        ticket_platform=str(platforms.get("ticket", "local")),
        docs_platform=str(platforms.get("docs", "local")),
        command_allowlist_guard=str(guard) if guard else None,
        network_allowlist=_strs(security.get("network_allowlist"), "security.network_allowlist", problems),
        dry_run_safe_commands=tuple(
            expand_cmd(c)
            for c in _strs(security.get("dry_run_safe_commands"), "security.dry_run_safe_commands", problems)
        ),
        named_steps=named_steps,
    )
    return LoadedConfig(config, root, guard)
