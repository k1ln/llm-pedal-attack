"""Main window: a panel laid out like the pedal, with live knob state, and the doors to attack and add pedals."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk

from .. import pedals
from ..midi_io import NONE, MidiIO
from ..params import Kind
from . import config
from .controller import Controller
from .state import State
from .widgets import ACCENT, AMBER, BG, DIM, EDGE, PANEL, TEXT, Knob, ProgramPanel, Selector, TextButton, Toggle, _f


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.configure(bg=BG)
        self.resizable(False, False)
        self.cfg = config.load()
        self.midi = MidiIO()
        self.widgets: dict[str, tk.Canvas] = {}
        self.program: ProgramPanel | None = None
        self.attack_win = None
        self.editor_win = None
        self.pedal = pedals.get(self.cfg.get("pedal"))
        self.state = State(self.pedal)
        self.ctl = Controller(self.state, self.midi, self.log)

        self._style()
        self._build_log()  # first: opening ports in the header logs to it
        self._build_header(self.cfg.get("out", NONE), self.cfg.get("in", NONE))
        self.panel = tk.Frame(self, bg=BG)
        self.panel.pack(anchor="w")
        self._load_pedal(self.pedal)
        for err in pedals.LOAD_ERRORS:
            self.log(f"PEDAL  could not load {err}")
        self.protocol("WM_DELETE_WINDOW", self._quit)
        self.after(10, self._poll)

    # ---- pedals ---------------------------------------------------------------------------
    def pedal_cfg(self, pedal=None) -> dict:
        return self.cfg.setdefault("pedals", {}).setdefault((pedal or self.pedal).id, {})

    def _save_pedal(self) -> None:
        self.pedal_cfg().update(
            values=self.state.values, channel=self.ctl.channel, forward=self.ctl.forward,
            learned={str(cc): k for cc, k in self.ctl.learned.items()}, bank=self.ctl.bank, program=self.ctl.program)

    def _load_pedal(self, pedal) -> None:
        """(Re)build state, controller and panel for `pedal`."""
        if self.attack_win is not None and self.attack_win.winfo_exists():
            self.attack_win.close()
        self.attack_win = None
        for child in self.panel.winfo_children():
            child.destroy()
        self.widgets.clear()
        self.program = None
        self.pedal = pedal
        self.state = State(pedal)
        self.ctl = Controller(self.state, self.midi, self.log)
        saved = self.pedal_cfg(pedal)
        self.state.load(saved.get("values", {}))
        self.ctl.channel = saved.get("channel", pedal.midi_channel)
        self.ctl.forward = saved.get("forward", False)
        self.ctl.learned = {int(cc): k for cc, k in saved.get("learned", {}).items() if k in pedal.by_key}
        if pedal.manual_preset is not None:
            self.ctl.bank, self.ctl.program = saved.get("bank", 0), saved.get("program", pedal.manual_preset)
        self.ch_var.set(self.ctl.channel)
        self.fwd_var.set(self.ctl.forward)
        self.pedal_var.set(pedal.title)
        self.title(f"llm-pedal-attack \u00b7 {pedal.title}")

        self._build_panels()
        self.state.subscribe(self._on_state)
        self.ctl.on_learn_change = self._on_learn
        self.ctl.on_mapping_change = self._refresh_captions
        self.ctl.on_program = lambda bank, prog, src: src == "midi" and self.program and self.program.show(bank, prog)
        if self.program:
            self.program.show(self.ctl.bank, self.ctl.program)
        self._refresh_captions()

    def _switch_pedal(self, title: str) -> None:
        new = next((p for p in pedals.available() if p.title == title), None)
        if new is None or new is self.pedal:
            return
        if self.attack_win is not None and self.attack_win.winfo_exists() and self.attack_win.busy:
            self.pedal_var.set(self.pedal.title)
            self.log("PEDAL  stop the running job in the attack window first")
            return
        self._save_pedal()
        self._load_pedal(new)
        self.log(f"PEDAL  {new.title}")

    def use_pedal(self, pedal) -> None:
        """Called by the editor after saving a new or changed profile."""
        self.pedal_box["values"] = [p.title for p in pedals.available()]
        self._save_pedal()
        self._load_pedal(pedal)
        self.log(f"PEDAL  {pedal.title}")

    # ---- construction ---------------------------------------------------------------------
    def _style(self) -> None:
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure("TCombobox", fieldbackground="#10131a", background=PANEL, foreground=TEXT,
                    arrowcolor=TEXT, bordercolor=EDGE, selectbackground="#10131a", selectforeground=TEXT)
        s.map("TCombobox", fieldbackground=[("readonly", "#10131a")], foreground=[("readonly", TEXT)])
        s.configure("TSpinbox", fieldbackground="#10131a", foreground=TEXT, arrowcolor=TEXT, bordercolor=EDGE)
        s.configure("TEntry", fieldbackground="#10131a", foreground=TEXT, insertcolor=TEXT, bordercolor=EDGE)
        s.configure("TCheckbutton", background=PANEL, foreground=TEXT)
        s.map("TCheckbutton", background=[("active", PANEL)])
        s.configure("Treeview", background="#10131a", fieldbackground="#10131a", foreground=TEXT, bordercolor=EDGE)
        s.configure("Treeview.Heading", background=PANEL, foreground=DIM)
        s.map("Treeview", background=[("selected", "#2b3270")])
        self.option_add("*TCombobox*Listbox.background", "#10131a")
        self.option_add("*TCombobox*Listbox.foreground", TEXT)

    def _build_header(self, out_port: str, in_port: str) -> None:
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=14, pady=(12, 6))
        tk.Label(bar, text="PEDAL ATTACK", bg=BG, fg=ACCENT, font=_f(15)).pack(side="left", padx=(0, 16))

        self.out_var, self.in_var = tk.StringVar(), tk.StringVar()
        self.ch_var = tk.IntVar(value=1)
        self.fwd_var = tk.BooleanVar(value=False)
        self.pedal_var = tk.StringVar()

        def labelled(text: str) -> None:
            tk.Label(bar, text=text, bg=BG, fg=DIM, font=_f(8)).pack(side="left", padx=(10, 4))

        labelled("PEDAL")
        self.pedal_box = ttk.Combobox(bar, textvariable=self.pedal_var, state="readonly", width=20,
                                      values=[p.title for p in pedals.available()])
        self.pedal_box.pack(side="left")
        self.pedal_box.bind("<<ComboboxSelected>>", lambda e: self._switch_pedal(self.pedal_var.get()))
        labelled("OUT \u2192 PEDAL")
        self.out_box = ttk.Combobox(bar, textvariable=self.out_var, state="readonly", width=22)
        self.out_box.pack(side="left")
        labelled("IN \u2190 CONTROLLER")
        self.in_box = ttk.Combobox(bar, textvariable=self.in_var, state="readonly", width=18)
        self.in_box.pack(side="left")
        labelled("CH")
        ttk.Spinbox(bar, from_=1, to=16, width=3, textvariable=self.ch_var, command=self._channel).pack(side="left")
        self.status = tk.Label(bar, text="\u25cf", bg=BG, fg=DIM, font=("Helvetica", 14))
        self.status.pack(side="right")

        bar2 = tk.Frame(self, bg=BG)
        bar2.pack(fill="x", padx=14, pady=(0, 6))
        TextButton(bar2, "ATTACK\u2026", self.open_attack, bg=BG).pack(side="left")
        TextButton(bar2, "ADD PEDAL\u2026", lambda: self.open_editor(None), bg=BG).pack(side="left", padx=6)
        TextButton(bar2, "EDIT PEDAL\u2026", lambda: self.open_editor(self.pedal), bg=BG).pack(side="left")
        TextButton(bar2, "SEND ALL TO PEDAL", lambda: self.ctl.send_all(), bg=BG).pack(side="left", padx=6)
        TextButton(bar2, "REFRESH PORTS", self._refresh_ports, bg=BG).pack(side="left")
        TextButton(bar2, "TEST MIDI", self._test_midi, bg=BG).pack(side="left", padx=6)

        self.out_box.bind("<<ComboboxSelected>>", lambda e: self._open_out(self.out_var.get()))
        self.in_box.bind("<<ComboboxSelected>>", lambda e: self._open_in(self.in_var.get()))
        self._refresh_ports()
        self._open_out(out_port)
        self._open_in(in_port)

    def _test_midi(self) -> None:
        """Blink the pedal's on/off switch so you can see whether MIDI arrives."""
        msgs = self.ctl.midi_test_messages()
        if not msgs or self.ctl.locked or self.midi.out is None:
            self.log("TEST MIDI  needs a MIDI output and a pedal profile with an on/off switch")
            return
        self.log(f"TEST MIDI  the {self.pedal.name} should switch off and on twice (channel {self.ctl.channel})")
        for i, (cc, wire) in enumerate(msgs):
            self.after(600 * i, lambda cc=cc, wire=wire: self.ctl._send_cc(cc, wire, "MIDI test"))

    def _section(self, parent, title: str) -> tk.Frame:
        outer = tk.Frame(parent, bg=PANEL, highlightbackground=EDGE, highlightthickness=1)
        tk.Label(outer, text=title, bg=PANEL, fg=ACCENT, font=_f(9)).pack(anchor="w", padx=10, pady=(6, 0))
        body = tk.Frame(outer, bg=PANEL)
        body.pack(padx=8, pady=(2, 8), anchor="w")
        outer.body = body  # type: ignore[attr-defined]
        return outer

    def _make(self, parent, key: str, small: bool = False) -> tk.Canvas:
        p = self.pedal.by_key[key]
        args = (parent, p, lambda param, v: self.ctl.user_set(param.key, v), lambda param: self.ctl.toggle_learn(param.key))
        if p.kind in (Kind.KNOB, Kind.STEPPED):
            w = Knob(*args, small=small)
        elif p.kind is Kind.CHOICE:
            w = Selector(*args)
        else:
            w = Toggle(*args)
        w.set_value(self.state.values[key])
        self.widgets[key] = w
        return w

    def _fill(self, section: tk.Frame, rows: list[list], small: bool = False) -> None:
        for row in rows:
            line = tk.Frame(section.body, bg=PANEL)
            line.pack(anchor="w")
            for item in row:
                if isinstance(item, str):
                    self._make(line, item, small).pack(side="left", padx=2, anchor="n")
                else:
                    col = tk.Frame(line, bg=PANEL)
                    col.pack(side="left", padx=(5, 1), anchor="n")
                    for key in item:
                        self._make(col, key, small).pack(anchor="w", pady=1 if small else 2)

    def _build_panels(self) -> None:
        pedal = self.pedal
        for names in pedal.panel:
            line = tk.Frame(self.panel, bg=BG)
            line.pack(padx=10, pady=2, anchor="w")
            for name in names:
                sec = self._section(line, name)
                self._fill(sec, pedal.layout[name], small=name in pedal.small_sections)
                if name == pedal.program_section and pedal.presets:
                    self.program = ProgramPanel(sec.body, lambda b, p: self.ctl.send_program(b, p), pedal)
                    self.program.pack(anchor="w", pady=(6, 0))
                sec.pack(side="left", padx=4, anchor="n", fill="y")

    def _build_log(self) -> None:
        self.logbox = tk.Text(self, height=3, bg="#0b0d12", fg=DIM, font=("Menlo", 10), relief="flat",
                              highlightthickness=0, state="disabled", wrap="none")
        self.logbox.pack(side="bottom", fill="x", padx=18, pady=(4, 12))
        self.logbox.tag_configure("in", foreground=AMBER)
        self.logbox.tag_configure("out", foreground=ACCENT)

    # ---- events ----------------------------------------------------------------------------
    def _on_state(self, key: str, value: int, source: str) -> None:
        w = self.widgets.get(key)
        if w is None:
            return
        w.set_value(value)
        if source == "midi":
            w.flash()

    def _on_learn(self, active: str | None) -> None:
        for key, w in self.widgets.items():
            w.set_learning(key == active)

    def _refresh_captions(self) -> None:
        for key, w in self.widgets.items():
            w.set_caption(self.ctl.incoming_for(key))

    def log(self, text: str) -> None:
        tag = "in" if text.startswith(("IN", "LEARN")) else "out"
        self.logbox.configure(state="normal")
        self.logbox.insert("end", f"{time.strftime('%H:%M:%S')}  {text}\n", tag)
        if int(self.logbox.index("end-1c").split(".")[0]) > 300:
            self.logbox.delete("1.0", "50.0")
        self.logbox.see("end")
        self.logbox.configure(state="disabled")

    def _poll(self) -> None:
        for msg in self.midi.poll():
            self.ctl.handle_midi(msg)
        self.after(10, self._poll)

    def _channel(self) -> None:
        try:
            self.ctl.channel = max(1, min(16, int(self.ch_var.get())))
        except (tk.TclError, ValueError):
            pass

    # ---- ports and windows -------------------------------------------------------------------
    def _refresh_ports(self) -> None:
        self.out_box["values"] = MidiIO.output_names()
        self.in_box["values"] = MidiIO.input_names()

    def _open(self, name: str, var: tk.StringVar, opener, what: str) -> None:
        try:
            opener(name)
            var.set(name)
            self.log(f"PORT  {what}: {name}")
        except Exception as exc:  # port vanished, busy, backend missing ...
            var.set(NONE)
            self.log(f"PORT  could not open {what} '{name}': {exc}")
        self.status.configure(fg="#43f59a" if self.midi.out else DIM)

    def _open_out(self, name: str) -> None:
        self._open(name, self.out_var, self.midi.open_output, "output")

    def _open_in(self, name: str) -> None:
        self._open(name, self.in_var, self.midi.open_input, "input")

    def open_attack(self) -> None:
        from .attack_window import AttackWindow  # late: pulls in the audio stack and the optimizer
        if self.attack_win is not None and self.attack_win.winfo_exists():
            self.attack_win.lift()
        else:
            self.attack_win = AttackWindow(self)

    def open_editor(self, pedal) -> None:
        from .pedal_editor import PedalEditor
        if self.editor_win is not None and self.editor_win.winfo_exists():
            self.editor_win.destroy()
        self.editor_win = PedalEditor(self, pedal)

    def save_config(self) -> None:
        self._save_pedal()
        self.cfg.update(out=self.out_var.get(), pedal=self.pedal.id, **{"in": self.in_var.get()})
        config.save(self.cfg)

    def _quit(self) -> None:
        if self.attack_win is not None and self.attack_win.winfo_exists():
            self.attack_win.close()
        self.save_config()
        self.midi.close()
        self.destroy()
