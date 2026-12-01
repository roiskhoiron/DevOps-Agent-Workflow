"""Value objects of the workflow context (terms: docs/glossary.md)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from agent.shared.errors import DomainError
from agent.shared.ids import TicketId

_SLUG = re.compile(r"^[a-z][a-z0-9-]{1,40}$")


@dataclass(frozen=True)
class RoleName:
    """`name:` of agents/<peran>.md, e.g. `coder`, `spv`."""

    value: str

    def __post_init__(self) -> None:
        if not _SLUG.match(self.value):
            raise DomainError(f"nama peran tidak valid: {self.value!r}")

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class EpicId:
    value: str

    def __post_init__(self) -> None:
        if not re.match(r"^[a-z0-9][a-z0-9-]{2,63}$", self.value):
            raise DomainError(f"EpicId tidak valid: {self.value!r}")

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class RetryLimit:
    """Failed rounds allowed before escalating to a Gate ("lewat 2 putaran", develop-tiket step 7)."""

    max_failed_rounds: int = 2

    def __post_init__(self) -> None:
        if self.max_failed_rounds < 0:
            raise DomainError("RetryLimit tidak boleh negatif")

    def exceeded(self, failed_rounds: int) -> bool:
        return failed_rounds > self.max_failed_rounds


class TicketStatus(StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    READY_TO_REVIEW = "ready_to_review"
    DONE = "done"


class Actor(StrEnum):
    AGENT = "agent"
    HUMAN = "human"


class HandoffStatus(StrEnum):
    READY = "ready"  # Siap / Lulus
    NEEDS_ANSWER = "needs_answer"  # Butuh jawaban
    BLOCKED = "blocked"  # Tidak bisa / Tertahan
    FAILED = "failed"  # Gagal


class ValidationDecision(StrEnum):
    FEASIBLE = "feasible"  # Layak
    FEASIBLE_WITH_NOTES = "feasible_with_notes"  # Layak dengan catatan
    NOT_FEASIBLE = "not_feasible"  # Tidak layak


def _safe_relative(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    return bool(path) and not path.startswith(("/", "~")) and ".." not in parts


@dataclass(frozen=True)
class Handoff:
    """What one Role hands to the next: inputs read, outputs produced, status, next role."""

    ticket_id: TicketId
    skill: str
    from_role: RoleName
    to_role: RoleName | None  # None = last step of the flow
    status: HandoffStatus
    summary: str
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.skill:
            raise DomainError("Handoff butuh nama skill")
        if not self.summary.strip():
            raise DomainError("Handoff butuh ringkasan")
        bad = [p for p in (*self.inputs, *self.outputs) if not _safe_relative(p)]
        if bad:
            raise DomainError(f"path Handoff harus relatif di dalam workspace: {bad}")
        if self.status is HandoffStatus.READY and self.to_role == self.from_role:
            raise DomainError("Handoff siap tidak boleh ke peran yang sama")
