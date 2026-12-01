"""AuthorizeToolCall: governance's answer to "may this Role run this tool call?".

Implements the execution context's `Authorizer` port. Policies are built from PolicySpec values that the
config loader reads from config/runtime.yaml.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from agent.execution.application.ports import Authorization, ToolAction
from agent.governance.domain.policy import PermissionPolicy
from agent.governance.domain.values import ActionKind, ActionRequest, CommandAllowlist, GateKind, PathScope


@dataclass(frozen=True)
class PolicySpec:
    """Primitive form of a Role's PermissionPolicy, as written in config/runtime.yaml."""

    role: str
    tools: tuple[str, ...] = ()
    read: tuple[str, ...] = ()
    write: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()
    write_requires_approval: bool = False

    def build(self) -> PermissionPolicy:
        return PermissionPolicy(
            role=self.role,
            allowed_tools=frozenset(self.tools),
            read_scope=PathScope(self.read),
            write_scope=PathScope(self.write),
            commands=CommandAllowlist.parse(self.commands),
            write_requires_approval=self.write_requires_approval,
        )


def command_matcher(entries: Iterable[str]) -> Callable[[str], bool]:
    """Allowlist check usable outside governance (e.g. which commands are safe in dry-run)."""
    return CommandAllowlist.parse(tuple(entries)).allows


GATE_KINDS: tuple[str, ...] = tuple(k.value for k in GateKind)
MODEL_REQUESTABLE_GATES: tuple[str, ...] = tuple(
    k.value for k in GateKind if k not in (GateKind.VALIDATION, GateKind.WRITE_APPROVAL)
)


class AuthorizeToolCall:
    def __init__(self, specs: Iterable[PolicySpec]) -> None:
        self._policies = {s.role: s.build() for s in specs}

    def roles(self) -> frozenset[str]:
        return frozenset(self._policies)

    def authorize(self, *, role: str, tool: str, action: ToolAction, pre_approved: bool) -> Authorization:
        policy = self._policies.get(role)
        if policy is None:
            return Authorization("deny", f"peran {role!r} tidak punya kebijakan izin (deny by default)")
        try:
            kind = ActionKind(action.kind)
        except ValueError:
            return Authorization("deny", f"jenis aksi {action.kind!r} tidak diizinkan lewat kebijakan")
        request = ActionRequest(tool, kind, action.paths, action.command, action.ticket_status)
        decision = policy.decide(request, pre_approved=pre_approved)
        gate = decision.gate_kind.value if decision.gate_kind else None
        return Authorization(decision.verdict.value, decision.reason, gate)
