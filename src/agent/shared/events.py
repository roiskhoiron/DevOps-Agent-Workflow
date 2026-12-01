"""Base class for domain events. Events are immutable facts; `occurred_at` comes from the Clock."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, kw_only=True)
class DomainEvent:
    occurred_at: datetime
