"""Tunes one compiled candidate to one recorded setting. Runs as its own process, so a candidate that hangs or
crashes takes only this process with it.

    python -m pedalattack.attack.worker JOB.json
"""
from __future__ import annotations

import json
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.optimize import differential_evolution, minimize

from .. import metrics
from ..dsp import runtime, source

MAX_RENDER_S = 0.7      # one rendering of the whole probe
POPSIZE = 8
PRIOR_WEIGHT = 3.0      # keeps the other settings near the base setting's solution, so knobs can be interpolated


class Rejected(Exception):
    pass


def recording(session: Path, setting: str):
    meta = json.loads((session / "session.json").read_text())
    x = sf.read(session / "probe.wav", dtype="float32")[0]
    wav = next(s["wav"] for s in meta["settings"] if s["name"] == setting)
    y = sf.read(session / wav, dtype="float64", always_2d=True)[0]
    return meta, x, [metrics.Reference(y[:, c], meta["rate"]) for c in range(y.shape[1])]


def score(refs, yhat: np.ndarray, start: int, end: int) -> float:
    return float(np.mean([r.distance(yhat[:, min(c, yhat.shape[1] - 1)], start, end) for c, r in enumerate(refs)]))


def sanity(checked: runtime.Module, fast: runtime.Module, tunes, x: np.ndarray, rate: int) -> None:
    """Out-of-range indexes and NaN at the extremes, speed, leftover state and block-size dependence."""
    mid = [t.value(0.5) for t in tunes]
    rng = np.random.default_rng(3)
    corners = [np.zeros(len(tunes)), np.ones(len(tunes)), *(rng.integers(0, 2, (4, len(tunes))).astype(float))]
    for sr in (44100, 96000):
        for u in corners:
            if not np.isfinite(checked.render(x[:24000], sr, [t.value(v) for t, v in zip(tunes, u)])).all():
                raise Rejected(f"NaN or infinity at {sr} Hz with tunables at the ends of their ranges: "
                               + ", ".join(f"{t.name}={t.value(v):g}" for t, v in zip(tunes, u)))
    checked.render(x, rate, mid)
    fast.render(x[:4800], rate, mid)
    t0 = time.perf_counter()
    y = fast.render(x, rate, mid)
    took = time.perf_counter() - t0
    if took > MAX_RENDER_S:
        raise Rejected(f"too slow: {took:.2f} s to render {len(x) / rate:.0f} s of audio (limit {MAX_RENDER_S} s)")
    if not np.isfinite(y).all():
        raise Rejected("NaN or infinity with all tunables in the middle of their ranges")
    if not np.allclose(y, fast.render(x, rate, mid), atol=1e-6):
        raise Rejected("reset() does not clear all state: the same input gave different output the second time")
    if not np.allclose(y, fast.render(x, rate, mid, block=163), atol=1e-4):
        raise Rejected("the output depends on the block size")


def tune(job: dict) -> dict:
    tunes = source.tunables(Path(job["source"]).read_text())
    meta, x, refs = recording(Path(job["session"]), job["setting"])
    rate, regions = meta["rate"], meta["regions"]
    fast = runtime.Module(Path(job["fast"]).read_bytes())
    if job["sanity"]:
        sanity(runtime.Module(Path(job["checked"]).read_bytes()), fast, tunes, x, rate)
    fit_a, fit_b = regions["fit"]
    head = x[: fit_b + metrics.N_FFT]     # the rest is not needed while fitting
    prior = None if job["prior"] is None else np.asarray(job["prior"])
    dim, budget = len(tunes), job["budget"]
    count = [0]

    def values(u):
        return [t.value(v) for t, v in zip(tunes, u)]

    wasm, local = Path(job["fast"]).read_bytes(), threading.local()

    def objective(u) -> float:
        count[0] += 1
        if not hasattr(local, "module"):     # one instance per thread: each has its own memory
            local.module = runtime.Module(wasm)
        yhat = local.module.render(head, rate, values(u))
        if not np.isfinite(yhat).all():
            return 1e3
        d = score(refs, yhat, fit_a, fit_b)
        if prior is not None:
            d += PRIOR_WEIGHT * float(np.mean((np.clip(u, 0, 1) - prior) ** 2))
        return d

    init = "sobol"
    if prior is not None:     # half of the first generation near the base setting's solution
        rng = np.random.default_rng(job["seed"])
        n = POPSIZE * dim
        init = rng.random((n, dim))
        init[: n // 2] = np.clip(prior + 0.12 * rng.standard_normal((n // 2, dim)), 0, 1)
        init[0] = prior
    with ThreadPoolExecutor(job["threads"]) as pool:
        de = differential_evolution(objective, [(0.0, 1.0)] * dim, maxiter=budget, popsize=POPSIZE, tol=0.0, atol=0.0,
                                    seed=job["seed"], init=init, mutation=(0.4, 1.0), recombination=0.8, polish=False,
                                    updating="deferred", workers=pool.map)
    nm = minimize(objective, de.x, method="Nelder-Mead", bounds=[(0.0, 1.0)] * dim,
                  options={"maxfev": 25 * budget, "xatol": 1e-3, "fatol": 1e-3})
    u = np.clip(nm.x if nm.fun <= de.fun else de.x, 0.0, 1.0)
    yhat = fast.render(x, rate, values(u))
    if not np.isfinite(yhat).all():
        raise Rejected("the best settings give NaN or infinity on the later parts of the signal")
    return {"setting": job["setting"], "u": [round(float(v), 5) for v in u],
            "params": {t.name: float(f"{t.value(v):.5g}") for t, v in zip(tunes, u)},
            "loss": {name: round(score(refs, yhat, a, b), 3) for name, (a, b) in regions.items()},
            "report": refs[0].report(yhat[:, 0], fit_a, regions["select"][1]),
            "at_limit": [t.name for t, v in zip(tunes, u) if v < 0.01 or v > 0.99],
            "evals": count[0]}


def main() -> None:
    job = json.loads(Path(sys.argv[1]).read_text())
    try:
        result = tune(job)
    except Rejected as exc:
        result = {"setting": job["setting"], "error": str(exc)}
    except Exception:
        result = {"setting": job["setting"], "error": traceback.format_exc(limit=-3)[-1500:]}
    Path(job["out"]).write_text(json.dumps(result))


if __name__ == "__main__":
    main()
