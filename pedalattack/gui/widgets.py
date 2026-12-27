"""Canvas-drawn controls: Knob, Selector (segmented switch), Toggle/footswitch, TextButton, ProgramPanel.

Plain tk.Button ignores colours on macOS, so everything is drawn on canvases.
"""
from __future__ import annotations

import math
import tkinter as tk
from tkinter import font as tkfont
from typing import Callable

from ..params import Kind, Param

BG = "#0f1116"
PANEL = "#1a1d25"
EDGE = "#2b303c"
TEXT = "#e8eaf0"
DIM = "#7d8494"
TRACK = "#2c313d"
BODY = "#262a35"
ACCENT = "#7f8cff"
ACCENT_DK = "#2b3270"
SEG_OFF = "#232733"
LED_ON = "#43f59a"
LED_OFF = "#2a3a33"
AMBER = "#ffb02e"
FLASH = "#ffffff"
FONT = "Helvetica"


def _f(size: int = 9, weight: str = "bold") -> tuple:
    return (FONT, size, weight)


class _Ctl(tk.Canvas):
    """Shared behaviour: value, learn indicator, flash on incoming MIDI, CC caption."""

    def __init__(self, parent, param: Param, on_change: Callable[[Param, int], None],
                 on_learn: Callable[[Param], None], width: int, height: int) -> None:
        super().__init__(parent, width=width, height=height, bg=PANEL, highlightthickness=0, bd=0)
        self.param, self.on_change, self.on_learn = param, on_change, on_learn
        self.value = param.default
        self.flashing = self.learning = False
        self.caption = f"CC {param.cc}"
        for seq in ("<Button-2>", "<Button-3>", "<Control-Button-1>"):  # right-click / ctrl-click
            self.bind(seq, self._learn_click)

    def _learn_click(self, _e) -> str:
        self.on_learn(self.param)
        return "break"

    def set_value(self, value: int) -> None:
        if value != self.value:
            self.value = value
            self.redraw()

    def set_caption(self, incoming_cc: int | None) -> None:
        self.caption = f"CC {self.param.cc}" + (f" \u21e0 {incoming_cc}" if incoming_cc is not None else "")
        self.redraw()

    def set_learning(self, on: bool) -> None:
        self.learning = on
        self.redraw()

    def flash(self) -> None:
        self.flashing = True
        self.redraw()
        self.after(220, self._unflash)

    def _unflash(self) -> None:
        self.flashing = False
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        self._draw()

    def _draw(self) -> None:  # pragma: no cover
        raise NotImplementedError

    @property
    def ring(self) -> str:
        return AMBER if self.learning else FLASH if self.flashing else ACCENT


class Knob(_Ctl):
    """Rotary knob; drag vertically (shift = fine), scroll wheel, double-click resets."""

    def __init__(self, parent, param, on_change, on_learn, small: bool = False) -> None:
        self.r = 21 if small else 27
        super().__init__(parent, param, on_change, on_learn, 66 if small else 82, 2 * self.r + (46 if small else 50))
        self.cy = self.r + 7
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<Double-Button-1>", lambda e: self._user_set(self.param.default))
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Button-4>", lambda e: self._step(+1))
        self.bind("<Button-5>", lambda e: self._step(-1))
        self.redraw()

    def _user_set(self, value: int) -> None:
        value = self.param.clamp(round(value))
        if value != self.value:
            self.value = value
            self.redraw()
            self.on_change(self.param, value)

    def _press(self, e) -> None:
        self._last_y, self._acc = e.y, float(self.value)

    def _drag(self, e) -> None:
        scale = self.param.max / (900 if e.state & 1 else 170)  # shift held = fine
        self._acc = max(0.0, min(float(self.param.max), self._acc + (self._last_y - e.y) * scale))
        self._last_y = e.y
        self._user_set(self._acc)

    def _wheel(self, e) -> None:
        self._step(1 if e.delta > 0 else -1)

    def _step(self, direction: int) -> None:
        self._user_set(self.value + direction * (1 if self.param.kind is Kind.STEPPED else 2))

    def _text(self) -> str:
        return self.param.options[self.value] if self.param.kind is Kind.STEPPED else str(self.value)

    def _draw(self) -> None:
        w, r, cy = int(self["width"]), self.r, self.cy
        cx = w / 2
        frac = self.value / self.param.max
        box = (cx - r, cy - r, cx + r, cy + r)
        self.create_arc(*box, start=225, extent=-270, style="arc", width=5, outline=TRACK)
        if self.value > 0:
            self.create_arc(*box, start=225, extent=-270 * frac, style="arc", width=5, outline=self.ring)
        ri = r - 8
        self.create_oval(cx - ri, cy - ri, cx + ri, cy + ri, fill=BODY, outline=AMBER if self.learning else "#3a4050")
        a = math.radians(225 - 270 * frac)
        self.create_line(cx + ri * 0.2 * math.cos(a), cy - ri * 0.2 * math.sin(a),
                         cx + ri * 0.92 * math.cos(a), cy - ri * 0.92 * math.sin(a),
                         fill=TEXT, width=3, capstyle="round")
        y = cy + r + 9
        self.create_text(cx, y, text="LEARN\u2026" if self.learning else self._text(),
                         fill=AMBER if self.learning else ACCENT, font=_f(10))
        self.create_text(cx, y + 14, text=self.param.label.upper(), fill=TEXT, font=_f(8))
        self.create_text(cx, y + 26, text=self.caption, fill=DIM, font=_f(7, "normal"))


