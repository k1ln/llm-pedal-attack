"""Sets the pedal over MIDI, plays the test signal through it and records what comes back.

A session folder holds probe.wav, one <setting>.wav per knob setting (latency removed, same length as the probe)
and session.json with every parameter value used."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from . import probe
from .pedal import Pedal
from .params import Kind


class CaptureError(RuntimeError):
    pass


class PedalLink:
    """Puts the pedal into manual mode and sends every parameter (it cannot be read back)."""

    def __init__(self, pedal: Pedal, midi, channel: int, pace: float = 0.003) -> None:
        self.pedal, self.midi, self.channel, self.pace = pedal, midi, channel - 1, pace

    def apply(self, values: dict[str, int]) -> None:
        if self.pedal.manual_preset is not None:
            if self.pedal.bank_cc is not None:
                self.midi.control_change(self.channel, self.pedal.bank_cc, 0)
            self.midi.program_change(self.channel, self.pedal.manual_preset)
            time.sleep(0.1)
        for p in self.pedal.stateful:
            if p.kind in (Kind.MOMENTARY, Kind.TRIGGER):
                continue
            self.midi.control_change(self.channel, p.cc, p.to_wire(values[p.key]))
            time.sleep(self.pace)


def load_plan(path: str | Path, pedal: Pedal) -> list[tuple[str, dict[str, int], dict[str, int]]]:
    """[(name, all parameter values, the ones this setting changes)]."""
    plan = json.loads(Path(path).read_text())
    if plan["pedal"] != pedal.id:
        raise CaptureError(f"plan is for pedal {plan['pedal']!r}, not {pedal.id!r}")
    out, seen = [], set()
    for s in plan["settings"]:
        name, changes = s["name"], s.get("set", {})
        if not name.replace("_", "").replace("-", "").isalnum() or name in seen or name == "probe":
            raise CaptureError(f"bad or repeated setting name {name!r}")
        seen.add(name)
        values = pedal.defaults()
        for key, v in {**plan.get("base", {}), **changes}.items():
            if key not in pedal.by_key:
                raise CaptureError(f"unknown parameter {key!r} in plan")
            values[key] = pedal.by_key[key].clamp(v)
        out.append((name, {p.key: values[p.key] for p in pedal.stateful}, changes))
    return out


def estimate_latency(sent: np.ndarray, rec: np.ndarray, rate: int, max_seconds: float = 1.0) -> int | None:
    """Round-trip delay in samples via cross-correlation (None if no clear peak)."""
    a, b = np.asarray(sent, dtype=np.float64), np.asarray(rec, dtype=np.float64)
    size = 1 << (len(a) + len(b)).bit_length()
    corr = np.fft.irfft(np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)), size)[: int(max_seconds * rate)]
    if float(np.max(np.abs(corr))) < 1e-6:
        return None
    return int(np.argmax(np.abs(corr)))


def dry_values(pedal: Pedal) -> dict[str, int]:
    """Knob values that let the dry signal through: the profile's `passthrough`, else the effect switched off."""
    if pedal.passthrough:
        return pedal.defaults() | pedal.passthrough
    return pedal.defaults() | ({pedal.effect_on_key: 0} if pedal.effect_on_key else {})


def calibrate(pedal: Pedal, link: PedalLink, audio, in_dev, out_dev, send: list[int], returns: list[int],
              sleep: Callable[[float], None] = time.sleep) -> tuple[int, float]:
    """(round-trip latency in samples, level of the dry signal coming back) with the pedal passing the dry signal."""
    link.apply(dry_values(pedal))
    sleep(1.0)
    rng = np.random.default_rng(7)
    sig = np.concatenate([np.zeros(2400), 0.2 * rng.uniform(-1, 1, 4800), np.zeros(24000)]).astype(np.float32)
    rec, _ = audio.playrec(sig, probe.RATE, in_dev, out_dev, returns, send)
    rec = np.asarray(rec, dtype=np.float64).reshape(len(rec), -1)
    loudest = rec[:, int(np.argmax(np.abs(rec).max(axis=0)))]
    latency = estimate_latency(sig, loudest, probe.RATE)
    if latency is None or np.abs(loudest).max() < 1e-3:
        raise CaptureError("no dry signal came back during the latency check. Test the cables, or give the latency "
                           "by hand if the pedal cannot pass the dry signal.")
    back = loudest[latency + 2400: latency + 7200]
    gain = float(np.sqrt(np.mean(back ** 2) / np.mean(sig[2400: 7200].astype(np.float64) ** 2)))
    return latency, gain if 0.03 < gain < 10 else 1.0


