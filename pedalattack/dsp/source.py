"""A candidate is one AssemblyScript file with tunables and three functions. This module reads it and puts
VibePlugin's module interface around it, so the code that is searched is the code that ships.

    // @tune rt60 0.15 25 log        one line per tunable; the candidate reads p_rt60
    function reset(): void           clear all state (sampleRate is set)
    function update(): void          tunables changed: recompute coefficients
    function tick(inL: f32, inR: f32): void     one sample; set outL and outR
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MAX_TUNE = 24
MAX_BYTES = 40_000


@dataclass(frozen=True)
class Tune:
    name: str
    lo: float
    hi: float
    log: bool

    def value(self, u: float) -> float:
        u = min(1.0, max(0.0, float(u)))
        return self.lo * (self.hi / self.lo) ** u if self.log else self.lo + (self.hi - self.lo) * u


def tunables(source: str) -> list[Tune]:
    out = []
    for name, lo, hi, log in re.findall(r"^\s*//\s*@tune\s+([A-Za-z]\w*)\s+(\S+)\s+(\S+)(\s+log)?\s*$", source, re.M):
        out.append(Tune(name, float(lo), float(hi), bool(log)))
    return out


def _code_only(source: str) -> str:
    return re.sub(r"//[^\n]*|/\*.*?\*/|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'", " ", source, flags=re.S)


def problems(source: str) -> list[str]:
    if len(source.encode()) > MAX_BYTES:
        return [f"code is longer than {MAX_BYTES} bytes"]
    code, out = _code_only(source), []
    # One file only: an import would let the compiler read other files on this computer.
    if re.search(r"\b(import|export\s*\*|export\s*\{[^}]*\}\s*from)\b|@external|`", code):
        out.append("no import, re-export, @external or template strings allowed: the candidate is one file")
    if re.search(r"\bexport\b", code):
        out.append("do not export anything: the module interface is added around your code")
    try:
        tunes = tunables(source)
    except ValueError as exc:
        return out + [f"bad @tune line: {exc}"]
    names = [t.name for t in tunes]
    if not 1 <= len(tunes) <= MAX_TUNE or len(set(names)) != len(names):
        out.append(f"need 1 to {MAX_TUNE} // @tune lines with different names")
    out += [f"bad range for @tune {t.name}" for t in tunes if not t.lo < t.hi or (t.log and t.lo <= 0)]
    out += [f"missing function {f}" for f in ("reset", "update", "tick") if not re.search(rf"\bfunction\s+{f}\s*\(", code)]
    return out


HEAD = """// Module interface as VibePlugin and Klanghafen's `hafen import` expect it.
const MAX_FRAMES: i32 = 8192;
const MAX_CHANNELS: i32 = 2;
const MAX_PARAMS: i32 = 64;
const inBuf = new StaticArray<f32>(MAX_FRAMES * MAX_CHANNELS);
const outBuf = new StaticArray<f32>(MAX_FRAMES * MAX_CHANNELS);
const params = new StaticArray<f32>(MAX_PARAMS);
let sampleRate: f32 = 48000;
let channels: i32 = 2;
let outL: f32 = 0;
let outR: f32 = 0;
let fresh: bool = true;
"""

TAIL = """
export function init(sr: f32, maxFrames: i32, numChannels: i32): void {
  sampleRate = sr;
  channels = numChannels < MAX_CHANNELS ? numChannels : MAX_CHANNELS;
  outL = 0;
  outR = 0;
  fresh = true;
  reset();
}
export function getInputPtr(): usize { return changetype<usize>(inBuf); }
export function getOutputPtr(): usize { return changetype<usize>(outBuf); }
export function getParamsPtr(): usize { return changetype<usize>(params); }
export function getNumParams(): i32 { return NUM_PARAMS; }
export function process(n: i32): void {
  applyParams(n);
  for (let f = 0; f < n; f++) {
    const l = unchecked(inBuf[f]);
    const r = channels > 1 ? unchecked(inBuf[MAX_FRAMES + f]) : l;
    tick(l, r);
    mixOut(f, l, r);
  }
}
"""


def _f(v: float) -> str:
    return f"<f32>{float(v)!r}"


def assemble(source: str) -> str:
    """Module for the optimizer: parameter slot i is tunable i, in physical units."""
    tunes = tunables(source)
    decls = "".join(f"let p_{t.name}: f32 = 0;\n" for t in tunes)
    load = "".join(f"  if (p_{t.name} != unchecked(params[{i}])) {{ p_{t.name} = unchecked(params[{i}]); changed = true; }}\n"
                   for i, t in enumerate(tunes))
    return (HEAD + decls + f"const NUM_PARAMS: i32 = {len(tunes)};\n\n" + source
            + "\n\nfunction applyParams(n: i32): void {\n  let changed = fresh;\n" + load
            + "  if (changed) update();\n  fresh = false;\n}\n"
            + "function mixOut(f: i32, l: f32, r: f32): void {\n  unchecked(outBuf[f] = outL);\n"
              "  unchecked(outBuf[MAX_FRAMES + f] = outR);\n}\n" + TAIL)


def assemble_plugin(source: str, knobs: list[dict], base_u: list[float], curves: list[list[tuple[list, list]]]) -> str:
    """The shippable module: parameter slots are the pedal's knobs, then Dry and Level.

    knobs: {name, default, discrete}; base_u: fitted unit value of every tunable at the base setting;
    curves[t][k]: (knob positions, unit values) of tunable t while only knob k moves, or None."""
    tunes = tunables(source)
    n = len(knobs)
    out = [HEAD, "".join(f"let p_{t.name}: f32 = 0;\n" for t in tunes),
           f"const NUM_PARAMS: i32 = {n + 2};\n",
           f"const knob = new StaticArray<f32>({max(n, 1)});\n\n", source, "\n\n// ---- knob positions -> algorithm parameters, measured on the pedal ----\n"]
    for t, per_knob in enumerate(curves):
        for k, curve in enumerate(per_knob):
            if curve:
                for axis, values in zip("XY", curve):
                    out.append(f"const {axis}{t}_{k}: StaticArray<f32> = [{', '.join(f'{float(v):.6g}' for v in values)}];\n")
    out.append("""
