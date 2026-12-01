"""Errors raised by domain code when an invariant would be broken."""


class DomainError(Exception):
    """An operation would break a business rule (invariant) of an aggregate or value object."""
