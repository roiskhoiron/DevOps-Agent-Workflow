"""Role, Skill and SkillFlow: the configuration the specs define, as domain objects."""

from __future__ import annotations

from dataclasses import dataclass

from agent.shared.errors import DomainError
from agent.workflow.domain.values import RoleName


@dataclass(frozen=True)
class Role:
    """agents/<peran>.md: name, description, and the instructions (body) given to the model."""

    name: RoleName
    description: str
    instructions: str

    def __post_init__(self) -> None:
        if not self.instructions.strip():
            raise DomainError(f"peran {self.name} tanpa instruksi")


@dataclass(frozen=True)
class Skill:
    """skills/<nama>/SKILL.md, or a named step inside a flow's SKILL.md."""

    name: str
    description: str
    instructions: str

    def __post_init__(self) -> None:
        if not self.name:
            raise DomainError("Skill butuh nama")


@dataclass(frozen=True)
class FlowStep:
    """One position in a SkillFlow. `gate_before` names a governance GateKind value, or None."""

    skill: str
    role: RoleName
    gate_before: str | None = None

    def __post_init__(self) -> None:
        if not self.skill:
            raise DomainError("FlowStep butuh skill")


@dataclass(frozen=True)
class SkillFlow:
    """One of the five commands (validate-tiket, develop-tiket, ...), as an ordered list of steps."""

    name: str
    steps: tuple[FlowStep, ...]

    def __post_init__(self) -> None:
        if not self.name:
            raise DomainError("SkillFlow butuh nama")
        if not self.steps:
            raise DomainError(f"SkillFlow {self.name} tanpa langkah")

    def __len__(self) -> int:
        return len(self.steps)

    def step_at(self, position: int) -> FlowStep:
        if not 0 <= position < len(self.steps):
            raise DomainError(f"posisi {position} di luar flow {self.name} ({len(self.steps)} langkah)")
        return self.steps[position]

    def next_role(self, position: int) -> RoleName | None:
        """Role of the step after `position`, None after the last step."""
        return self.steps[position + 1].role if position + 1 < len(self.steps) else None

    @property
    def roles(self) -> frozenset[RoleName]:
        return frozenset(s.role for s in self.steps)
