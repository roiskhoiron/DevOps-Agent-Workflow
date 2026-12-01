import pytest

from agent.shared.errors import DomainError
from agent.shared.ids import RunId, TicketId


@pytest.mark.parametrize("value", ["OPS-12", "INFRA-1", "A2B-900"])
def test_ticket_id_accepts_kode(value: str) -> None:
    assert str(TicketId(value)) == value


@pytest.mark.parametrize("value", ["ops-12", "OPS12", "OPS-", "#12", "OPS-12 ", "-12", ""])
def test_ticket_id_rejects_anything_else(value: str) -> None:
    with pytest.raises(DomainError):
        TicketId(value)


def test_ticket_id_number_and_equality() -> None:
    assert TicketId("OPS-12").number == 12
    assert TicketId("OPS-12") == TicketId("OPS-12")
    assert len({TicketId("OPS-12"), TicketId("OPS-12")}) == 1


@pytest.mark.parametrize("value", ["", "ab", "Run-1", "../etc", "a b c", "x" * 65])
def test_run_id_rejects_unsafe_values(value: str) -> None:
    # RunId becomes a directory name under .agent/runs/: no traversal, no spaces, no uppercase
    with pytest.raises(DomainError):
        RunId(value)


def test_run_id_accepts_slug() -> None:
    assert str(RunId("20261201-ops-12-coder")) == "20261201-ops-12-coder"