class Selector(_Ctl):
    """Segmented switch: exactly one option active (lit)."""

    def __init__(self, parent, param, on_change, on_learn) -> None:
        font = tkfont.Font(family=FONT, size=9, weight="bold")
        self.labels = [o.upper() for o in param.options]
        self.widths = [font.measure(t) + 20 for t in self.labels]
        width = max(sum(self.widths), 104) + 2
        super().__init__(parent, param, on_change, on_learn, width, 56)
        self.bind("<ButtonPress-1>", self._click)
        self.bind("<MouseWheel>", lambda e: self._pick(self.value + (1 if e.delta > 0 else -1)))
        self.redraw()

    def _click(self, e) -> None:
        x = 1
        for i, w in enumerate(self.widths):
            if x <= e.x < x + w:
                self._pick(i)
                return
            x += w

    def _pick(self, i: int) -> None:
        i = self.param.clamp(i)
        if i != self.value:
            self.value = i
            self.redraw()
            self.on_change(self.param, i)

    def _draw(self) -> None:
        self.create_text(2, 8, anchor="w", text=self.param.label.upper(),
                         fill=AMBER if self.learning else TEXT, font=_f(8))
        self.create_text(int(self["width"]) - 2, 8, anchor="e", text="LEARN\u2026" if self.learning else self.caption,
                         fill=AMBER if self.learning else DIM, font=_f(7, "normal"))
        x = 1
        for i, (label, w) in enumerate(zip(self.labels, self.widths)):
            on = i == self.value
            self.create_rectangle(x, 19, x + w - 2, 47, fill=ACCENT_DK if on else SEG_OFF,
                                  outline=self.ring if on else EDGE)
            self.create_text(x + w / 2 - 1, 32, text=label, fill=TEXT if on else DIM, font=_f(9))
            if on:  # LED strip
                self.create_rectangle(x + 3, 43, x + w - 5, 45, fill=LED_ON, outline="")
            x += w


class Toggle(_Ctl):
    """Latching switch with LED, momentary footswitch, or one-shot trigger."""

    def __init__(self, parent, param, on_change, on_learn) -> None:
        font = tkfont.Font(family=FONT, size=9, weight="bold")
        width = max(70, font.measure(param.label.upper()) + 36)
        super().__init__(parent, param, on_change, on_learn, width, 62)
        self.bind("<ButtonPress-1>", self._down)
        self.bind("<ButtonRelease-1>", self._up)
        self.redraw()

    def _down(self, _e) -> None:
        kind = self.param.kind
        if kind is Kind.TOGGLE:
            self.value = 0 if self.value else 1
            self.on_change(self.param, self.value)
        elif kind is Kind.MOMENTARY:
            self.value = 1
            self.on_change(self.param, 1)
        else:
            self.on_change(self.param, 1)
            self.flash()
        self.redraw()

    def _up(self, _e) -> None:
        if self.param.kind is Kind.MOMENTARY and self.value:
            self.value = 0
            self.on_change(self.param, 0)
            self.redraw()

    def _draw(self) -> None:
        w = int(self["width"])
        on = bool(self.value) or self.flashing
        self.create_rectangle(3, 6, w - 3, 42, fill=ACCENT_DK if on else SEG_OFF,
                              outline=AMBER if self.learning else (self.ring if on else EDGE), width=2 if self.learning else 1)
        if self.param.kind is Kind.TRIGGER:
            self.create_polygon(15, 18, 15, 30, 25, 24, fill=LED_ON if on else LED_OFF, outline="")
        else:
            self.create_oval(11, 18, 21, 28, fill=LED_ON if on else LED_OFF, outline="#0c1a14")
            if on:
                self.create_oval(8, 15, 24, 31, outline=LED_ON, width=1, stipple="gray50")
        self.create_text(w / 2 + 10, 24, text=self.param.label.upper(), fill=TEXT if on else DIM, font=_f(9))
        self.create_text(w / 2, 52, text="LEARN\u2026" if self.learning else self.caption,
                         fill=AMBER if self.learning else DIM, font=_f(7, "normal"))


