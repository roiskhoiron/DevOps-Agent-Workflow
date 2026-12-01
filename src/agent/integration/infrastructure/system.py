"""Real clock and id generator."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


def new_id(prefix: str) -> str:
    """'<slug of prefix>-<6 hex>': a valid RunId/EpicId/gate file name (lowercase, max 64 chars)."""
    slug = re.sub(r"[^a-z0-9-]+", "-", prefix.lower()).strip("-")[:56] or "x"
    return f"{slug}-{uuid.uuid4().hex[:6]}"