def auto_plan(pedal: Pedal, base: dict[str, int], keys: list[str], steps: int = 3):
    """The base setting first, then every chosen control on its own: `steps` positions of a knob, or every option of a
    switch. Same shape as load_plan's result."""
    values = {p.key: int(base[p.key]) for p in pedal.stateful}
    if pedal.effect_on_key:
        values[pedal.effect_on_key] = 1
    out = [("base", values, {})]
    for key in keys:
        p = pedal.by_key[key]
        if key == pedal.effect_on_key:
            continue
        if p.kind is Kind.KNOB:
            positions = [round(v) for v in np.linspace(0, p.max, max(2, steps))]
            positions = [v for v in positions if abs(v - values[key]) > 6]
        else:
            positions = [v for v in range(p.max + 1) if v != values[key]]
        out += [(f"{key}_{v}", values | {key: v}, {key: v}) for v in positions]
    if len(out) < 2:
        raise CaptureError("choose at least one knob or switch to learn")
    return out


def capture(pedal: Pedal, plan, link: PedalLink, audio, in_dev, out_dev, send: list[int], returns: list[int],
            folder: Path, settle: float = 6.0, latency: int | None = None, log: Callable[[str], None] = print,
            sleep: Callable[[float], None] = time.sleep, stop: threading.Event | None = None) -> Path:
    """Record every setting of the plan. Settings already in the folder are skipped, so a stopped run continues."""
    folder.mkdir(parents=True, exist_ok=True)
    signal, regions = probe.make()
    meta_path = folder / "session.json"
    if meta_path.exists():
        meta = json.loads(meta_path.read_text())
        if meta["pedal"] != pedal.id:
            raise CaptureError(f"{folder} holds recordings of another pedal")
    else:
        sf.write(folder / "probe.wav", signal, probe.RATE, subtype="FLOAT")
        meta = {"pedal": pedal.id, "name": pedal.title, "rate": probe.RATE, "regions": regions,
                "latency_samples": None, "dry_gain": 1.0, "settings": []}
    if latency is not None:
        meta["latency_samples"] = latency
    if meta["latency_samples"] is None:
        meta["latency_samples"], meta["dry_gain"] = calibrate(pedal, link, audio, in_dev, out_dev, send, returns, sleep)
    lag, gain = meta["latency_samples"], meta["dry_gain"]
    log(f"latency {lag} samples ({1000 * lag / probe.RATE:.1f} ms), dry level {20 * np.log10(gain):+.1f} dB")
    done = {s["name"] for s in meta["settings"]}
    padded = np.concatenate([signal, np.zeros(lag + 4800, dtype=np.float32)])
    for i, (name, values, changes) in enumerate(plan, 1):
        if stop is not None and stop.is_set():
            log("recording stopped")
            break
        if name in done:
            log(f"[{i}/{len(plan)}] {name}: already recorded")
            continue
        link.apply(values)
        sleep(settle)
        log(f"[{i}/{len(plan)}] {name}: recording {len(signal) / probe.RATE:.0f} s ...")
        rec, warnings = audio.playrec(padded, probe.RATE, in_dev, out_dev, returns, send, cancel=stop)
        rec = np.asarray(rec, dtype=np.float32).reshape(len(rec), -1)[lag: lag + len(signal)]
        rec = np.pad(rec, ((0, len(signal) - len(rec)), (0, 0)))
        peak = float(np.abs(rec).max())
        lead = rec[: int((probe.LEAD_S - 0.1) * probe.RATE)]
        if peak < 3e-4:
            if not meta["settings"]:
                raise CaptureError(f"{name}: nothing came back. Check cables, power, channel numbers and input gain.")
            warnings.append("silent")
        if peak >= 0.999:
            warnings.append("clipped: lower the interface input gain and record the whole session again")
        if 20 * np.log10(float(np.sqrt(np.mean(lead ** 2))) + 1e-12) > -55:
            warnings.append("not quiet before the signal: a tail from the last setting (raise settle) or a noisy input")
        # stored relative to the dry level, so the finished plugin is as loud as the pedal
        sf.write(folder / f"{name}.wav", rec / gain, probe.RATE, subtype="FLOAT")
        meta["settings"].append({"name": name, "changes": changes, "params": values, "wav": f"{name}.wav",
                                 "peak_dbfs": round(float(20 * np.log10(peak + 1e-12)), 1), "warnings": warnings})
        meta_path.write_text(json.dumps(meta, indent=2))
        log(f"    peak {20 * np.log10(peak + 1e-12):.1f} dBFS" + "".join(f"\n    WARNING: {w}" for w in warnings))
    return folder
