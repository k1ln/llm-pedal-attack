"""A pedal profile: everything that differs between pedals (parameters + CCs, panel layout, MIDI conventions,
audio I/O, optional LFO description). The rest of the app is pedal-agnostic and takes a `Pedal`.

Add a pedal either in Python (see pedals/nightsky.py) or without code as a JSON file in
~/.config/llm-pedal-attack/pedals/ (same fields as `Pedal.to_dict()`).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .params import Kind, Param


class PedalError(ValueError):
    pass


@dataclass(frozen=True)
class LfoSpec:
    """Describes a measurable modulation section (see lfo.py)."""
    target: str                      # key of the 'what is modulated' control
    shape: str
    speed: str
    depth: str
    targets: tuple[str, ...]         # target names, index = parameter value
    shapes: tuple[str, ...]          # LFO shape names, index = parameter value (non-LFO shapes such as 'env' left out)
    target_probe: tuple[str, ...]    # per target: "tone" (pitch/level wobble) or "noise" (brightness wobble)
    baseline: dict                   # everything pinned during LFO probes (wet only, no other time-varying effects)
    speed_hz: tuple[float, float]    # documented rate range at Speed = min .. max, used to size recordings


@dataclass(frozen=True)
class Pedal:
    id: str
    name: str
    maker: str
    params: tuple[Param, ...]
    layout: dict                     # section -> rows; row = list of items; item = key or list of keys stacked vertically
    panel: tuple                     # arrangement: tuple of rows of section names
    midi_channel: int = 1            # factory default channel
    inputs: int = 1                  # audio inputs on the pedal (2 = stereo in)
    outputs: int = 1                 # audio outputs (2 = stereo out)
    bank_cc: int | None = None       # CC that selects a program bank (None: no banks)
    presets: int = 0                 # number of presets (0: no preset stepper)
    manual_preset: int | None = None # program number that puts the pedal in "manual" (knob/CC) mode
    program_section: str | None = None   # panel section that gets the preset stepper
    small_sections: tuple = ()       # sections drawn with compact knobs
    performance: tuple = ()          # keys NOT varied by default in random captures (footswitch-like switches)
    effect_on_key: str | None = None  # key forced on during captures (the effect/bypass switch)
    lfo: LfoSpec | None = None
    passthrough: dict = field(default_factory=dict)   # values that let the (dry) signal through; used by the cable test
    audio_notes: tuple = ()          # wiring / level hints shown in the cable test
    about: str = ""                  # what the pedal is and does, told to Claude
    by_key: dict = field(init=False, repr=False, compare=False)
    by_cc: dict = field(init=False, repr=False, compare=False)
    stateful: tuple = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        by_key = {p.key: p for p in self.params}
        by_cc = {p.cc: p for p in self.params}
        if len(by_key) != len(self.params) or len(by_cc) != len(self.params):
            raise PedalError(f"{self.id}: duplicate parameter key or CC")
        for section, rows in self.layout.items():
            for row in rows:
                for item in row:
                    for key in ([item] if isinstance(item, str) else item):
                        if key not in by_key:
                            raise PedalError(f"{self.id}: layout section {section!r} uses unknown parameter {key!r}")
        for row in self.panel:
            for section in row:
                if section not in self.layout:
                    raise PedalError(f"{self.id}: panel uses unknown section {section!r}")
        if self.effect_on_key and self.effect_on_key not in by_key:
            raise PedalError(f"{self.id}: unknown effect_on_key {self.effect_on_key!r}")
        for key in self.passthrough:
            if key not in by_key:
                raise PedalError(f"{self.id}: passthrough uses unknown parameter {key!r}")
        if self.lfo:
            for key in (self.lfo.target, self.lfo.shape, self.lfo.speed, self.lfo.depth, *self.lfo.baseline):
                if key not in by_key:
                    raise PedalError(f"{self.id}: LFO spec uses unknown parameter {key!r}")
            if len(self.lfo.target_probe) != len(self.lfo.targets):
                raise PedalError(f"{self.id}: LFO target_probe needs one entry per target")
        object.__setattr__(self, "by_key", by_key)
        object.__setattr__(self, "by_cc", by_cc)
        object.__setattr__(self, "stateful", tuple(p for p in self.params
                                                   if p.kind in (Kind.KNOB, Kind.STEPPED, Kind.CHOICE, Kind.TOGGLE)))

    # ---- helpers ------------------------------------------------------------------------------
    @property
    def model_prefix(self) -> str:
        """File-name-safe form of the pedal's name."""
        return "".join(ch for ch in self.name if ch.isalnum() or ch in "-_") or self.id

    @property
    def title(self) -> str:
        return f"{self.maker} {self.name}".strip()

    def defaults(self) -> dict[str, int]:
        return {p.key: p.default for p in self.params}

    def schema(self) -> list[dict]:
        """Machine-readable description of every stateful parameter, stored with each capture set."""
        return [{"key": p.key, "label": p.label, "cc": p.cc, "kind": p.kind.value, "max": p.max,
                 "options": list(p.options), "default": p.default} for p in self.stateful]

    def normalize(self, values: dict[str, int]) -> list[float]:
        """Parameter vector in `stateful` order, each scaled to 0..1 (handy as model conditioning input)."""
        return [round(values[p.key] / p.max, 6) for p in self.stateful]

    def info(self) -> dict:
        return {"id": self.id, "name": self.name, "maker": self.maker, "model_prefix": self.model_prefix,
                "inputs": self.inputs, "outputs": self.outputs}

    # ---- JSON ---------------------------------------------------------------------------------
    def to_dict(self) -> dict:
        d = {"id": self.id, "name": self.name, "maker": self.maker, "midi_channel": self.midi_channel,
             "inputs": self.inputs, "outputs": self.outputs, "bank_cc": self.bank_cc, "presets": self.presets,
             "manual_preset": self.manual_preset, "program_section": self.program_section,
             "small_sections": list(self.small_sections), "performance": list(self.performance),
             "effect_on_key": self.effect_on_key, "passthrough": dict(self.passthrough),
             "audio_notes": list(self.audio_notes), "about": self.about,
             "params": [{"key": p.key, "label": p.label, "cc": p.cc, "kind": p.kind.value, "options": list(p.options),
                         "default": p.default} for p in self.params],
             "layout": self.layout, "panel": [list(r) for r in self.panel], "lfo": None}
        if self.lfo:
            d["lfo"] = {"target": self.lfo.target, "shape": self.lfo.shape, "speed": self.lfo.speed, "depth": self.lfo.depth,
                        "targets": list(self.lfo.targets), "shapes": list(self.lfo.shapes),
                        "target_probe": list(self.lfo.target_probe), "baseline": self.lfo.baseline,
                        "speed_hz": list(self.lfo.speed_hz)}
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Pedal":
        try:
            params = tuple(Param(p["key"], p["label"], int(p["cc"]), Kind(p["kind"]), tuple(p.get("options", ())),
                                 int(p.get("default", 0))) for p in d["params"])
            lfo = None
            if d.get("lfo"):
                m = d["lfo"]
                lfo = LfoSpec(m["target"], m["shape"], m["speed"], m["depth"], tuple(m["targets"]), tuple(m["shapes"]),
                              tuple(m["target_probe"]), dict(m["baseline"]), tuple(m["speed_hz"]))
            return cls(id=d["id"], name=d["name"], maker=d.get("maker", ""), params=params, layout=d["layout"],
                       panel=tuple(tuple(r) for r in d["panel"]), midi_channel=int(d.get("midi_channel", 1)),
                       inputs=int(d.get("inputs", 1)), outputs=int(d.get("outputs", 1)), bank_cc=d.get("bank_cc"),
                       presets=int(d.get("presets", 0)), manual_preset=d.get("manual_preset"),
                       program_section=d.get("program_section"), small_sections=tuple(d.get("small_sections", ())),
                       performance=tuple(d.get("performance", ())), effect_on_key=d.get("effect_on_key"), lfo=lfo,
                       passthrough={str(k): int(v) for k, v in d.get("passthrough", {}).items()},
                       audio_notes=tuple(d.get("audio_notes", ())), about=str(d.get("about", "")))
        except (KeyError, TypeError, ValueError) as exc:
            raise PedalError(f"invalid pedal definition: {exc!r}") from exc
