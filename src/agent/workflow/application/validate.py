"""ValidateConfig: semantic checks of a loaded RuntimeConfig against the specs and the runtime.

Structural problems (missing spec file, bad YAML) are raised by the loader. This use case checks that the
pieces fit: every flow step names an existing role and skill, every role that runs has a deny-by-default
policy, every tool in a policy exists, gate kinds are real, the model is chosen, and only adapters that
exist are configured (model providers come from the composition root's registry, so a new provider is
one adapter plus one registry entry). It returns all problems at once.
"""

from __future__ import annotations

from dataclasses import dataclass

from agent.workflow.application.config import RuntimeConfig

SUPPORTED_PLATFORMS = ("local",)
PLACEHOLDERS = ("", "set-me", "changeme", "todo")


@dataclass(frozen=True)
class ConfigProblem:
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.where}: {self.message}"


@dataclass(frozen=True)
class ValidateConfig:
    known_tools: frozenset[str]
    gate_kinds: tuple[str, ...]
    providers: tuple[str, ...]

    def execute(self, config: RuntimeConfig) -> list[ConfigProblem]:
        problems: list[ConfigProblem] = []

        def add(where: str, message: str) -> None:
            problems.append(ConfigProblem(where, message))

        m = config.model
        if m.provider not in self.providers:
            add("model.provider", f"{m.provider!r} tidak didukung (pilihan: {', '.join(self.providers)})")
        if m.model.strip().lower() in PLACEHOLDERS:
            add("model.model", "belum diisi: tulis ID model yang dipakai (tidak ada default diam-diam)")
        for name, value in (
            ("model.max_output_tokens", m.max_output_tokens),
            ("model.max_context_tokens", m.max_context_tokens),
            ("budgets.max_steps", config.budgets.max_steps),
            ("budgets.max_total_tokens", config.budgets.max_total_tokens),
            ("budgets.max_denials", config.budgets.max_denials),
        ):
            if value <= 0:
                add(name, "harus lebih dari 0")
        if config.budgets.retry_limit < 0:
            add("budgets.retry_limit", "tidak boleh negatif")
        if not config.shared_rules.strip():
            add("shared_rules", "aturan bersama kosong (skills/_shared/*.md)")

        used_roles: set[str] = set()
        for flow in config.flows.values():
            for i, step in enumerate(flow.steps, 1):
                where = f"flows.{flow.name}[{i}]"
                used_roles.add(step.role.value)
                if step.role.value not in config.roles:
                    add(where, f"peran {step.role} tidak ada di agents/")
                if config.skill_for(flow.name, step.skill) is None:
                    add(where, f"skill {step.skill} tidak dikenal")
                if step.gate_before and step.gate_before not in self.gate_kinds:
                    add(where, f"gate {step.gate_before!r} bukan GateKind ({', '.join(self.gate_kinds)})")

        policy_roles = {p.role for p in config.policies}
        for role in sorted(used_roles - policy_roles):
            add(f"roles.{role}", "dipakai di flow tapi tidak punya kebijakan izin (deny by default)")
        for p in config.policies:
            if p.role not in config.roles:
                add(f"roles.{p.role}", "kebijakan untuk peran yang tidak ada di agents/")
            for tool in p.tools:
                if tool not in self.known_tools:
                    add(
                        f"roles.{p.role}.tools",
                        f"tool {tool!r} tidak ada (tersedia: {sorted(self.known_tools)})",
                    )
            if "run_command" in p.tools and not p.commands:
                add(f"roles.{p.role}.commands", "run_command diizinkan tapi allowlist perintah kosong")
            if "run_command" not in p.tools and p.commands:
                add(f"roles.{p.role}.commands", "allowlist perintah ada tapi run_command tidak diizinkan")

        for kind in config.approvers:
            if kind not in self.gate_kinds:
                add(f"approvers.{kind}", "bukan GateKind")
        if config.ticket_platform not in SUPPORTED_PLATFORMS:
            add("platforms.ticket", f"{config.ticket_platform!r}: runtime 1.0 hanya punya adapter lokal")
        if config.docs_platform not in SUPPORTED_PLATFORMS:
            add("platforms.docs", f"{config.docs_platform!r}: runtime 1.0 hanya punya adapter lokal")
        return problems
