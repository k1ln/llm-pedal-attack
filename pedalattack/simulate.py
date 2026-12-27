"""A made-up stand-in pedal for dry runs without hardware. It is NOT a model of the real NightSky; it only reacts to
Length, Size and Texture so that the whole pipeline (capture, then attack) can be tried end to end."""
from __future__ import annotations

import numpy as np
from scipy.signal import butter, sosfilt

LATENCY = 96


def _recurse(source: np.ndarray, delay: int, gain: float) -> np.ndarray:
    """y[n] = source[n] + gain * y[n - delay], a block of `delay` samples at a time."""
    y = source.copy()
    for start in range(delay, len(y), delay):
        end = min(start + delay, len(y))
        y[start:end] += gain * y[start - delay: end - delay]
    return y


def _delayed(x: np.ndarray, delay: int) -> np.ndarray:
    return np.concatenate([np.zeros(delay), x])[: len(x)]


class SimulatedPedal:
    """Plays the roles of both the MIDI port (receives CCs) and the audio interface (processes the signal)."""

    def __init__(self) -> None:
        self.cc: dict[int, int] = {}

    def control_change(self, channel: int, cc: int, value: int) -> bool:
        self.cc[cc] = value
        return True

    def program_change(self, channel: int, program: int) -> bool:
        return True

    def playrec(self, signal, rate, in_dev, out_dev, in_chs, out_chs, cancel=None):
        x = np.asarray(signal, dtype=np.float64)
        rt60 = 0.4 * 12.0 ** (self.cc.get(18, 64) / 127)        # Length
        size = 0.5 + 1.2 * self.cc.get(20, 64) / 127            # Size/Pitch
        diffusion = (0.3, 0.5, 0.68)[min(self.cc.get(19, 1), 2)]  # Texture
        dry, wet = self.cc.get(12, 100) / 127, self.cc.get(11, 80) / 127
        early = x.copy()
        for delay in (113, 367, 911):
            d = int(delay * size)
            early = _recurse(_delayed(early, d) - diffusion * early, d, diffusion)
        damp = butter(1, 5000, "lowpass", fs=rate, output="sos")
        outs = []
        for combs in ((1453, 1699, 2011, 2333, 2689, 3001), (1499, 1753, 2081, 2399, 2741, 3061)):
            total = np.zeros_like(x)
            for base in combs:
                d = int(base * size)
                total += _recurse(_delayed(early, d), d, 10.0 ** (-3.0 * d / (rt60 * rate)))
            y = dry * x + 0.25 * wet * sosfilt(damp, total)
            outs.append(np.concatenate([np.zeros(LATENCY), y])[: len(x)])
        rec = np.stack([outs[i % 2] for i in range(len(in_chs))], axis=1)
        noise = 1e-5 * np.random.default_rng(len(x)).standard_normal(rec.shape)
        return (rec + noise).astype(np.float32), []
