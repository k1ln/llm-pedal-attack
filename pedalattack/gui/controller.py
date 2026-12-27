"""Glue between UI, state and MIDI for one pedal: sends CCs, applies incoming MIDI, handles MIDI learn."""
from __future__ import annotations

import time
from typing import Callable

from ..midi_io import MidiIO
from ..params import Kind
from ..pedal import Pedal
from .state import State


class Controller:
    def __init__(self, state: State, midi: MidiIO, log: Callable[[str], None] = lambda s: None) -> None:
        self.pedal = state.pedal
        self.state = state
        self.midi = midi
        self.log = log
        self.channel = self.pedal.midi_channel  # 1-16; the pedal's MIDI channel
        self.forward = False                # relay mapped input from a controller on to the pedal
        self.learned: dict[int, str] = {}   # incoming CC -> param key
        self.learn_key: str | None = None
        self.bank = 0
        self.program = self.pedal.manual_preset if self.pedal.manual_preset is not None else 0
        self.on_learn_change: Callable[[str | None], None] = lambda key: None
        self.on_mapping_change: Callable[[], None] = lambda: None
        self.locked = False                 # True while a recording owns the pedal
        self.on_program: Callable[[int, int, str], None] = lambda bank, program, source: None

    # ---- outgoing -------------------------------------------------------------------------
    def _ch(self) -> int:
        return self.channel - 1

    def _send_cc(self, cc: int, wire: int, name: str) -> None:
        sent = self.midi.control_change(self._ch(), cc, wire)
        self.log(f"{'OUT' if sent else 'out (no port)'}  CC {cc:>3} = {wire:>3}   {name}")

    def _ignored(self) -> None:
        self.log("LOCKED  nothing sent: a recording owns the pedal. Press STOP in the attack window (or close it) to get control back")

    def user_set(self, key: str, value: int) -> None:
        """A UI widget changed `key` to `value` (internal value, see Param.to_wire)."""
        if self.locked:
            self._ignored()
            return
        param = self.pedal.by_key[key]
        if param.kind is not Kind.TRIGGER:
            self.state.set(key, value, "ui")
        self._send_cc(param.cc, param.to_wire(value), param.label)

    def midi_test_messages(self) -> list[tuple[int, int]]:
        """(cc, wire value) pairs that flip the pedal's on/off switch twice and end where it started: its LED blinks, so you
        can see whether MIDI arrives. Empty if the pedal profile has no such switch."""
        key = self.pedal.effect_on_key
        if key is None:
            return []
        param, cur = self.pedal.by_key[key], self.state.values[key]
        return [(param.cc, param.to_wire(v)) for v in (1 - cur, cur, 1 - cur, cur)]

    def send_all(self) -> None:
        """Push every stored value to the pedal (it cannot be read back)."""
        if self.locked:
            self._ignored()
            return
        for param in self.pedal.params:
            if param.kind in (Kind.MOMENTARY, Kind.TRIGGER):
                continue
            self.midi.control_change(self._ch(), param.cc, param.to_wire(self.state.values[param.key]))
        self.log(f"OUT  full state sync on channel {self.channel}")

    def apply_values(self, values: dict[str, int], pace: float = 0.003) -> None:
        """Set GUI state *and* pedal from a full parameter dict (used by the recording).

        Works while `locked`. `pace` spaces the CCs so slow MIDI interfaces don't drop messages.
        """
        for param in self.pedal.params:
            if param.kind in (Kind.MOMENTARY, Kind.TRIGGER) or param.key not in values:
                continue
            self.state.set(param.key, values[param.key], "ui")
            self.midi.control_change(self._ch(), param.cc, param.to_wire(self.state.values[param.key]))
            if pace:
                time.sleep(pace)
        self.log(f"OUT  applied {len(values)} parameters on channel {self.channel}")

    def send_program(self, bank: int, program: int, force: bool = False) -> None:
        if self.locked and not force:
            self._ignored()
            return
        self.bank, self.program = bank, program
        if self.pedal.bank_cc is not None:
            self.midi.control_change(self._ch(), self.pedal.bank_cc, bank)  # bank select before every PC
        sent = self.midi.program_change(self._ch(), program)
        self.log(f"{'OUT' if sent else 'out (no port)'}  bank {bank} program {program}")
        self.on_program(bank, program, "ui")

    # ---- MIDI learn -------------------------------------------------------------------------
    def toggle_learn(self, key: str) -> None:
        self.learn_key = None if self.learn_key == key else key
        self.on_learn_change(self.learn_key)
        if self.learn_key:
            self.log(f"LEARN  move a control on your MIDI controller for '{self.pedal.by_key[key].label}' ...")

    def clear_mappings(self) -> None:
        self.learned.clear()
        self.learn_key = None
        self.on_learn_change(None)
        self.on_mapping_change()
        self.log("LEARN  all mappings cleared")

    def incoming_for(self, key: str) -> int | None:
        return next((cc for cc, k in self.learned.items() if k == key), None)

    # ---- incoming ---------------------------------------------------------------------------
    def handle_midi(self, msg) -> None:
        if self.locked:
            return
        if msg.type == "program_change":
            self._apply_program(msg.program)
        elif msg.type == "control_change":
            self._handle_cc(msg.control, msg.value)

    def _apply_program(self, program: int) -> None:
        self.program = program
        self.log(f"IN   program change {program}")
        self.on_program(self.bank, program, "midi")

    def _handle_cc(self, cc: int, value: int) -> None:
        if self.learn_key:
            key, self.learn_key = self.learn_key, None
            self.learned = {c: k for c, k in self.learned.items() if k != key}
            self.learned[cc] = key
            self.on_learn_change(None)
            self.on_mapping_change()
            self.log(f"LEARN  CC {cc} -> {self.pedal.by_key[key].label}")
            return
        key = self.learned.get(cc)
        learned = key is not None
        if key is None:
            if cc == self.pedal.bank_cc:
                self.bank = min(max(0, (self.pedal.presets - 1) // 128), value)
                self.log(f"IN   bank select {self.bank}")
                self.on_program(self.bank, self.program, "midi")
                return
            if cc not in self.pedal.by_cc:
                return
            key = self.pedal.by_cc[cc].key
        param = self.pedal.by_key[key]
        self.log(f"IN   CC {cc:>3} = {value:>3}   {param.label}")
        if param.kind is Kind.TRIGGER:
            self.state.set(key, 0, "midi")  # no stored value; just makes the widget flash
            if self.forward:
                self._send_cc(param.cc, param.to_wire(1), param.label)
            return
        internal = param.from_wire(value, learned)
        self.state.set(key, internal, "midi")
        if self.forward:
            self._send_cc(param.cc, param.to_wire(internal), param.label)
