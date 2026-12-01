"""Identifiers shared across contexts (shared kernel)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from agent.shared.errors import DomainError

_TICKET = re.compile(r"^[A-Z][A-Z0-9]*-[0-9]+$")
_RUN = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")


@dataclass(frozen=True)
class TicketId:
    """KODE tiket: `<PREFIX>-<nomor>`, e.g. OPS-12 (skills/_shared/ticket-platform.md)."""

    value: str

    def __post_init__(self) -> None:
        if not _TICKET.match(self.value):
            raise DomainError(
                f"KODE tiket tidak valid: {self.value!r} (format <PREFIX>-<nomor>, mis. OPS-12)"
            )

    @property
    def number(self) -> int:
        return int(self.value.rsplit("-", 1)[1])

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class RunId:
    value: str

    def __post_init__(self) -> None:
        if not _RUN.match(self.value):
            raise DomainError(f"RunId tidak valid: {self.value!r}")

    def __str__(self) -> str:
        return self.value
