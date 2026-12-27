"""End to end without hardware and without calling Claude. Needs Node.js and `npm install`."""
import base64
import json
from pathlib import Path

import numpy as np
import pytest

from pedalattack import export, pedals, probe, simulate
from pedalattack.attack import loop, prompt
from pedalattack.capture import CaptureError, PedalLink, auto_plan, capture
from pedalattack.dsp import compiler, runtime, source
from pedalattack.gui.pedal_editor import profile
from pedalattack.pedal import Pedal

PEDAL = pedals.get("nightsky")
SEEDS = sorted(loop.SEEDS.glob("*.ts"))


def record(folder: Path, keys, steps=2):
    sim = simulate.SimulatedPedal()
    plan = auto_plan(PEDAL, PEDAL.defaults() | {"mix_dry": 0}, keys, steps)
    return capture(PEDAL, plan, PedalLink(PEDAL, sim, 1, pace=0), sim, None, None, [1], [1, 2], folder,
                   latency=simulate.LATENCY, sleep=lambda s: None, log=lambda s: None)


@pytest.mark.parametrize("path", SEEDS, ids=lambda p: p.stem)
def test_starting_algorithms(path):
    code = path.read_text()
    assert not source.problems(code)
    tunes = source.tunables(code)
    module = runtime.Module(compiler.compile_wasm(source.assemble(code), checked=True))
    x = probe.make()[0][:48000]
    for u in (0.0, 0.5, 1.0):
        for rate in (44100, 192000):
            assert np.isfinite(module.render(x, rate, [t.value(u) for t in tunes])).all()


@pytest.mark.parametrize("line", ['import { a } from "../secret";', 'export * from "./x";', "export function f(): void {}",
                                  '@external("env", "x") declare function x(): void;'])
def test_candidate_cannot_reach_outside_its_file(line):
    assert source.problems(SEEDS[0].read_text() + "\n" + line)


def test_loop_and_export(tmp_path):
    session = record(tmp_path / "session", ["decay_length", "decay_texture"])
    combs = (loop.SEEDS / "combs.ts").read_text()
    answers = iter(["IDEA: broken\n```ts\nfunction tick(): void {}\n```", f"IDEA: repaired\n```ts\n{combs}\n```"])
    attack = loop.Attack(session, tmp_path / "run", budget=1, log=lambda s: None)
    attack.seeds = lambda: None
    best = attack.attack(1, parallel=1, ask=lambda *a, **k: (next(answers), 0.0))
    assert best["id"] == "r01c1" and best["idea"] == "repaired"

    document = json.loads(export.export(tmp_path / "run", name="Test", log=lambda s: None).read_text())
    assert [p["name"] for p in document["params"]] == ["Length", "Texture", "Dry", "Level"]
    plugin = runtime.Module(base64.b64decode(document["wasmBase64"]))
    fitted = best["results"][0]["params"]        # at a recorded knob position the plugin equals the tuned algorithm
    tuned = runtime.Module(compiler.compile_wasm(source.assemble(combs)))
    x = probe.make()[0][:96000]
    a = tuned.render(x, 48000, [fitted[t.name] for t in source.tunables(combs)])
    b = plugin.render(x, 48000, [p["default"] for p in document["params"][:2]] + [0.0, 1.0])
    assert np.abs(a - b).max() < 0.02 * np.abs(a).max()


def test_plan_needs_a_knob():
    with pytest.raises(CaptureError):
        auto_plan(PEDAL, PEDAL.defaults(), [], 3)


def test_new_pedal_from_the_form_and_editing_keeps_keys():
    info = {"name": "Toy Delay", "maker": "Acme", "midi_channel": "1", "inputs": "1", "outputs": "1", "on_switch": "On"}
    rows = [{"label": "Time", "cc": "20", "kind": "knob", "options": "", "default": "50"},
            {"label": "On", "cc": "23", "kind": "toggle", "options": "", "default": "1"}]
    pedal = Pedal.from_dict(profile(info, rows))
    assert pedal.effect_on_key == "on" and pedal.layout == {"KNOBS": [["time"]], "SWITCHES": [["on"]]}
    renamed = profile(info, [rows[0] | {"label": "Delay time", "key": "time"}, rows[1]])
    assert renamed["params"][0]["key"] == "time"


def test_prompt_and_answer():
    assert prompt.parse("IDEA: x\n```ts\nlet a: i32 = 0;\n```") == ("x", "let a: i32 = 0;\n")
