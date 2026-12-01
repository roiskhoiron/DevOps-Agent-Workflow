"""Value objects of the governance context. All immutable, all pure (no filesystem access).

Paths here are workspace-relative strings. Resolving symlinks to real paths is the tool adapter's job;
it must hand the *resolved* relative path to the policy.
"""

from __future__ import annotations

import posixpath
import shlex
from dataclasses import dataclass
from enum import StrEnum

from agent.shared.errors import DomainError

SHELL_OPERATORS = {";", "|", "||", "&", "&&", ">", ">>", "<", "<<", "2>", "2>&1"}


def normalize_relative(path: str) -> str | None:
    """Workspace-relative, normalized path; None when it is absolute or escapes the workspace."""
    if not path or path.startswith(("/", "~")) or "\x00" in path:
        return None
    norm = posixpath.normpath(path.replace("\\", "/"))
    if norm == ".." or norm.startswith("../"):
        return None
    return norm


@dataclass(frozen=True)
class PathScope:
    """Directories (workspace-relative) a Role may touch. "." = the whole workspace. Empty = nothing."""

    roots: tuple[str, ...]

    def __post_init__(self) -> None:
        norm = []
        for root in self.roots:
            n = normalize_relative(root)
            if n is None:
                raise DomainError(f"PathScope hanya boleh path relatif di dalam workspace: {root!r}")
            norm.append(n)
        object.__setattr__(self, "roots", tuple(sorted(set(norm))))

    def contains(self, path: str) -> bool:
        n = normalize_relative(path)
        if n is None:
            return False
        return any(root == "." or n == root or n.startswith(root + "/") for root in self.roots)


@dataclass(frozen=True)
class CommandAllowlist:
    """Allowed commands as argv prefixes, e.g. ("git", "status") allows `git status --short`."""

    prefixes: tuple[tuple[str, ...], ...]

    @classmethod
    def parse(cls, entries: list[str] | tuple[str, ...]) -> CommandAllowlist:
        prefixes = []
        for entry in entries:
            tokens = tuple(shlex.split(entry))
            if not tokens:
                raise DomainError("entri allowlist perintah kosong")
            prefixes.append(tokens)
        return cls(tuple(prefixes))

    def allows(self, command: str) -> bool:
        try:
            argv = shlex.split(command)
        except ValueError:  # unbalanced quotes
            return False
        if not argv or any(t in SHELL_OPERATORS or "$(" in t or "`" in t for t in argv):
            return False
        return any(tuple(argv[: len(p)]) == p for p in self.prefixes)


class ActionKind(StrEnum):
    READ = "read"
    WRITE = "write"
    EXECUTE = "execute"
    TICKET_READ = "ticket_read"
    TICKET_WRITE = "ticket_write"


@dataclass(frozen=True)
class ActionRequest:
    """What a tool call would do, described in governance terms (no execution types)."""

    tool: str
    kind: ActionKind
    paths: tuple[str, ...] = ()
    command: str | None = None
    ticket_status: str | None = None


class GateKind(StrEnum):
    VALIDATION = "validation"
    RISKY_CHANGE = "risky_change"
    OWNER_APPROVAL = "owner_approval"
    MERGE_APPROVAL = "merge_approval"
    RETURN_TO_TODO = "return_to_todo"
    RELEASE_CONFIRMATION = "release_confirmation"
    PRODUCTION_APPLIED = "production_applied"
    ESCALATION = "escalation"
    WRITE_APPROVAL = "write_approval"


class Verdict(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    NEEDS_APPROVAL = "needs_approval"


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str
    gate_kind: GateKind | None = None

    @property
    def allowed(self) -> bool:
        return self.verdict is Verdict.ALLOW