function curve(v: f32, xs: StaticArray<f32>, ys: StaticArray<f32>): f32 {
  const last = xs.length - 1;
  if (v <= xs[0]) return ys[0];
  for (let i = 1; i <= last; i++) {
    if (v <= xs[i]) return ys[i - 1] + (ys[i] - ys[i - 1]) * (v - xs[i - 1]) / (xs[i] - xs[i - 1]);
  }
  return ys[last];
}
function applyParams(n: i32): void {
  let changed = fresh;
  const glide: f32 = fresh ? <f32>1 : <f32>1 - Mathf.exp(-<f32>n / (<f32>0.03 * sampleRate));
""")
    for k, info in enumerate(knobs):
        if info["discrete"]:
            out.append(f"  {{ const v = Mathf.round(params[{k}]); if (fresh || v != knob[{k}]) {{ knob[{k}] = v; changed = true; }} }}\n")
        else:
            out.append(f"  {{ let d = params[{k}] - knob[{k}]; if (fresh || Mathf.abs(d) > 0.01) "
                       f"{{ if (Mathf.abs(d) > 0.5) d *= glide; knob[{k}] = fresh ? params[{k}] : knob[{k}] + d; changed = true; }} }}\n")
    out.append("  if (changed) {\n")
    for t, (tune, per_knob) in enumerate(zip(tunes, curves)):
        terms = "".join(f" + (curve(knob[{k}], X{t}_{k}, Y{t}_{k}) - {_f(base_u[t])})" for k, c in enumerate(per_knob) if c)
        value = (f"{_f(tune.lo)} * Mathf.pow({_f(tune.hi / tune.lo)}, u)" if tune.log
                 else f"{_f(tune.lo)} + {_f(tune.hi - tune.lo)} * u")
        out.append(f"    {{ let u: f32 = {_f(base_u[t])}{terms};\n      u = Mathf.max(0, Mathf.min(1, u));\n"
                   f"      p_{tune.name} = {value}; }}\n")
    out.append("""    update();
  }
  fresh = false;
}
function mixOut(f: i32, l: f32, r: f32): void {
""")
    out.append(f"  const dry = unchecked(params[{n}]);\n  const level = unchecked(params[{n + 1}]);\n"
               "  unchecked(outBuf[f] = level * outL + dry * l);\n  unchecked(outBuf[MAX_FRAMES + f] = level * outR + dry * r);\n}\n")
    out.append(TAIL)
    return "".join(out)
