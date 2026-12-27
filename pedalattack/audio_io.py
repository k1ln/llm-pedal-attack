"""Audio interface access for reamping: play a signal out of one channel, record the pedal's return."""
from __future__ import annotations

import time
from dataclasses import dataclass

import numpy as np

SIMULATED = "(simulated loopback - no hardware)"

try:
    import sounddevice as sd
except (ImportError, OSError):  # PortAudio missing
    sd = None


class Cancelled(Exception):
    """Raised by a backend when the user stopped a recording in progress (the partial take is discarded)."""


@dataclass(frozen=True)
class Device:
    index: int
    name: str
    inputs: int
    outputs: int
    rate: float
    api: str

    @property
    def label(self) -> str:
        return f"{self.name}  [{self.api}]"


def list_devices() -> list[Device]:
    if sd is None:
        return []
    apis = [a["name"] for a in sd.query_hostapis()]
    return [Device(i, d["name"], d["max_input_channels"], d["max_output_channels"],
                   d["default_samplerate"], apis[d["hostapi"]]) for i, d in enumerate(sd.query_devices())]


def refresh_devices() -> list[Device]:
    """Re-scan the audio hardware. PortAudio reads the device list only once at start-up, so an interface that was
    connected or powered on afterwards stays invisible until it is re-initialised (never call during a recording)."""
    if sd is not None:
        try:
            sd._terminate()
            sd._initialize()
        except Exception:  # keep the old list if the re-scan fails
            pass
    return list_devices()


def duplex(devices: list[Device]) -> list[Device]:
    """Devices that can play and record at once: audio interfaces (not the built-in mic or speakers)."""
    return [d for d in devices if d.inputs and d.outputs]


def _channels(value) -> list[int]:
    return [int(value)] if isinstance(value, (int, np.integer)) else [int(v) for v in value]


class SoundDeviceBackend:
    """Full-duplex playback + recording in one PortAudio stream (sample-synchronous)."""

    def playrec(self, signal: np.ndarray, rate: int, in_dev: Device, out_dev: Device,
                in_chs, out_chs, cancel=None) -> tuple[np.ndarray, list[str]]:
        """Play mono `signal` on every 1-based output channel in `out_chs` (e.g. both inputs of a stereo pedal) and
        record the 1-based `in_chs`. Returns (array of shape (samples, len(in_chs)), warnings)."""
        if sd is None:
            raise RuntimeError("sounddevice / PortAudio is not available")
        in_chs, out_chs = _channels(in_chs), _channels(out_chs)
        if not in_chs or not out_chs:
            raise ValueError("select at least one output and one input channel")
        if min(in_chs + out_chs) < 1 or max(out_chs) > out_dev.outputs or max(in_chs) > in_dev.inputs:
            raise ValueError(f"channel out of range (the interface has {in_dev.inputs} inputs / {out_dev.outputs} outputs)")
        signal = np.asarray(signal, dtype=np.float32)
        if signal.ndim == 2:   # one column per output channel (stereo send)
            if signal.shape[1] != len(out_chs):
                raise ValueError("signal has a different number of channels than the selected outputs")
            data = signal
        else:
            data = np.repeat(signal[:, None], len(out_chs), axis=1)
        rec = sd.playrec(data, samplerate=rate, device=(in_dev.index, out_dev.index), input_mapping=in_chs,
                         output_mapping=out_chs, dtype="float32", blocking=False, latency="high")
        stream = sd.get_stream()
        while stream.active:  # poll so a Stop button can interrupt a multi-minute take
            if cancel is not None and cancel.is_set():
                sd.stop()
                raise Cancelled()
            time.sleep(0.05)
        warnings = []
        status = sd.wait()
        if status:
            warnings.append(f"audio stream reported: {status} (dropouts - this capture may be unusable)")
        return np.array(rec, dtype=np.float32), warnings


class SimulatedBackend:
    """Stand-in 'pedal': short delay, soft clipping and a couple of echoes; extra channels get a slightly different
    delay and level, like a stereo reverb. For dry runs and tests."""

    latency = 96

    def __init__(self, wiring: dict[int, tuple[int, ...]] | None = None) -> None:
        """`wiring` maps a 1-based output channel to the 1-based input channels it reaches (cables, loopback).
        None: every requested input hears the signal (what the capture tests assume)."""
        self.wiring = wiring

    def playrec(self, signal, rate, in_dev, out_dev, in_chs, out_chs, cancel=None):
        signal = np.asarray(signal, dtype=np.float64)
        x = np.tanh(1.5 * (signal.mean(axis=1) if signal.ndim == 2 else signal))
        out = []
        rng = np.random.default_rng(1)
        for i, ch in enumerate(_channels(in_chs)):
            if self.wiring is not None and not any(ch in self.wiring.get(o, ()) for o in _channels(out_chs)):
                out.append(1e-5 * rng.standard_normal(len(x)))   # nothing cabled: just a noise floor
                continue
            y = np.zeros_like(x)
            for delay, gain in ((self.latency, 1.0), (self.latency + 2400, 0.4), (self.latency + 5300, 0.25)):
                delay += 37 * i
                if delay < len(x):
                    y[delay:] += gain * (1 - 0.1 * i) * x[: len(x) - delay]
            out.append((0.5 if self.wiring is None else 0.2) * y)  # headroom: no clipping; a wired sim attenuates like a real pedal
        return np.stack(out, axis=1).astype(np.float32), []
