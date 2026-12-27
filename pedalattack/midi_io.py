"""Thin wrapper over mido: port discovery, output, and a thread-safe input queue."""
from __future__ import annotations

import queue

APP_PORT_NAME = "llm-pedal-attack"
NONE = "(none - log only)"
VIRTUAL = f"(virtual port: {APP_PORT_NAME})"

try:
    import mido
except ImportError:  # the GUI still starts, it just can't talk MIDI
    mido = None


class MidiIO:
    def __init__(self) -> None:
        self.out = None
        self.inp = None
        self.inbox: queue.Queue = queue.Queue()

    @property
    def available(self) -> bool:
        return mido is not None

    @staticmethod
    def output_names() -> list[str]:
        return [NONE, VIRTUAL, *(mido.get_output_names() if mido else [])]

    @staticmethod
    def input_names() -> list[str]:
        return [NONE, *(mido.get_input_names() if mido else [])]

    def open_output(self, name: str) -> None:
        if self.out:
            self.out.close()
            self.out = None
        if name == NONE or not name:
            return
        if mido is None:
            raise RuntimeError("mido / python-rtmidi not installed")
        self.out = mido.open_output(APP_PORT_NAME, virtual=True) if name == VIRTUAL else mido.open_output(name)

    def open_input(self, name: str) -> None:
        if self.inp:
            self.inp.close()
            self.inp = None
        if name == NONE or not name:
            return
        if mido is None:
            raise RuntimeError("mido / python-rtmidi not installed")
        self.inp = mido.open_input(name, callback=self._on_message)

    def _on_message(self, msg) -> None:  # runs on the rtmidi thread
        if msg.type in ("control_change", "program_change"):
            self.inbox.put(msg)

    def poll(self) -> list:
        msgs = []
        while True:
            try:
                msgs.append(self.inbox.get_nowait())
            except queue.Empty:
                return msgs

    def control_change(self, channel: int, cc: int, value: int) -> bool:
        return self._send("control_change", channel=channel, control=cc, value=value)

    def program_change(self, channel: int, program: int) -> bool:
        return self._send("program_change", channel=channel, program=program)

    def _send(self, kind: str, **kw) -> bool:
        if self.out is None:
            return False
        self.out.send(mido.Message(kind, **kw))
        return True

    def close(self) -> None:
        for port in (self.inp, self.out):
            if port:
                port.close()
        self.inp = self.out = None
