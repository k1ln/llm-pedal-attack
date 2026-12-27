"""Distance between two recordings that does not depend on phase or on the exact random-looking tail.

A reverb fed the same signal twice by two different algorithms never agrees sample by sample, so the sample error is
useless here. What can agree is how the energy of every frequency band rises and decays over time, and how rough that
envelope is (sparse echoes fluctuate, a dense tail is smooth). Both are compared in dB."""
from __future__ import annotations

import numpy as np
from scipy import fft

N_FFT, HOP, BANDS = 2048, 480, 24
RANGE_DB = 90.0      # ignore anything this far below the loudest band-frame of the recording
FLOOR_FRAMES = 36    # frames that lie completely inside the probe's leading silence


def band_edges(rate: int) -> np.ndarray:
    return np.geomspace(80.0, min(16000.0, 0.45 * rate), BANDS + 1)


def _band_matrix(rate: int) -> np.ndarray:
    edges, freqs = band_edges(rate), np.fft.rfftfreq(N_FFT, 1 / rate)
    m = np.zeros((len(freqs), BANDS))
    for b in range(BANDS):
        m[(freqs >= edges[b]) & (freqs < edges[b + 1]), b] = 1.0
    return m / np.maximum(m.sum(axis=0), 1.0)


_CACHE: dict[int, np.ndarray] = {}


def band_energy_db(x: np.ndarray, rate: int) -> np.ndarray:
    """(frames, BANDS) mean power of each band in dB re full scale."""
    if rate not in _CACHE:
        _CACHE[rate] = _band_matrix(rate)
    x = np.asarray(x, dtype=np.float32)     # single precision halves the time of the transform
    n = (len(x) - N_FFT) // HOP + 1
    if n < 8:
        raise ValueError("signal too short to analyse")
    frames = np.lib.stride_tricks.sliding_window_view(x, N_FFT)[::HOP][:n] * np.hanning(N_FFT).astype(np.float32)
    power = np.abs(fft.rfft(frames, axis=1)) ** 2 / N_FFT
    return 10 * np.log10(power @ _CACHE[rate] + 1e-14)


def _rough(db: np.ndarray, k: int = 7) -> np.ndarray:
    """Per band: spread of the envelope around its own slow trend (dB)."""
    kernel = np.ones(k) / k
    trend = np.apply_along_axis(lambda c: np.convolve(np.pad(c, k // 2, mode="edge"), kernel, mode="valid"), 0, db)
    return (db - trend).std(axis=0)


class Reference:
    """One channel of a recording, analysed once and compared against many renderings."""

    def __init__(self, y: np.ndarray, rate: int):
        self.rate = rate
        db = band_energy_db(y, rate)
        noise = np.percentile(db[:FLOOR_FRAMES], 95, axis=0) + 3.0
        self.floor = np.maximum(noise, db.max() - RANGE_DB)
        self.db = np.maximum(db, self.floor)

    def terms(self, yhat: np.ndarray, start: int, end: int) -> tuple[np.ndarray, np.ndarray]:
        """(envelope error frames x bands, roughness error per band) between samples start and end; signed dB,
        rendering minus recording. `yhat` must reach at least `end` or the end of the recording."""
        a, b = start // HOP, min(end // HOP, len(self.db))
        h = np.maximum(band_energy_db(yhat[start: (b - 1) * HOP + N_FFT], self.rate), self.floor)[: b - a]
        ref = self.db[a: a + len(h)]
        return h - ref, _rough(h) - _rough(ref)

    def distance(self, yhat: np.ndarray, start: int, end: int) -> float:
        env, rough = self.terms(yhat, start, end)
        return float(np.abs(env).mean() + 0.5 * np.abs(rough).mean())

    def report(self, yhat: np.ndarray, start: int, end: int) -> dict:
        """Where the rendering is off: by frequency band and by position in time."""
        env = self.terms(yhat, start, end)[0]
        edges = band_edges(self.rate)
        thirds = np.array_split(np.arange(len(env)), 3)
        return {"band_hz": [round(float(np.sqrt(edges[i] * edges[i + 1]))) for i in range(BANDS)],
                "bias_db_by_band": np.round(env.mean(axis=0), 1).tolist(),
                "abs_db_by_band": np.round(np.abs(env).mean(axis=0), 1).tolist(),
                "bias_db_start_middle_end": [round(float(env[i].mean()), 1) for i in thirds]}
