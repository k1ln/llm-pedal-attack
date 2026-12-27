"""Cable test: which interface output reaches which interface input?

Plays a short, quiet 1 kHz tone on one output at a time while recording every input, and measures how much of the
tone arrives where. Run it once with the pedal's cables unplugged (baseline: shows paths that exist without the pedal,
e.g. the interface's internal loopback) and once with them plugged in; the new paths are the pedal.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

from .pedal import Pedal

RATE = 48000
FREQ = 1000.0
PRE, TONE, POST = 0.35, 0.7, 0.3     # seconds: quiet (noise floor), tone, tail
DETECT_DB = 12.0                     # tone must exceed the noise floor at 1 kHz by this much
MIN_DB = -90.0                       # ... and be above this absolute level
STRONG_DB = -3.0                     # gain this high looks like a direct cable / internal loopback, not a pedal
KNOWN_DB = 6.0                       # a path is "already there" if the baseline had it within this many dB
MAX_CHANNELS = 16


def probe_signal(level_db: float = -30.0, rate: int = RATE) -> np.ndarray:
    n_pre, n_tone, n_post = (int(s * rate) for s in (PRE, TONE, POST))
    t = np.arange(n_tone) / rate
    fade = min(int(0.02 * rate), n_tone // 2)
    env = np.ones(n_tone)
    env[:fade] = np.linspace(0, 1, fade)
    env[-fade:] = np.linspace(1, 0, fade)
    tone = 10 ** (level_db / 20) * np.sin(2 * np.pi * FREQ * t) * env
    return np.concatenate([np.zeros(n_pre), tone, np.zeros(n_post)]).astype(np.float32)


def tone_db(x: np.ndarray, rate: int = RATE, freq: float = FREQ) -> float:
    """Amplitude (dBFS) of the `freq` component of x."""
    x = np.asarray(x, dtype=np.float64)
    if len(x) == 0:
        return -200.0
    t = np.arange(len(x)) / rate
    amp = 2 * np.hypot(np.mean(x * np.cos(2 * np.pi * freq * t)), np.mean(x * np.sin(2 * np.pi * freq * t)))
    return float(20 * np.log10(max(amp, 1e-10)))


@dataclass
class Scan:
    n_out: int
    n_in: int
    sent_db: float
    level: list          # [out][in] tone level dBFS
    floor: list          # [out][in] same measurement on the silent part before the tone
    warnings: list

    def detected(self, o: int, i: int) -> bool:
        """0-based indexes."""
        return self.level[o][i] > max(MIN_DB, self.floor[o][i] + DETECT_DB)

    def gain(self, o: int, i: int) -> float:
        return self.level[o][i] - self.sent_db


@dataclass(frozen=True)
class Path:
    out: int          # 1-based interface channels
    inp: int
    gain_db: float    # level in vs level out of the interface
    new: bool         # not already present in the baseline scan
    strong: bool      # nearly unity: looks like a direct cable or loopback rather than a pedal


class Cancelled(Exception):
    pass


def scan(audio, out_dev, in_dev, n_out: int, n_in: int, level_db: float = -30.0, rate: int = RATE,
         cancel=None, progress: Callable[[int, int], None] = lambda done, total: None) -> Scan:
    n_out, n_in = min(n_out, MAX_CHANNELS), min(n_in, MAX_CHANNELS)
    sig = probe_signal(level_db, rate)
    quiet = slice(0, int((PRE - 0.05) * rate))
    tone = slice(int((PRE + 0.25) * rate), int((PRE + TONE) * rate))   # inside the tone for latencies up to 0.25 s
    level, floor, warnings = [], [], []
    for o in range(1, n_out + 1):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        progress(o - 1, n_out)
        rec, warn = audio.playrec(sig, rate, in_dev, out_dev, list(range(1, n_in + 1)), [o], cancel=cancel)
        rec = np.asarray(rec, dtype=np.float64).reshape(len(rec), -1)
        warnings += warn
        level.append([tone_db(rec[tone, i], rate) for i in range(n_in)])
        floor.append([tone_db(rec[quiet, i], rate) for i in range(n_in)])
    progress(n_out, n_out)
    return Scan(n_out, n_in, level_db, level, floor, warnings)


def paths(now: Scan, baseline: Scan | None = None) -> list[Path]:
    out = []
    for o in range(now.n_out):
        for i in range(now.n_in):
            if not now.detected(o, i):
                continue
            known = (baseline is not None and o < baseline.n_out and i < baseline.n_in and baseline.detected(o, i)
                     and now.level[o][i] - baseline.level[o][i] < KNOWN_DB)
            out.append(Path(o + 1, i + 1, round(now.gain(o, i), 1), not known, now.gain(o, i) > STRONG_DB))
    return out


def suggest(pedal: Pedal, found: list[Path]) -> dict | None:
    """Channel numbers for `capture`, from the new paths. The first output feeds the pedal's left input and the
    first input hears its left output; which of two returns is really 'right' is up to the cabling."""
    new = [p for p in found if p.new]
    if not new:
        return None
    outs, ins = sorted({p.out for p in new}), sorted({p.inp for p in new})
    return {"send_l": outs[0], "send_r": outs[1] if pedal.inputs > 1 and len(outs) > 1 else 0,
            "ret_l": ins[0], "ret_r": ins[1] if pedal.outputs > 1 and len(ins) > 1 else 0}


def advice(pedal: Pedal, now: Scan, found: list[Path], have_baseline: bool) -> list[str]:
    new = [p for p in found if p.new]
    lines: list[str] = []
    if not found:
        return ["Nothing was heard on any input. Check, in this order:",
                f"  1. the cable from an interface OUTPUT to the pedal's input, and the cable from the pedal's output to an interface INPUT",
                f"  2. {pedal.name} has power and is switched on" + (" (the test sets it to pass the dry signal; that needs MIDI to be connected, otherwise turn Mix/Dry up by hand)"
                                                                if pedal.passthrough else ""),
                "  3. the interface input is a line input with its gain up (not the mic/instrument input of another channel)",
                "  4. a higher test level (route --level), if the interface's output knob is turned down"]
    if have_baseline and not new:
        lines.append("Only paths that were already there without the pedal cables were found: the pedal is not in the signal path yet.")
    for p in new:
        if p.strong:
            lines.append(f"Output {p.out} \u2192 Input {p.inp} arrives at nearly full level ({p.gain_db:+.1f} dB). A pedal normally changes the "
                         "level; this looks like a cable that bypasses it or the interface's internal loopback. "
                         + ("" if have_baseline else "Run the baseline scan (cables unplugged) to tell."))
    if new and not lines:
        outs, ins = sorted({p.out for p in new}), sorted({p.inp for p in new})
        lines.append(f"Found the pedal: interface output {', '.join(map(str, outs))} \u2192 pedal \u2192 interface input {', '.join(map(str, ins))}. "
                     f"Use: capture --send {outs[0]} --return {','.join(map(str, ins[:2]))}")
    heard_outs = sorted({p.out for p in new})
    if len(heard_outs) > 1 and pedal.inputs > 1:
        lines.append(f"Outputs {heard_outs} all reach the inputs: both of the pedal's inputs are fed (stereo in).")
    if pedal.outputs > 1 and len({p.inp for p in new}) == 1 and new:
        lines.append(f"Only one input hears the pedal. For a stereo recording connect the pedal's second output to another interface input and scan again.")
    if not have_baseline:
        lines.append("Tip: for certainty, also scan once with the pedal's cables unplugged (route --baseline). Paths that exist without the "
                     "pedal (internal loopback) are then ignored.")
    return lines


def wiring_guide(pedal: Pedal) -> list[str]:
    """Static how-to for the dialog, from the pedal profile only."""
    lines = [f"Interface OUTPUT  \u2192  {pedal.name} input" + ("s" if pedal.inputs > 1 else ""),
             f"{pedal.name} output" + ("s" if pedal.outputs > 1 else "") + "  \u2192  interface INPUT" + ("S" if pedal.outputs > 1 else "")]
    if pedal.inputs > 1:
        lines.append("   output 1 \u2192 LEFT IN" + (", output 2 \u2192 RIGHT IN (optional)" if pedal.inputs > 1 else ""))
    if pedal.outputs > 1:
        lines.append("   LEFT OUT \u2192 input 1, RIGHT OUT \u2192 input 2 (use the line inputs, not the mic preamp's instrument jack)")
    lines += [f"   {n}" for n in pedal.audio_notes]
    lines.append("Use unbalanced instrument cables (TS) for the pedal; balanced TRS from the interface's outputs is fine into an unbalanced input.")
    return lines
