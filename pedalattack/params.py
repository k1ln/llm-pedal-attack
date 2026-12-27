"""One MIDI-controllable pedal parameter and how its values map to MIDI. Pedal definitions live in pedals/."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Kind(str, Enum):
    KNOB = "knob"            # continuous 0-127
    STEPPED = "stepped"      # N discrete values, drawn as a knob (interval, scale)
    CHOICE = "choice"        # few discrete values, drawn as a segmented switch
    TOGGLE = "toggle"        # on/off latch: 0 = off, 1-127 = on
    MOMENTARY = "momentary"  # footswitch: 127 on press, 0 on release
    TRIGGER = "trigger"      # fire-and-forget (sequence tap)


@dataclass(frozen=True)
class Param:
    key: str
    label: str
    cc: int
    kind: Kind
    options: tuple[str, ...] = ()
    default: int = 0

    @property
    def max(self) -> int:
        """Highest internal value. Knobs 0-127, choices 0..n-1, switches 0-1."""
        if self.kind is Kind.KNOB:
            return 127
        if self.kind in (Kind.STEPPED, Kind.CHOICE):
            return len(self.options) - 1
        return 1

    def clamp(self, value: int) -> int:
        return max(0, min(self.max, int(value)))

    def to_wire(self, value: int) -> int:
        """Internal value -> CC value that goes to the pedal."""
        if self.kind in (Kind.TOGGLE, Kind.MOMENTARY, Kind.TRIGGER):
            return 127 if value else 0
        return self.clamp(value)

    def from_wire(self, wire: int, learned: bool = False) -> int:
        """CC value -> internal value.

        `learned` means the CC came from a user-mapped controller knob/button rather than
        from the pedal itself, so it spans 0-127 and gets scaled onto the parameter's range.
        """
        wire = max(0, min(127, int(wire)))
        if self.kind is Kind.KNOB:
            return wire
        if self.kind in (Kind.STEPPED, Kind.CHOICE):
            return min(self.max, wire * len(self.options) // 128) if learned else min(self.max, wire)
        return int(wire >= 64) if learned else int(wire > 0)
