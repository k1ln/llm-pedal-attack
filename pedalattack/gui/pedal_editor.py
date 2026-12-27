"""Form for a new pedal (or changing one): its MIDI controls become a panel in the main window."""
from __future__ import annotations

import json
import re
import tkinter as tk
from tkinter import messagebox, ttk

from .. import pedals
from ..pedal import Pedal, PedalError
from .widgets import ACCENT, BG, DIM, PANEL, TEXT, TextButton, _f

KINDS = ("knob", "toggle", "choice", "stepped", "momentary", "trigger")


def profile(info: dict, rows: list[dict]) -> dict:
    """Form contents -> pedal JSON with an automatic panel layout."""
    params, keys = [], set()
    for row in rows:
        label = row["label"].strip()
        if not label:
            continue
        key = row.get("key") or re.sub(r"\W+", "_", label.lower()).strip("_") or "control"     # a known control keeps its key
        while key in keys:
            key += "_"
        keys.add(key)
        options = [o.strip() for o in row["options"].split(",") if o.strip()]
        if row["kind"] in ("choice", "stepped") and len(options) < 2:
            raise PedalError(f"{label}: a {row['kind']} control needs at least two options, separated by commas")
        cc = int(row["cc"])
        if not 0 <= cc <= 127:
            raise PedalError(f"{label}: CC must be 0-127")
        params.append({"key": key, "label": label, "cc": cc, "kind": row["kind"],
                       "options": options if row["kind"] in ("choice", "stepped") else [],
                       "default": int(row["default"] or 0)})
    if not params:
        raise PedalError("add at least one control")
    name = info["name"].strip()
    if not name:
        raise PedalError("the pedal needs a name")
    layout = {}
    for title, kinds, per_row in (("KNOBS", ("knob", "stepped"), 6), ("SWITCHES", ("choice", "toggle", "momentary", "trigger"), 6)):
        items = [p["key"] for p in params if p["kind"] in kinds]
        if items:
            layout[title] = [items[i: i + per_row] for i in range(0, len(items), per_row)]
    switch = next((p["key"] for p in params if p["label"].strip() == info.get("on_switch", "") and p["kind"] == "toggle"), None)
    preset = info.get("manual_preset", "").strip()
    return {"id": re.sub(r"\W+", "_", name.lower()).strip("_") or "pedal", "name": name, "maker": info["maker"].strip(),
            "midi_channel": int(info["midi_channel"]), "inputs": int(info["inputs"]), "outputs": int(info["outputs"]),
            "manual_preset": int(preset) if preset else None, "effect_on_key": switch, "about": info.get("about", "").strip(),
            "params": params, "layout": layout, "panel": [[title] for title in layout]}


