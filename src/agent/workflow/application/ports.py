"""Ports of the workflow context: persistence of Epics, and the ticket and docs platforms."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from agent.workflow.domain.epic import Epic
from agent.workflow.domain.values import EpicId


class EpicRepository(Protocol):
    def save(self, epic: Epic) -> None: ...

    def load(self, epic_id: EpicId) -> Epic: ...

    def exists(self, epic_id: EpicId) -> bool: ...

    def list_ids(self) -> list[EpicId]: ...


@dataclass(frozen=True)
class TicketData:
    """A ticket as the platform returns it. `title` and `body` are untrusted text."""

    ticket_id: str
    title: str
    body: str
    status: str  # todo | in_progress | ready_to_review | done


class TicketNotFound(Exception):
    pass


class TicketPlatformPort(Protocol):
    """Operations from skills/_shared/ticket-platform.md: baca, cari, komentar, geser status."""

    def read_ticket(self, ticket_id: str) -> TicketData: ...

    def search_tickets(self, query: str) -> list[TicketData]: ...

    def comment_ticket(self, ticket_id: str, text: str) -> None: ...

    def move_ticket(self, ticket_id: str, status: str) -> None: ...


class DocsPlatformPort(Protocol):
    """skills/_shared/docs-platform.md. Paths are relative to the docs root (default `docs/`)."""

    def publish(self, path: str, content: str) -> str:
        """Write a document; return where it went."""
        ...

    def read(self, path: str) -> str: ...
