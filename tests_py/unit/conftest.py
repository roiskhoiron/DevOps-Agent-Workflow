"""Domain unit tests must not touch the network, the filesystem, or other processes.

Every test under tests_py/unit runs with socket, open() and subprocess disabled. A domain module that
tries I/O fails its tests (acceptance criterion 3).
"""

import builtins
import os
import socket
import subprocess
from collections.abc import Iterator
from typing import Any, NoReturn

import pytest


def _forbidden(what: str) -> Any:
    def fail(*_: Any, **__: Any) -> NoReturn:
        raise AssertionError(f"domain test attempted {what}")

    return fail


@pytest.fixture(autouse=True)
def no_io(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(socket, "socket", _forbidden("network access"))
    monkeypatch.setattr(socket, "create_connection", _forbidden("network access"))
    monkeypatch.setattr(builtins, "open", _forbidden("filesystem access"))
    monkeypatch.setattr(os, "open", _forbidden("filesystem access"))
    monkeypatch.setattr(subprocess, "Popen", _forbidden("a subprocess"))
    yield
