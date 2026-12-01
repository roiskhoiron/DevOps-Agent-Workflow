"""RuntimeConfig: everything the runtime needs, loaded by infrastructure from the specs and
config/runtime.yaml. Nothing here reads files."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from agent.governance.application.authorize import PolicySpec
from agent.workflow.domain.flow import Role, Skill, SkillFlow


@dataclass(frozen=True)
class ModelSettings:
    provider: str
    model: str
    max_output_tokens: int = 4096
    max_context_tokens: int = 150_000
    timeout_seconds: float = 60.0
    max_retries: int = 3
    input_cost_per_mtok: float = 0.0  # USD per million tokens, for the cost estimate in logs
    output_cost_per_mtok: float = 0.0


@dataclass(frozen=True)
class Budgets:
    max_steps: int = 30
    max_total_tokens: int = 400_000
    max_denials: int = 3
    retry_limit: int = 2


@dataclass(frozen=True)
class RuntimeConfig:
    model: ModelSettings
    budgets: Budgets
    shared_rules: str
    roles: Mapping[str, Role]
    skills: Mapping[str, Skill]
    flows: Mapping[str, SkillFlow]
    policies: tuple[PolicySpec, ...]
    approvers: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    ticket_platform: str = "local"
    docs_platform: str = "local"
    command_allowlist_guard: str | None = None  # path of hooks/guard.sh, used as a 2nd safety layer
    network_allowlist: tuple[str, ...] = ()

    def policy_for(self, role: str) -> PolicySpec | None:
        return next((p for p in self.policies if p.role == role), None)
