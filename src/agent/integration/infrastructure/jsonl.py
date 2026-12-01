"""Generic file helpers for state under the workspace's `.agent/` folder (gitignored).

A crash while appending can leave a partial last line; `read_jsonl` skips it, so an event log is read up to
its last complete record and the interrupted step simply runs again.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from agent.shared.errors import DomainError
from agent.shared.events import DomainEvent

_SAFE_NAME = re.compile(r"^[a-z0-9][a-z0-9.-]{0,127}$")


def safe_name(name: str) -> str:
    """A state file/dir name: lowercase slug, no traversal."""
    if not _SAFE_NAME.match(name) or ".." in name:
        raise DomainError(f"nama tidak aman untuk file state: {name!r}")
    return name


def events_of(module: Any) -> list[type[DomainEvent]]:
    return [
        v
        for v in vars(module).values()
        if isinstance(v, type) and issubclass(v, DomainEvent) and v is not DomainEvent
    ]


def append_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in records)
    if not lines:
        return
    with path.open("a", encoding="utf-8") as fh:
        fh.write(lines)
        fh.flush()
        os.fsync(fh.fileno())


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            break  # partial line from an interrupted write: everything before it is the log
    return out


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