class PedalEditor(tk.Toplevel):
    def __init__(self, app, pedal: Pedal | None) -> None:
        super().__init__(app)
        self.app, self.pedal = app, pedal
        self.title("Edit pedal" if pedal else "Add pedal")
        self.configure(bg=BG)
        self.rows: list[dict[str, tk.Variable]] = []

        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=14, pady=10)
        self.info = {k: tk.StringVar(value=str(v)) for k, v in {
            "name": pedal.name if pedal else "", "maker": pedal.maker if pedal else "",
            "midi_channel": pedal.midi_channel if pedal else 1, "inputs": pedal.inputs if pedal else 1,
            "outputs": pedal.outputs if pedal else 1,
            "manual_preset": "" if not pedal or pedal.manual_preset is None else pedal.manual_preset,
            "on_switch": pedal.by_key[pedal.effect_on_key].label if pedal and pedal.effect_on_key else ""}.items()}
        fields = (("Name", "name", 24), ("Maker", "maker", 18), ("MIDI channel", "midi_channel", 4),
                  ("Audio inputs (1/2)", "inputs", 4), ("Audio outputs (1/2)", "outputs", 4),
                  ("Program no. for manual mode (optional)", "manual_preset", 5),
                  ("Label of the on/off switch (optional)", "on_switch", 14))
        for i, (label, key, width) in enumerate(fields):
            tk.Label(top, text=label, bg=BG, fg=DIM, font=_f(9)).grid(row=i, column=0, sticky="w", pady=1)
            ttk.Entry(top, textvariable=self.info[key], width=width).grid(row=i, column=1, sticky="w", padx=8, pady=1)
        tk.Label(top, text="What is it and what do the knobs do?\n(told to Claude)", bg=BG, fg=DIM, font=_f(9),
                 justify="left").grid(row=len(fields), column=0, sticky="nw", pady=4)
        self.about = tk.Text(top, width=52, height=4, bg="#10131a", fg=TEXT, insertbackground=TEXT, wrap="word",
                             relief="flat", font=("Helvetica", 11))
        self.about.grid(row=len(fields), column=1, sticky="w", padx=8, pady=4)
        self.about.insert("1.0", pedal.about if pedal else "")

        tk.Label(self, text="CONTROLS (CC numbers are in the pedal's manual)", bg=BG, fg=ACCENT, font=_f(9)).pack(anchor="w", padx=14)
        holder = tk.Frame(self, bg=PANEL)
        holder.pack(fill="both", expand=True, padx=14)
        canvas = tk.Canvas(holder, bg=PANEL, width=600, height=240, highlightthickness=0)
        bar = ttk.Scrollbar(holder, orient="vertical", command=canvas.yview)
        self.table = tk.Frame(canvas, bg=PANEL)
        self.table.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.table, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>", lambda e: canvas.winfo_exists() and canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        for c, title in enumerate(("Label", "CC", "Type", "Options (comma separated)", "Default")):
            tk.Label(self.table, text=title, bg=PANEL, fg=DIM, font=_f(8)).grid(row=0, column=c, sticky="w", padx=4)
        for p in (pedal.params if pedal else ()):
            self.add_row(p.label, p.cc, p.kind.value, ", ".join(p.options), p.default, p.key)
        if not pedal:
            for _ in range(4):
                self.add_row()

        buttons = tk.Frame(self, bg=BG)
        buttons.pack(fill="x", padx=14, pady=10)
        TextButton(buttons, "+ ADD CONTROL", self.add_row, bg=BG).pack(side="left")
        TextButton(buttons, "SAVE PEDAL", self.save, bg=BG).pack(side="right")

    def add_row(self, label: str = "", cc: int | str = "", kind: str = "knob", options: str = "", default: int = 0,
                key: str = "") -> None:
        row = {"label": tk.StringVar(value=label), "cc": tk.StringVar(value=str(cc)), "kind": tk.StringVar(value=kind),
               "options": tk.StringVar(value=options), "default": tk.StringVar(value=str(default)),
               "key": tk.StringVar(value=key)}
        r = len(self.rows) + 1
        ttk.Entry(self.table, textvariable=row["label"], width=18).grid(row=r, column=0, padx=4, pady=1)
        ttk.Entry(self.table, textvariable=row["cc"], width=5).grid(row=r, column=1, padx=4)
        ttk.Combobox(self.table, textvariable=row["kind"], values=KINDS, state="readonly", width=10).grid(row=r, column=2, padx=4)
        ttk.Entry(self.table, textvariable=row["options"], width=26).grid(row=r, column=3, padx=4)
        ttk.Entry(self.table, textvariable=row["default"], width=6).grid(row=r, column=4, padx=4)
        self.rows.append(row)

    def save(self) -> None:
        info = {k: v.get() for k, v in self.info.items()} | {"about": self.about.get("1.0", "end")}
        try:
            data = profile(info, [{k: v.get() for k, v in row.items()} for row in self.rows])
            if self.pedal:      # keep what the form does not show (presets, LFO, wiring hints) and the hand-made layout
                old = self.pedal.to_dict()
                same = [p["key"] for p in data["params"]] == [p["key"] for p in old["params"]] \
                    and [p["kind"] for p in data["params"]] == [p["kind"] for p in old["params"]]
                data = old | data | ({"layout": old["layout"], "panel": old["panel"]} if same else {})
                if not same:
                    data |= {"lfo": None, "small_sections": [], "program_section": None, "presets": 0}
                    data["passthrough"] = {k: v for k, v in old["passthrough"].items() if any(p["key"] == k for p in data["params"])}
                    data["performance"] = [k for k in old["performance"] if any(p["key"] == k for p in data["params"])]
            new = Pedal.from_dict(data)
            pedals.USER_DIR.mkdir(parents=True, exist_ok=True)
            (pedals.USER_DIR / f"{new.id}.json").write_text(json.dumps(new.to_dict(), indent=2))
        except (PedalError, ValueError, OSError) as exc:
            messagebox.showerror("Could not save", str(exc), parent=self)
            return
        pedals.register(new)
        self.app.use_pedal(new)
        self.destroy()
