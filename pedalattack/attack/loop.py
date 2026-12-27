"""Rounds of: ask Claude for several candidates -> compile -> tune each to every recording -> keep the best.

Everything lands in the run folder, and running it again continues it:
    candidates/r02c1.ts   the code          candidates/r02c1.json  idea, scores, fitted values
    best.ts, best.json    the current winner
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from .. import pedals
from ..dsp import compiler, source
from . import llm, prompt

SEEDS = Path(__file__).resolve().parents[1] / "seeds"
WORKER_TIMEOUT_S = 1800


class Stopped(Exception):
    pass


class Attack:
    def __init__(self, session: Path, run: Path, budget: int = 25, jobs: int = 0, log: Callable[[str], None] = print,
                 on_result: Callable[[dict], None] = lambda entry: None, stop: threading.Event | None = None) -> None:
        self.session, self.run, self.budget, self.log = Path(session).resolve(), Path(run).resolve(), budget, log
        self.jobs = jobs or max(1, (os.cpu_count() or 4) - 2)
        self.on_result, self.stop = on_result, stop or threading.Event()
        self.meta = json.loads((self.session / "session.json").read_text())
        if not self.meta["settings"]:
            raise RuntimeError(f"no recordings in {self.session}")
        self.meta["channels"] = sf.info(self.session / self.meta["settings"][0]["wav"]).channels
        self.candidates = self.run / "candidates"
        self.candidates.mkdir(parents=True, exist_ok=True)
        (self.run / "session.txt").write_text(str(self.session))
        self.history = [json.loads(p.read_text()) for p in sorted(self.candidates.glob("*.json"))]

    @property
    def best(self) -> dict | None:
        scored = [h for h in self.history if h.get("score") is not None]
        return min(scored, key=lambda h: h["score"]) if scored else None

    # ---- evaluation ------------------------------------------------------------------------------
    def _one(self, job: dict) -> dict:
        work = Path(job["out"]).parent
        work.mkdir(parents=True, exist_ok=True)
        (work / "job.json").write_text(json.dumps(job))
        env = dict(os.environ, OMP_NUM_THREADS="1", VECLIB_MAXIMUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
        with (work / "stderr.txt").open("w") as err:
            proc = subprocess.Popen([sys.executable, "-m", "pedalattack.attack.worker", str(work / "job.json")],
                                    env=env, stdout=subprocess.DEVNULL, stderr=err)
            deadline = time.monotonic() + WORKER_TIMEOUT_S
            while proc.poll() is None:
                if self.stop.is_set() or time.monotonic() > deadline:
                    proc.kill()
                    proc.wait()
                    if self.stop.is_set():
                        raise Stopped()
                    return {"setting": job["setting"], "error": f"took longer than {WORKER_TIMEOUT_S} s (endless loop?)"}
                time.sleep(0.1)
        try:
            return json.loads(Path(job["out"]).read_text())
        except (OSError, ValueError):
            tail = (work / "stderr.txt").read_text()[-800:]
            return {"setting": job["setting"], "error": f"crashed (exit {proc.returncode}, e.g. an index out of range): {tail}"}

    def _tune(self, cid: str, code: str) -> list[dict] | str:
        """Results for all settings, or the reason why the candidate is unusable."""
        bad = source.problems(code)
        if bad:
            return "; ".join(bad[:5])
        work = self.run / "work" / cid
        work.mkdir(parents=True, exist_ok=True)
        try:
            module = source.assemble(code)
            for name, checked in (("checked", True), ("fast", False)):
                (work / f"{name}.wasm").write_bytes(compiler.compile_wasm(module, checked))
        except (compiler.CompileError, subprocess.TimeoutExpired) as exc:
            return f"does not compile: {exc}"
        names = [s["name"] for s in self.meta["settings"]]

        others = max(1, len(names) - 1)

        def job(i: int, prior=None) -> dict:
            return {"source": str(self.candidates / f"{cid}.ts"), "fast": str(work / "fast.wasm"),
                    "checked": str(work / "checked.wasm"), "session": str(self.session), "setting": names[i],
                    "out": str(work / str(i) / "result.json"), "budget": self.budget, "seed": i, "prior": prior,
                    "sanity": i == 0,
                    "threads": min(8, self.jobs) if i == 0 else max(1, self.jobs // others)}

        base = self._one(job(0))      # the base setting first: it checks the code and anchors the others
        if "error" in base:
            return f"{base['setting']}: {base['error']}"
        with ThreadPoolExecutor(self.jobs) as pool:
            rest = list(pool.map(lambda i: self._one(job(i, base["u"])), range(1, len(names))))
        failed = next((r for r in rest if "error" in r), None)
        return f"{failed['setting']}: {failed['error']}" if failed else [base, *rest]

    def evaluate(self, cid: str, code: str, idea: str) -> dict:
        if self.stop.is_set():
            raise Stopped()
        path = self.candidates / f"{cid}.ts"
        path.write_text(code)
        entry = {"id": cid, "idea": idea, "score": None}
        outcome = self._tune(cid, code)
        shutil.rmtree(self.run / "work" / cid, ignore_errors=True)
        if isinstance(outcome, str):
            entry["error"] = outcome
        else:
            entry["results"] = outcome
            for part in ("fit", "select", "test"):
                entry[f"mean_{part}"] = round(float(np.mean([r["loss"][part] for r in outcome])), 3)
            entry["score"] = entry["mean_select"]
        previous = self.best
        (self.candidates / f"{cid}.json").write_text(json.dumps(entry, indent=1))
        self.history = [h for h in self.history if h["id"] != cid] + [entry]
        if entry["score"] is None:
            self.log(f"  {cid}: rejected - {' '.join(entry['error'].split())[:300]}")
        else:
            new = previous is None or entry["score"] < previous["score"]
            if new:
                shutil.copy(path, self.run / "best.ts")
                (self.run / "best.json").write_text(json.dumps(entry, indent=1))
            self.log(f"  {cid}: error {entry['score']:.3f} dB (test {entry['mean_test']:.3f}){'  <- new best' if new else ''}")
        self.on_result(entry)
        return entry

    # ---- the loop --------------------------------------------------------------------------------
    def seeds(self) -> None:
        for path in sorted(SEEDS.glob("*.ts")):
            cid = f"r00_{path.stem}"
            if not any(h["id"] == cid for h in self.history):
                self.log(f"starting algorithm: {path.stem}")
                code = path.read_text()
                self.evaluate(cid, code, code.splitlines()[0].lstrip("/ "))

    def attack(self, rounds: int, parallel: int = 3, model: str | None = None, effort: str | None = None,
               target: float = 0.0, max_cost: float = 0.0, about: str = "", ask=llm.ask) -> dict | None:
        about = about or pedals.get(self.meta["pedal"]).about
        self.seeds()
        cost = 0.0
        done = max((int(h["id"][1:3]) for h in self.history), default=0)

        def call(text):
            try:
                return ask(text, prompt.SYSTEM, model=model, effort=effort)
            except llm.LlmError as exc:
                return exc

        for r in range(done + 1, done + rounds + 1):
            best = self.best
            if self.stop.is_set():
                raise Stopped()
            if best and best["score"] <= target:
                self.log(f"target of {target} dB reached")
                break
            if max_cost and cost >= max_cost:
                self.log(f"cost limit of ${max_cost:.2f} reached")
                break
            code = (self.candidates / f"{best['id']}.ts").read_text() if best else ""
            prompts = [prompt.build(self.meta, about, best, code, self.history,
                                    prompt.ANGLES[(r + i) % len(prompt.ANGLES)]) for i in range(parallel)]
            self.log(f"round {r}: asking Claude for {parallel} candidate(s)...")
            with ThreadPoolExecutor(parallel) as pool:
                answers = list(pool.map(call, prompts))
            if all(isinstance(a, Exception) for a in answers):
                raise answers[0]
            for i, answer in enumerate(answers, 1):
                if isinstance(answer, Exception):
                    self.log(f"  call {i} failed: {answer}")
                    continue
                cid = f"r{r:02d}c{i}"
                cost += answer[1]
                idea, new_code = prompt.parse(answer[0])
                if not new_code:
                    self.log(f"  call {i}: the answer had no code")
                    continue
                self.log(f"  {cid} idea: {idea[:200]}")
                entry = self.evaluate(cid, new_code, idea)
                if entry["score"] is None:      # one repair: mostly compile errors
                    self.log(f"  {cid}: asking Claude to fix it")
                    fixed = call(prompt.repair(new_code, entry["error"]))
                    if isinstance(fixed, Exception):
                        self.log(f"  repair failed: {fixed}")
                        continue
                    cost += fixed[1]
                    idea2, code2 = prompt.parse(fixed[0])
                    if code2:
                        self.evaluate(cid, code2, idea2 or idea)
            self.log(f"round {r} done; cost so far as reported by the CLI: ${cost:.2f}")
        return self.best
