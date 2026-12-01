"""Proves the no-I/O fixture is active (otherwise criterion 3 would be unverified)."""

import socket

import pytest


def test_open_is_blocked() -> None:
    with pytest.raises(AssertionError, match="filesystem"):
        open("/etc/hostname")  # noqa: SIM115


def test_socket_is_blocked() -> None:
    with pytest.raises(AssertionError, match="network"):
        socket.socket()
