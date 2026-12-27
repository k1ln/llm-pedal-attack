"""The attack window: audio interface -> which knobs to learn -> record -> let Claude search -> export the winner."""
from __future__ import annotations

import datetime as dt
import json
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from .. import audio_io, routing
from ..capture import CaptureError, PedalLink, auto_plan, capture, load_plan
from ..cli import PLANS
from ..simulate import LATENCY, SimulatedPedal
from .widgets import ACCENT, BG, DIM, EDGE, PANEL, TEXT, TextButton, _f

ROOT = Path.home() / "Documents" / "Pedal Attack"
MODELS = ("(CLI default)", "fable", "opus", "sonnet", "haiku")


class AttackWindow(tk.Toplevel):
    def __init__(self, app) -> None:
        super().__init__(app)
        self.app, self.pedal = app, app.pedal
        self.title(f"Attack \u00b7 {self.pedal.title}")
        self.configure(bg=BG)
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.inbox: queue.Queue = queue.Queue()
        self.entries: dict[str, dict] = {}
        self.cfg = app.cfg.setdefault("attack", {}).setdefault(self.pedal.id, {})
        self.session: Path | None = Path(self.cfg["session"]) if self.cfg.get("session") else None

        columns = tk.Frame(self, bg=BG)
        columns.pack(fill="both", padx=8, pady=8)
        left, right = tk.Frame(columns, bg=BG), tk.Frame(columns, bg=BG)
        left.pack(side="left", anchor="n")
        right.pack(side="left", anchor="n", padx=(8, 0))
        self._audio(self._box(left, "1  AUDIO INTERFACE"))
        self._learn(self._box(left, "2  WHAT TO LEARN"))
        self._record(self._box(left, "3  RECORD THE PEDAL"))
        self._search(self._box(right, "4  ATTACK"))
        self._winner(self._box(right, "5  WINNER"))
        self.logbox = tk.Text(self, height=9, bg="#0b0d12", fg=DIM, font=("Menlo", 10), relief="flat",
                              highlightthickness=0, wrap="word", state="disabled")
        self.logbox.pack(fill="x", padx=10, pady=(0, 10))
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh_devices()
        self.load_session(self.session)
        self.after(80, self._poll)

    # ---- layout ----------------------------------------------------------------------------
    def _box(self, parent, title: str) -> tk.Frame:
        outer = tk.Frame(parent, bg=PANEL, highlightbackground=EDGE, highlightthickness=1)
        outer.pack(fill="x", pady=(0, 8))
        tk.Label(outer, text=title, bg=PANEL, fg=ACCENT, font=_f(10)).pack(anchor="w", padx=10, pady=(6, 2))
        body = tk.Frame(outer, bg=PANEL)
        body.pack(fill="x", padx=10, pady=(0, 8))
        return body

    def _line(self, parent) -> tk.Frame:
        line = tk.Frame(parent, bg=PANEL)
        line.pack(anchor="w", fill="x", pady=2)
        return line

    def _label(self, parent, text: str, **kw) -> tk.Label:
        label = tk.Label(parent, text=text, bg=PANEL, fg=DIM, font=_f(9, "normal"), justify="left", **kw)
        label.pack(side="left", padx=(0, 4))
        return label

    def _var(self, key: str, default, kind=tk.StringVar):
        return kind(value=self.cfg.get(key, default))

    def _spin(self, parent, label: str, var, lo, hi, width=4) -> None:
        self._label(parent, label)
        ttk.Spinbox(parent, from_=lo, to=hi, textvariable=var, width=width).pack(side="left", padx=(0, 10))

    def _audio(self, box) -> None:
        line = self._line(box)
        self.device = self._var("device", "")
        self.device_box = ttk.Combobox(line, textvariable=self.device, state="readonly", width=34)
        self.device_box.pack(side="left", padx=(0, 6))
        TextButton(line, "REFRESH", self.refresh_devices).pack(side="left")
        line = self._line(box)
        self.send = self._var("send", 1, tk.IntVar)
        self.ret_l, self.ret_r = self._var("ret_l", 1, tk.IntVar), self._var("ret_r", 2 if self.pedal.outputs > 1 else 0, tk.IntVar)
        self._spin(line, "send to output", self.send, 1, 32)
        self._spin(line, "record inputs", self.ret_l, 1, 32)
        self._spin(line, "and (0 = none)", self.ret_r, 0, 32)
        line = self._line(box)
        TextButton(line, "TEST CABLES", self.test_cables).pack(side="left", padx=(0, 10))
        self.simulated = self._var("simulated", False, tk.BooleanVar)
        ttk.Checkbutton(line, text="no hardware: use the simulated pedal", variable=self.simulated).pack(side="left")

    def _learn(self, box) -> None:
        hidden = {k for name in self.pedal.small_sections for row in self.pedal.layout[name] for item in row
                  for k in ([item] if isinstance(item, str) else item)}
        offered = [p for p in self.pedal.stateful
                   if p.key not in hidden and p.key not in self.pedal.performance and p.key != self.pedal.effect_on_key]
        default = ["decay_length", "decay_size", "decay_texture"] if self.pedal.id == "nightsky" else []
        chosen = set(self.cfg.get("learn", default))
        self.learn: dict[str, tk.BooleanVar] = {}
        self._label(self._line(box), "Tick the knobs the plugin should have. All others stay as on the main panel.")
        grid = tk.Frame(box, bg=PANEL)
        grid.pack(anchor="w")
        for i, p in enumerate(offered):
            var = tk.BooleanVar(value=p.key in chosen)
            self.learn[p.key] = var
            ttk.Checkbutton(grid, text=p.label, variable=var, command=self._estimate).grid(row=i // 4, column=i % 4, sticky="w", padx=(0, 10))
        line = self._line(box)
        self.steps, self.settle = self._var("steps", 3, tk.IntVar), self._var("settle", 6.0, tk.DoubleVar)
        self._spin(line, "positions per knob", self.steps, 2, 9)
        self._spin(line, "wait between recordings (s)", self.settle, 0, 60)
        if (PLANS / f"{self.pedal.id}_reverb.json").exists():
            TextButton(line, "PLAIN REVERB PRESET", self.reverb_preset).pack(side="left")
        self.estimate = self._label(self._line(box), "")
        self.steps.trace_add("write", lambda *a: self._estimate())
        self._estimate()

    def _record(self, box) -> None:
        line = self._line(box)
        TextButton(line, "RECORD", self.record).pack(side="left")
        TextButton(line, "STOP", self.stop.set).pack(side="left", padx=6)
        TextButton(line, "OPEN SESSION\u2026", self.open_session).pack(side="left")
        self.session_label = self._label(self._line(box), "no recordings yet")

    def _search(self, box) -> None:
        line = self._line(box)
        self.rounds, self.parallel = self._var("rounds", 5, tk.IntVar), self._var("parallel", 3, tk.IntVar)
        self.budget = self._var("budget", 25, tk.IntVar)
        self._spin(line, "rounds", self.rounds, 0, 200)
        self._spin(line, "candidates per round", self.parallel, 1, 8)
        self._spin(line, "tuning effort", self.budget, 5, 200, 5)
        line = self._line(box)
        self.model = self._var("model", MODELS[0])
        self._label(line, "Claude model")
        ttk.Combobox(line, textvariable=self.model, values=MODELS, width=14).pack(side="left", padx=(0, 12))
        TextButton(line, "START ATTACK", self.attack).pack(side="left")
        TextButton(line, "STOP", self.stop.set).pack(side="left", padx=6)
        self.board = ttk.Treeview(box, columns=("error", "test", "id", "idea"), show="headings", height=11)
        for name, title, width in (("error", "error dB", 66), ("test", "test dB", 62), ("id", "candidate", 86), ("idea", "idea", 390)):
            self.board.heading(name, text=title)
            self.board.column(name, width=width, stretch=name == "idea", anchor="w")
        self.board.pack(fill="x", pady=(6, 0))

    def _winner(self, box) -> None:
        self._label(self._line(box), "Uses the row selected above, else the best one.")
        line = self._line(box)
        self._label(line, "compare at")
        self.setting = tk.StringVar()
        self.setting_box = ttk.Combobox(line, textvariable=self.setting, state="readonly", width=22)
        self.setting_box.pack(side="left", padx=(0, 8))
        TextButton(line, "PLAY PEDAL", lambda: self.play(False)).pack(side="left")
        TextButton(line, "PLAY COPY", lambda: self.play(True)).pack(side="left", padx=6)
        line = self._line(box)
        self._label(line, "plugin name")
        self.plugin_name = self._var("plugin_name", f"{self.pedal.name} attack")
        ttk.Entry(line, textvariable=self.plugin_name, width=26).pack(side="left", padx=(0, 8))
        TextButton(line, "EXPORT .vstai", self.export).pack(side="left")

    # ---- shared ----------------------------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def log(self, text: str) -> None:
        self.logbox.configure(state="normal")
        self.logbox.insert("end", str(text) + "\n")
        self.logbox.see("end")
        self.logbox.configure(state="disabled")

    def post(self, func) -> None:
        self.inbox.put(func)

    def _poll(self) -> None:
        while not self.inbox.empty():
            self.inbox.get()()
        self.after(80, self._poll)

    def _run(self, job, done=lambda: None) -> None:
        if self.busy:
            self.log("another job is still running (STOP ends it)")
            return
        self.stop.clear()

        def work():
            from ..attack.loop import Stopped
            try:
                job()
            except (Stopped, audio_io.Cancelled, routing.Cancelled):
                self.post(lambda: self.log("stopped"))
            except Exception as exc:
                self.post(lambda exc=exc: self.log(f"ERROR: {exc}"))
            finally:
                self.post(done)

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def _remember(self) -> None:
        for key in ("device", "send", "ret_l", "ret_r", "simulated", "steps", "settle", "rounds", "parallel", "budget", "model",
                    "plugin_name"):
            try:
                self.cfg[key] = getattr(self, key).get()
            except tk.TclError:
                pass
        self.cfg["learn"] = [k for k, v in self.learn.items() if v.get()]
        self.cfg["session"] = str(self.session) if self.session else ""
        self.app.save_config()

    def close(self) -> None:
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=5)
        self.app.ctl.locked = False
        self._remember()
        self.app.attack_win = None
        self.destroy()

    # ---- audio and recording ---------------------------------------------------------------
    def refresh_devices(self) -> None:
        self.devices = audio_io.duplex(audio_io.list_devices() if self.busy else audio_io.refresh_devices())
        labels = [d.label for d in self.devices]
        self.device_box["values"] = labels
        if self.device.get() not in labels and labels:
            self.device.set(labels[0])

    def _device(self):
        found = next((d for d in self.devices if d.label == self.device.get()), None)
        if found is None:
            raise CaptureError("choose an audio interface (or tick the simulated pedal)")
        return found

    def _midi_ready(self) -> None:
        if self.app.midi.out is None:
            raise CaptureError("choose the MIDI output to the pedal in the main window (OUT \u2192 PEDAL)")

    def test_cables(self) -> None:
        try:
            device = self._device()
            self._midi_ready()
        except CaptureError as exc:
            self.log(f"ERROR: {exc}")
            return
        link = PedalLink(self.pedal, self.app.midi, self.app.ctl.channel)
        from ..capture import dry_values

        def job():
            link.apply(dry_values(self.pedal))
            scan = routing.scan(audio_io.SoundDeviceBackend(), device, device, device.outputs, device.inputs, cancel=self.stop)
            found = routing.paths(scan)
            lines = [f"  output {p.out} -> input {p.inp}: {p.gain_db:+.1f} dB" for p in found] + routing.advice(self.pedal, scan, found, False)
            suggestion = routing.suggest(self.pedal, found)

            def show():
                for line in lines:
                    self.log(line.replace("Use: capture --send", "Filled in: send").replace("--return", "record"))
                if suggestion:
                    self.send.set(suggestion["send_l"])
                    self.ret_l.set(suggestion["ret_l"])
                    self.ret_r.set(suggestion["ret_r"])
            self.post(show)

        self.log("testing cables: turn monitors and headphones down ...")
        self.app.ctl.locked = True
        self._run(job, self._unlock)

    def _unlock(self) -> None:
        self.app.ctl.locked = False
        if self.app.midi.out is not None:
            self.app.ctl.send_all()       # put the pedal back as the panel shows it

    def _keys(self) -> list[str]:
        return [k for k, v in self.learn.items() if v.get()]

    def _estimate(self) -> None:
        try:
            plan = auto_plan(self.pedal, self.app.state.values, self._keys(), self.steps.get())
        except (CaptureError, tk.TclError):
            self.estimate.configure(text="tick at least one knob")
            return
        seconds = len(plan) * (18 + self.settle.get())
        self.estimate.configure(text=f"{len(plan)} recordings, about {seconds / 60:.0f} min of audio time")

    def reverb_preset(self) -> None:
        """Set the main panel to the built-in plain-reverb base and tick its knobs."""
        plan = load_plan(PLANS / f"{self.pedal.id}_reverb.json", self.pedal)
        for key, value in plan[0][1].items():
            self.app.state.set(key, value, "ui")
        moved = {k for _, _, changes in plan for k in changes}
        for key, var in self.learn.items():
            var.set(key in moved)
        self._estimate()
        self.log("panel set to plain reverb (dry off, no modulation or shimmer); Length, Size and Texture ticked")

    def record(self) -> None:
        simulated = self.simulated.get()
        try:
            plan = auto_plan(self.pedal, self.app.state.values, self._keys(), self.steps.get())
            if not simulated:
                device = self._device()
                self._midi_ready()
        except (CaptureError, tk.TclError) as exc:
            self.log(f"ERROR: {exc}")
            return
        send, returns = [self.send.get()], [c for c in (self.ret_l.get(), self.ret_r.get()) if c]
        folder = ROOT / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{self.pedal.id}{'-simulated' if simulated else ''}"
        if self.session and self.session.exists() and self._unfinished(plan):
            folder = self.session
            self.log("continuing the unfinished session")
        settle = self.settle.get()
        if simulated:
            sim = SimulatedPedal()
            link, audio, device = PedalLink(self.pedal, sim, 1, pace=0), sim, None
        else:
            link, audio = PedalLink(self.pedal, self.app.midi, self.app.ctl.channel), audio_io.SoundDeviceBackend()
        self.session = folder

        def job():
            capture(self.pedal, plan, link, audio, device, device, send, returns, folder, settle=settle, stop=self.stop,
                    latency=LATENCY if simulated else None, log=lambda s: self.post(lambda: self.log(s)),
                    **({"sleep": lambda seconds: None} if simulated else {}))

        def done():
            self._unlock()
            self.load_session(folder)

        self._estimate()
        self.app.ctl.locked = True
        self._run(job, done)

    def _unfinished(self, plan) -> bool:
        try:
            meta = json.loads((self.session / "session.json").read_text())
        except (OSError, ValueError):
            return False
        have = {s["name"]: s["params"] for s in meta["settings"]}
        planned = {name: values for name, values, _ in plan}
        return set(have) < set(planned) and all(planned[n] == v for n, v in have.items())

    def open_session(self) -> None:
        picked = filedialog.askdirectory(parent=self, initialdir=ROOT if ROOT.exists() else Path.home())
        if picked and not self.busy:
            self.load_session(Path(picked))

    def load_session(self, folder: Path | None) -> None:
        self.board.delete(*self.board.get_children())
        self.entries = {}
        try:
            meta = json.loads((folder / "session.json").read_text())
            if meta["pedal"] != self.pedal.id:
                raise ValueError
        except (OSError, ValueError, TypeError, KeyError):
            self.session = None
            self.session_label.configure(text="no recordings yet")
            self.setting_box["values"] = []
            return
        self.session = folder
        names = [s["name"] for s in meta["settings"]]
        self.session_label.configure(text=f"{folder.name}: {len(names)} recordings")
        self.setting_box["values"] = names
        if self.setting.get() not in names and names:
            self.setting.set(names[0])
        for path in sorted((folder / "run" / "candidates").glob("*.json")):
            self.show(json.loads(path.read_text()))

    # ---- attack and winner -------------------------------------------------------------------
    def show(self, entry: dict) -> None:
        self.entries[entry["id"]] = entry
        self.board.delete(*self.board.get_children())
        for e in sorted(self.entries.values(), key=lambda e: (e["score"] is None, e["score"] or 0)):
            values = (f"{e['score']:.3f}" if e["score"] is not None else "rejected",
                      f"{e['mean_test']:.3f}" if e["score"] is not None else "", e["id"], e.get("idea", ""))
            self.board.insert("", "end", iid=e["id"], values=values)

    def attack(self) -> None:
        if not self.session:
            self.log("ERROR: record the pedal first (or open a session)")
            return
        session = self.session
        model = None if self.model.get() == MODELS[0] else self.model.get().strip() or None
        rounds, parallel, budget = self.rounds.get(), self.parallel.get(), self.budget.get()
        self._remember()

        def job():
            from ..attack.loop import Attack
            attack = Attack(session, session / "run", budget=budget, stop=self.stop,
                            log=lambda s: self.post(lambda: self.log(s)),
                            on_result=lambda e: self.post(lambda: self.show(e)))
            best = attack.attack(rounds, parallel, model)
            if best:
                self.post(lambda: self.log(f"best: {best['id']} with {best['score']:.3f} dB"))

        self.log("attack started; each candidate takes a few minutes to tune")
        self._run(job)

    def _chosen(self) -> dict:
        selected = self.board.selection()
        scored = [e for e in self.entries.values() if e["score"] is not None]
        if selected and self.entries[selected[0]]["score"] is not None:
            return self.entries[selected[0]]
        if not scored:
            raise ValueError("no tuned candidate yet: start an attack first")
        return min(scored, key=lambda e: e["score"])

    def play(self, copy: bool) -> None:
        import sounddevice as sd
        import soundfile as sf
        sd.stop()
        try:
            name = self.setting.get()
            meta = json.loads((self.session / "session.json").read_text())
            entry = self._chosen() if copy else None
            setting = next(s for s in meta["settings"] if s["name"] == name)
            if not copy:
                audio, rate = sf.read(self.session / setting["wav"], dtype="float32")
                sd.play(audio.clip(-1, 1), rate)
                return
            from ..dsp import compiler, runtime, source
            code = (self.session / "run" / "candidates" / f"{entry['id']}.ts").read_text()
            params = next(r["params"] for r in entry["results"] if r["setting"] == name)
            x, rate = sf.read(self.session / "probe.wav", dtype="float32")
            module = runtime.Module(compiler.compile_wasm(source.assemble(code)))
            y = module.render(x, rate, [params[t.name] for t in source.tunables(code)])
            sd.play(y.clip(-1, 1).astype("float32"), rate)
        except Exception as exc:
            self.log(f"ERROR: {exc}")

    def export(self) -> None:
        try:
            entry = self._chosen()
        except ValueError as exc:
            self.log(f"ERROR: {exc}")
            return
        session, name = self.session, self.plugin_name.get().strip()

        def job():
            from ..export import export
            target = export(session / "run", name=name, candidate=entry["id"], log=lambda s: self.post(lambda: self.log(s)))
            if sys.platform == "darwin":
                subprocess.run(["open", "-R", str(target)], check=False)

        self._run(job)
