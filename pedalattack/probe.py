"""The test signal played through the pedal, in three parts with different material:

    fit     click, noise burst, sine sweep   - the optimizer tunes parameters on this
    select  plucked notes                    - decides which algorithm wins
    test    chords and drum-like hits        - only reported, never used to choose anything
"""
from __future__ import annotations

import numpy as np

RATE = 48_000
LEAD_S = 0.6     # silence at the start: the noise floor is measured here


def _silence(seconds: float) -> np.ndarray:
    return np.zeros(int(seconds * RATE))


def _pluck(freq: float, seconds: float, rng: np.random.Generator) -> np.ndarray:
    """Karplus-Strong string."""
    n, period = int(seconds * RATE), int(RATE / freq)
    out = np.zeros(n)
    out[:period] = rng.uniform(-1, 1, period)
    for i in range(period + 1, n):
        out[i] = 0.498 * (out[i - period] + out[i - period - 1])
    fade = int(0.01 * RATE)
    out[-fade:] *= np.linspace(1, 0, fade)
    return out


def _burst(seconds: float, rng: np.random.Generator, decay: float = 0.0) -> np.ndarray:
    n = int(seconds * RATE)
    env = np.exp(-np.arange(n) / (decay * RATE)) if decay else np.ones(n)
    fade = int(0.002 * RATE)
    env[:fade] *= np.linspace(0, 1, fade)
    env[-fade:] *= np.linspace(1, 0, fade)
    return rng.uniform(-1, 1, n) * env


def _sweep(seconds: float, f0: float = 60.0, f1: float = 12_000.0) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    k = np.log(f1 / f0) / seconds
    fade = int(0.02 * RATE)
    y = np.sin(2 * np.pi * f0 * (np.exp(k * t) - 1) / k)
    y[:fade] *= np.linspace(0, 1, fade)
    y[-fade:] *= np.linspace(1, 0, fade)
    return y


def make() -> tuple[np.ndarray, dict[str, list[int]]]:
    """(mono float32 signal at RATE, {region: [start sample, end sample]}). Deterministic."""
    rng = np.random.default_rng(1234)
    click = np.array([0.35, 0.7, 0.35])
    parts = {
        "fit": [_silence(LEAD_S), click, _silence(2.5), 0.3 * _burst(0.15, rng), _silence(2.5),
                0.25 * _sweep(2.0), _silence(1.5)],
        "select": [*(0.4 * _pluck(f, 0.5, rng) for f in (110.0, 196.0, 329.6, 523.3)), _silence(2.5)],
        "test": [sum(0.15 * _pluck(f, 0.9, rng) for f in (146.8, 220.0, 293.7, 370.0)), 0.35 * _burst(0.08, rng, 0.02),
                 _silence(0.3), 0.35 * _burst(0.08, rng, 0.02), _silence(2.5)],
    }
    regions, chunks, pos = {}, [], 0
    for name, segs in parts.items():
        chunk = np.concatenate(segs)
        regions[name] = [pos, pos + len(chunk)]
        pos += len(chunk)
        chunks.append(chunk)
    return np.concatenate(chunks).astype(np.float32), regions