class TextButton(tk.Canvas):
    def __init__(self, parent, text: str, command: Callable[[], None], bg: str = PANEL, pad: int = 14) -> None:
        font = tkfont.Font(family=FONT, size=9, weight="bold")
        super().__init__(parent, width=font.measure(text) + 2 * pad, height=26, bg=bg, highlightthickness=0)
        self.text, self.command, self.down = text, command, False
        self.bind("<ButtonPress-1>", lambda e: self._set(True))
        self.bind("<ButtonRelease-1>", self._release)
        self._draw()

    def _set(self, down: bool) -> None:
        self.down = down
        self._draw()

    def _release(self, e) -> None:
        self._set(False)
        if 0 <= e.x < int(self["width"]) and 0 <= e.y < 26:
            self.command()

    def _draw(self) -> None:
        self.delete("all")
        w = int(self["width"])
        self.create_rectangle(1, 1, w - 2, 24, fill=ACCENT_DK if self.down else SEG_OFF, outline=EDGE)
        self.create_text(w / 2, 13, text=self.text, fill=TEXT, font=_f(9))


class ProgramPanel(tk.Frame):
    """Bank select + preset stepper + Manual for a pedal with presets. Sends the bank CC and a Program Change."""

    def __init__(self, parent, send: Callable[[int, int], None], pedal) -> None:
        super().__init__(parent, bg=PANEL)
        self.send, self.total, self.manual = send, pedal.presets, pedal.manual_preset
        self.banks = (self.total - 1) // 128 + 1
        self.index = self.manual if self.manual is not None else 0   # linear preset number; `manual` doubles as MANUAL
        if self.banks > 1 and pedal.bank_cc is not None:
            bank = Param("bank", "Bank", pedal.bank_cc, Kind.CHOICE, tuple(str(i) for i in range(self.banks)))
            self.bank_sel = Selector(self, bank, lambda p, v: self._bank(v), lambda p: None)
            self.bank_sel.caption = f"CC {pedal.bank_cc}"
            self.bank_sel.pack(side="left", padx=(0, 14))
        else:
            self.bank_sel = None
        tk.Label(self, text="PRESET", bg=PANEL, fg=TEXT, font=_f(8)).pack(side="left", padx=(0, 6))
        TextButton(self, "\u25c0", lambda: self._step(-1), pad=10).pack(side="left")
        self.display = tk.Label(self, width=9, bg="#0b0d12", fg=ACCENT, font=("Menlo", 15, "bold"), relief="flat")
        self.display.pack(side="left", padx=4, ipady=3)
        TextButton(self, "\u25b6", lambda: self._step(+1), pad=10).pack(side="left")
        if self.manual is not None:
            TextButton(self, "MANUAL", lambda: self._go(self.manual)).pack(side="left", padx=(10, 0))
        self.display.bind("<MouseWheel>", lambda e: self._step(1 if e.delta > 0 else -1))
        self._refresh()

    def _step(self, d: int) -> None:
        i = (self.index + d) % self.total
        if i == self.manual:  # unreachable as a preset: that program number means Manual
            i = (i + d) % self.total
        self._go(i)

    def _bank(self, bank: int) -> None:
        self._go(min(bank * 128 + self.index % 128, self.total - 1))

    def _go(self, index: int) -> None:
        self.index = index
        self._refresh()
        self.send(index // 128, index % 128)

    def show(self, bank: int, program: int) -> None:
        """Reflect a program/bank received over MIDI (no send)."""
        self.index = min(bank * 128 + program, self.total - 1)
        self._refresh()

    def _refresh(self) -> None:
        self.display.configure(text="MANUAL" if self.index == self.manual else f"{self.index:03d}")
        if self.bank_sel is not None:
            self.bank_sel.set_value(self.index // 128)
