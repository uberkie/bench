"""Legal-action values shared by the engine, players, and tests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def _freeze(value: Any) -> Any:
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    if isinstance(value, dict):
        return tuple(sorted((str(k), _freeze(v)) for k, v in value.items()))
    if isinstance(value, tuple):
        return tuple(_freeze(v) for v in value)
    return value


@dataclass(frozen=True)
class Action:
    type: str
    desc: str
    fields: tuple[tuple[str, Any], ...] = ()

    def get(self, key: str, default: Any = None) -> Any:
        for name, value in self.fields:
            if name == key:
                return value
        return default

    def as_dict(self) -> dict[str, Any]:
        return {"type": self.type, "description": self.desc, **dict(self.fields)}


def act(type_: str, desc: str, **fields: Any) -> Action:
    frozen = tuple(sorted((k, _freeze(v)) for k, v in fields.items()))
    return Action(type_, desc, frozen)
