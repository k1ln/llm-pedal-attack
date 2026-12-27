"""Turns the winner into files for VibePlugin and Klanghafen: a .vstai (code, compiled wasm, knobs, window) and the
bare .wasm. The plugin's knobs are the pedal knobs that were varied while recording."""
from __future__ import annotations

import base64
import html
import json
import re
from pathlib import Path

import numpy as np

from . import pedals
from .attack import worker
from .dsp import compiler, runtime, source
from .params import Kind

DRY_MAX, LEVEL_MAX = 1.5, 2.0


def mapping(pedal, meta: dict, entry: dict):
    """(knobs, base unit values, curves[tunable][knob]) from the settings that move exactly one knob."""
    fitted = {r["setting"]: r["u"] for r in entry["results"]}
    base = meta["settings"][0]
    diffs = {s["name"]: {k: v for k, v in s["params"].items() if v != base["params"][k]} for s in meta["settings"][1:]}
    varied = [p for p in pedal.stateful if any(list(d) == [p.key] for d in diffs.values())]
    base_u = fitted[base["name"]]
    curves = []
    for t in range(len(base_u)):
        per_knob = []
        for p in varied:
            points = {base["params"][p.key]: base_u[t]}
            for name, d in diffs.items():
                if list(d) == [p.key] and name in fitted:
                    points[d[p.key]] = fitted[name][t]
            xs = sorted(points)
            moves = max(points.values()) - min(points.values()) > 1e-3
            per_knob.append((xs, [points[x] for x in xs]) if moves else None)
        curves.append(per_knob)
    knobs = [{"key": p.key, "name": p.label, "max": p.max, "default": base["params"][p.key],
              "discrete": p.kind is not Kind.KNOB, "options": list(p.options)} for p in varied]
    return knobs, base_u, curves


def window(title: str, params: list[dict], options: dict[int, list[str]]) -> str:
    rows = []
    for p in params:
        i = p["index"]
        if i in options:
            control = (f'<select data-i="{i}">' + "".join(f'<option value="{n}">{html.escape(o)}</option>'
                                                         for n, o in enumerate(options[i])) + "</select>")
        else:
            step = p.get("step", (p["max"] - p["min"]) / 1000)
            control = f'<input type="range" data-i="{i}" min="{p["min"]}" max="{p["max"]}" step="{step}"><output></output>'
        rows.append(f"<label><span>{html.escape(p['name'])}</span>{control}</label>")
    values = json.dumps({p["index"]: p["value"] for p in params})
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>
 body{{margin:0;padding:22px 28px;background:#1a1d25;color:#e8eaf0;font:13px system-ui,sans-serif}}
 h1{{margin:0 0 18px;font-size:19px;color:#7f8cff}}
 label{{display:grid;grid-template-columns:120px 1fr 56px;gap:12px;align-items:center;margin:11px 0}}
 input{{width:100%;accent-color:#7f8cff}} select{{background:#10131a;color:#e8eaf0;border:1px solid #2b303c;padding:4px}}
 output{{color:#7d8494;text-align:right}}
</style></head><body>
<h1>{html.escape(title)}</h1>
{chr(10).join(rows)}
<script>
const values = {values};
const controls = [...document.querySelectorAll('[data-i]')];
function show(c, v) {{
  c.value = v;
  if (c.nextElementSibling && c.nextElementSibling.tagName === 'OUTPUT')
    c.nextElementSibling.textContent = (+c.max > 10 ? Math.round(v) : (+v).toFixed(2));
}}
for (const c of controls) {{
  const i = +c.dataset.i;
  show(c, values[i]);
  c.addEventListener('input', () => {{ show(c, c.value); window.vstai?.setParam(i, +c.value); }});
}}
window.vstai?.onParam?.((i, v) => {{ const c = controls.find(c => +c.dataset.i === i); if (c) show(c, v); }});
</script></body></html>
"""


def export(run: Path, out: Path | None = None, name: str | None = None, candidate: str | None = None, log=print) -> Path:
    run = Path(run)
    entry_file = run / "candidates" / f"{candidate}.json" if candidate else run / "best.json"
    if not entry_file.exists():
        raise ValueError(f"nothing to export: {entry_file} does not exist")
    entry = json.loads(entry_file.read_text())
    if entry.get("score") is None:
        raise ValueError(f"{entry['id']} was rejected and cannot be exported")
    code = (run / "candidates" / f"{entry['id']}.ts").read_text()
    session = Path((run / "session.txt").read_text().strip())
    meta = json.loads((session / "session.json").read_text())
    pedal = pedals.get(meta["pedal"])
    name = name or f"{pedal.name} attack"
    safe = re.sub(r"[^A-Za-z0-9 _-]+", "-", name).strip() or "plugin"

    knobs, base_u, curves = mapping(pedal, meta, entry)
    module = source.assemble_plugin(code, knobs, base_u, curves)
    wasm = compiler.compile_wasm(module)

    params, options = [], {}
    for i, k in enumerate(knobs):
        p = {"name": k["name"], "index": i, "min": 0, "max": k["max"], "default": k["default"], "value": k["default"]}
        if k["discrete"]:
            p["step"] = 1
        if k["options"]:
            options[i] = k["options"]
        params.append(p)
    n = len(knobs)
    for i, label, top, value in ((n, "Dry", DRY_MAX, 0.0), (n + 1, "Level", LEVEL_MAX, 1.0)):
        params.append({"name": label, "index": i, "min": 0, "max": top, "default": value, "value": value})

    # The recorded settings become factory presets, and each is played through the finished module.
    presets, lines = [], [f"{name}: {entry['id']}, mean error {entry['score']:.3f} dB on unseen notes", "",
                          "setting                 fitted   plugin   (dB, unseen notes)"]
    player = runtime.Module(wasm)
    fitted = {r["setting"]: r["loss"]["select"] for r in entry["results"]}
    for s in meta["settings"]:
        knob_values = [s["params"][k["key"]] for k in knobs]
        presets.append({"name": s["name"], "values": {str(i): v for i, v in enumerate(knob_values)}})
        _, x, refs = worker.recording(session, s["name"])
        y = player.render(x, meta["rate"], knob_values + [0.0, 1.0])
        lines.append(f"{s['name'][:22]:22}  {fitted[s['name']]:6.2f}   {worker.score(refs, y, *meta['regions']['select']):6.2f}")

    document = {"format": 1, "name": name, "isInstrument": False, "language": "assemblyscript", "assembly": module,
                "html": window(name, params, options), "wasmBase64": base64.b64encode(wasm).decode(),
                "params": params, "presets": presets, "promptHistory": [], "locked": False,
                "explanation": f"Algorithm found by llm-pedal-attack from recordings of a {pedal.title}. {entry.get('idea', '')}"}
    folder = Path(out) if out else run / "export"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{safe}.vstai"
    target.write_text(json.dumps(document, indent=1))
    (folder / f"{safe}.wasm").write_bytes(wasm)
    (folder / "report.txt").write_text("\n".join(lines) + "\n")
    for line in lines:
        log(line)
    log(f"\n{target}\n  VibePlugin: open this file.\n  Klanghafen: ./hafen import '{target.resolve()}'")
    return target
