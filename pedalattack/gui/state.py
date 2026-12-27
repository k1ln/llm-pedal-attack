"""Last-known value of every parameter. Pedals can't be queried, so this is what we last sent/received."""
from __future__ import annotations

from typing import Callable

from ..pedal import Pedal

Listener = Callable[[str, int, str], None]  # key, value, source ("ui" | "midi" | "load")


class State:
    def __init__(self, pedal: Pedal) -> None:
        self.pedal = pedal
        self.values: dict[str, int] = pedal.defaults()
        self._listeners: list[Listener] = []

    def subscribe(self, fn: Listener) -> None:
        self._listeners.append(fn)

    def set(self, key: str, value: int, source: str = "ui") -> bool:
        """Store a value; returns True if it changed. Listeners are notified either way when source is "midi"."""
        value = self.pedal.by_key[key].clamp(value)
        changed = self.values[key] != value
        self.values[key] = value
        if changed or source == "midi":
            for fn in self._listeners:
                fn(key, value, source)
        return changed

    def load(self, values: dict[str, int]) -> None:
        for key, value in values.items():
            if key in self.pedal.by_key:
                self.set(key, value, "load")
