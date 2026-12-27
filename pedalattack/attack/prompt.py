"""What Claude is told. It never gets audio: only code, knob values and error numbers."""
from __future__ import annotations

import json
import re

SYSTEM = """You are a DSP engineer reverse-engineering the algorithm inside a hardware effect pedal from black-box measurements.
You write one candidate algorithm per answer, in AssemblyScript. A numeric optimizer then tunes its tunables separately
for every knob setting, so you choose the STRUCTURE (topology, delay lengths, filters, nonlinearities, modulation) and
expose as tunables what should be measured. The winning code ships as an audio plugin.

The candidate is one file containing only:
- one line per tunable:   // @tune name low high        (add " log" for a logarithmic range)
  At most 24; fewer are tuned more reliably. The code reads each as the global f32 variable p_name.
- top-level constants, StaticArrays and state
- function reset(): void      clears ALL state. The global sampleRate: f32 is already set.
- function update(): void     called when tunables changed: compute coefficients here.
- function tick(inL: f32, inR: f32): void    one sample. Set the globals outL and outR (both f32) to the pedal's full output.
Do not declare sampleRate, outL, outR or p_* yourself. No export, no import, no decorators with @external, no template strings.

AssemblyScript is not TypeScript:
- use f32 and i32 and cast explicitly: <f32>i. The left operand decides the type of an expression.
- math is Mathf.sin, Mathf.pow, Mathf.exp, Mathf.tanh, Mathf.PI ...
- allocate every StaticArray at top level with a fixed size big enough for 192 kHz; never allocate inside functions
  (no new, no array literals in functions). Clear with memory.fill(changetype<usize>(a), 0, (<usize>LENGTH) << 2).
- no closures, no union types, no any. Index checks are off in the shipped build, so never go out of range.
- stable for every tunable combination in range and every sample rate from 44.1 to 192 kHz
- cheap: 18 s of audio must render in well under 0.7 s

The error compares 24 log-spaced frequency bands (80 Hz - 16 kHz) over time, in dB, plus how rough each band's envelope
is. It ignores phase. Lower is better; 0 means identical. The test signal is mono, fed to both inputs.

Answer with one line starting "IDEA:" that says what you changed and why, then exactly one ```ts block with the
complete file."""

ANGLES = (
    "Improve the current best: find the largest remaining error in the report and change the structure to fix it.",
    "Try a structurally different topology from the ones already tried.",
    "Question a fixed choice in the current best (delay lengths, number of lines, early reflections, filter placement, "
    "diffusion, modulation) and either expose it as a tunable or replace it.",
    "Simplify the current best: remove what the fitted values show is unused, then add one mechanism it lacks.",
)


def _knobs(meta: dict) -> str:
    lines = [f"Pedal: {meta['name']}. Recorded at {meta['rate']} Hz, {meta.get('channels', 1)} output channel(s).",
             "Recorded knob settings (the first is the base; the others list what they change; knobs are 0-127):"]
    lines += [f"  {s['name']}: {json.dumps(s['changes']) if s['changes'] else 'base setting'}" for s in meta["settings"]]
    return "\n".join(lines)


def _report(results: list[dict]) -> str:
    hz = results[0]["report"]["band_hz"]
    lines = ["Band centres in Hz: " + " ".join(map(str, hz)),
             "For each setting: error (fitted part / unseen part), signed level error per band (your model minus pedal, dB),",
             "absolute error per band, signed level error at start/middle/end (positive at the end = your tail is too long),",
             "fitted tunables."]
    for r in results:
        lines.append(f"- {r['setting']}: error {r['loss']['fit']:.2f} / {r['loss']['select']:.2f}")
        lines.append("    bands: " + " ".join(f"{v:+.0f}" for v in r["report"]["bias_db_by_band"]))
        lines.append("    abs:   " + " ".join(f"{v:.0f}" for v in r["report"]["abs_db_by_band"]))
        lines.append("    time:  " + " / ".join(f"{v:+.1f}" for v in r["report"]["bias_db_start_middle_end"]))
        lines.append("    tunables: " + ", ".join(f"{k}={v:g}" for k, v in r["params"].items()))
        if r["at_limit"]:
            lines.append("    stuck at a range limit: " + ", ".join(r["at_limit"]))
    return "\n".join(lines)


def build(meta: dict, about: str, best: dict | None, best_code: str, history: list[dict], angle: str) -> str:
    tried = []
    for h in history[-30:]:
        outcome = f"error {h['score']:.3f}" if h.get("score") is not None else f"REJECTED: {h.get('error', '')[:300]}"
        tried.append(f"  {h['id']}: {outcome} - {h.get('idea', '')[:200]}")
    parts = [_knobs(meta)]
    if about:
        parts.append("Notes about the pedal from its owner:\n" + about)
    parts.append("Candidates tried so far:\n" + "\n".join(tried))
    if best:
        parts.append(f"Current best is {best['id']} with mean error {best['score']:.3f}:\n```ts\n{best_code}\n```")
        parts.append(_report(best["results"]))
    parts.append("Your task this time: " + angle)
    return "\n\n".join(parts)


def repair(code: str, error: str) -> str:
    return (f"This candidate was rejected:\n```ts\n{code}\n```\nThe reason:\n{error[:2000]}\n\n"
            "Fix exactly that and answer with the IDEA: line and the complete corrected file.")


def parse(answer: str) -> tuple[str, str]:
    """(idea, code); code is "" if the answer had no code block."""
    blocks = re.findall(r"```(?:ts|typescript|assemblyscript)?[ \t]*\n(.*?)```", answer, re.DOTALL)
    idea = re.search(r"^\W*IDEA:\s*(.+)$", answer, re.MULTILINE)
    return (idea.group(1).strip() if idea else ""), (max(blocks, key=len) if blocks else "")
