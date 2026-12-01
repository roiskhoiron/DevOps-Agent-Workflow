"""JSON codec for domain events and value objects (generic, reflection-based).

Encodes dataclasses, enums, datetimes, read-only mappings and tuples to plain JSON; decodes them back
using the dataclass type hints. Every event type that may appear in a log must be registered.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from collections.abc import Iterable, Mapping
from datetime import datetime
from enum import Enum
from typing import Any

from agent.shared.events import DomainEvent


class CodecError(Exception):
    pass


def encode(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: encode(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(k): encode(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [encode(v) for v in value]
    return value


def _decode(tp: Any, data: Any) -> Any:
    origin = typing.get_origin(tp)
    if origin in (typing.Union, types.UnionType):
        args = typing.get_args(tp)
        if data is None and type(None) in args:
            return None
        errors = []
        for arg in (a for a in args if a is not type(None)):
            try:
                return _decode(arg, data)
            except (CodecError, TypeError, ValueError, KeyError) as exc:
                errors.append(str(exc))
        raise CodecError(f"tidak cocok dengan {tp}: {errors}")
    if tp is Any:
        return data
    if origin is tuple:
        args = typing.get_args(tp)
        item = args[0] if args else Any
        return tuple(_decode(item, v) for v in data)
    if origin in (Mapping, dict, typing.get_origin(Mapping[str, Any])):
        return dict(data)
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        if not isinstance(data, dict):
            raise CodecError(f"{tp.__name__}: butuh objek")
        hints = typing.get_type_hints(tp)
        kwargs = {
            f.name: _decode(hints[f.name], data[f.name]) for f in dataclasses.fields(tp) if f.name in data
        }
        return tp(**kwargs)
    if isinstance(tp, type) and issubclass(tp, Enum):
        return tp(data)
    if tp is datetime:
        return datetime.fromisoformat(data)
    if tp in (str, int, float, bool):
        if not isinstance(data, tp) or (tp is int and isinstance(data, bool)):
            raise CodecError(f"butuh {tp.__name__}, dapat {type(data).__name__}")
        return data
    raise CodecError(f"tipe tidak didukung codec: {tp}")


class EventCodec:
    """Encodes events with their type name; decodes only registered types."""

    def __init__(self, event_types: Iterable[type[DomainEvent]]) -> None:
        self._types = {t.__name__: t for t in event_types}

    def to_record(self, event: DomainEvent) -> dict[str, Any]:
        name = type(event).__name__
        if name not in self._types:
            raise CodecError(f"event tidak terdaftar: {name}")
        return {"type": name, "data": encode(event)}

    def from_record(self, record: Mapping[str, Any]) -> DomainEvent:
        try:
            tp = self._types[record["type"]]
        except KeyError:
            raise CodecError(f"event tidak dikenal di log: {record.get('type')!r}") from None
        event = _decode(tp, record["data"])
        if not isinstance(event, DomainEvent):
            raise CodecError(f"{record['type']} bukan DomainEvent")
        return event


def decode_as(tp: type[Any], data: Any) -> Any:
    """Decode plain JSON `data` into an instance of the dataclass/enum type `tp`."""
    return _decode(tp, data)
