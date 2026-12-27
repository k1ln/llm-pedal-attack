"""`llm-pedal-attack` opens the app. The same steps as commands: ports -> route -> capture -> attack -> export."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from . import audio_io, midi_io, pedals, routing

PLANS = Path(__file__).resolve().parent / "plans"


def _pick(items: list, wanted: str | None, label, what: str):
    found = [i for i in items if wanted and wanted.lower() in label(i).lower()]
    if len(found) == 1:
        return found[0]
    listing = "\n  ".join(label(i) for i in items) or "(none found)"
    raise SystemExit(f"choose {what} with a unique part of its name. Available:\n  {listing}")


def _channels(text: str) -> list[int]:
    return [int(v) for v in text.split(",")]


def _hardware(args, pedal):
    device = _pick(audio_io.duplex(audio_io.list_devices()), args.device, lambda d: d.label, "--device")
    midi = midi_io.MidiIO()
    if not midi.available:
        raise SystemExit("MIDI needs mido and python-rtmidi")
    names = midi.output_names()[2:]
    midi.open_output(_pick(names, args.midi, str, "--midi (the MIDI output to the pedal)"))
    return device, midi


def cmd_ports(args) -> None:
    print("MIDI outputs:", *(midi_io.MidiIO.output_names()[2:] or ["(none)"]), sep="\n  ")
    print("Audio interfaces:", *([d.label for d in audio_io.duplex(audio_io.list_devices())] or ["(none)"]), sep="\n  ")


def cmd_route(args) -> None:
    from .capture import PedalLink
    pedal = pedals.get(args.pedal)
    device, midi = _hardware(args, pedal)
    baseline_file = Path("route_baseline.json")
    if pedal.passthrough:
        PedalLink(pedal, midi, args.channel or pedal.midi_channel).apply(pedal.defaults() | pedal.passthrough)
    scan = routing.scan(audio_io.SoundDeviceBackend(), device, device, device.outputs, device.inputs, level_db=args.level)
    if args.baseline:
        baseline_file.write_text(json.dumps(scan.__dict__))
        print(f"baseline saved to {baseline_file}. Plug the pedal's cables in and run `route` again.")
        return
    base = routing.Scan(**json.loads(baseline_file.read_text())) if baseline_file.exists() else None
    found = routing.paths(scan, base)
    for p in found:
        print(f"  output {p.out} -> input {p.inp}: {p.gain_db:+.1f} dB" + ("" if p.new else "  (also there without the pedal)"))
    print(*routing.advice(pedal, scan, found, base is not None), sep="\n")


def cmd_capture(args) -> None:
    from .capture import PedalLink, capture, load_plan
    pedal = pedals.get(args.pedal)
    path = Path(args.plan or PLANS / f"{pedal.id}_reverb.json")
    if not path.exists():
        raise SystemExit(f"no plan at {path}: give --plan, or record from the app where you tick the knobs")
    plan = load_plan(path, pedal)
    folder = Path(args.out or f"sessions/{dt.datetime.now():%Y%m%d-%H%M%S}-{pedal.id}{'-simulated' if args.simulate else ''}")
    latency, sleep = None, None
    if args.simulate:
        from .simulate import LATENCY, SimulatedPedal
        sim = SimulatedPedal()
        link, audio, device, latency = PedalLink(pedal, sim, 1, pace=0), sim, None, LATENCY
        sleep = lambda seconds: None
    else:
        device, midi = _hardware(args, pedal)
        link, audio = PedalLink(pedal, midi, args.channel or pedal.midi_channel), audio_io.SoundDeviceBackend()
        if args.latency_ms is not None:
            latency = round(args.latency_ms * 48)
    print(f"recording {len(plan)} settings into {folder}")
    capture(pedal, plan, link, audio, device, device, _channels(args.send), _channels(args.returns), folder,
            settle=args.settle, latency=latency, **({"sleep": sleep} if sleep else {}))
    print(f"\nnext:  llm-pedal-attack attack {folder}")


def cmd_attack(args) -> None:
    from .attack.loop import Attack
    session = Path(args.session)
    run = Path(args.run or f"runs/{session.resolve().name}")
    attack = Attack(session, run, budget=args.budget, jobs=args.jobs)
    about = Path(args.about).read_text() if args.about else ""
    best = attack.attack(args.rounds, args.parallel, args.model, args.effort, args.target, args.max_cost, about)
    if best:
        print(f"\nbest: {best['id']}, error {best['score']:.3f} dB (test {best['mean_test']:.3f})")
        print(f"next:  llm-pedal-attack export {run}")


def cmd_export(args) -> None:
    from .export import export
    export(Path(args.run), args.out, args.name, args.candidate)


def cmd_gui(args) -> None:
    from .gui.app import App
    App().mainloop()


def cmd_show(args) -> None:
    rows = [json.loads(p.read_text()) for p in sorted((Path(args.run) / "candidates").glob("*.json"))]
    if not rows:
        raise SystemExit("no candidates in this run")
    for h in sorted(rows, key=lambda h: (h.get("score") is None, h.get("score") or 0)):
        score = f"{h['score']:6.3f}  test {h['mean_test']:6.3f}" if h.get("score") is not None else "rejected            "
        print(f"{score}  {h['id']:14} {h.get('idea', '')[:100]}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="llm-pedal-attack", description="Brute-force an effect pedal's algorithm with an LLM.")
    sub = ap.add_subparsers(dest="command")
    ap.set_defaults(func=cmd_gui)

    def command(name, func, help):
        p = sub.add_parser(name, help=help)
        p.set_defaults(func=func)
        return p

    command("ports", cmd_ports, "list MIDI outputs and audio interfaces")
    for name, func, help in (("route", cmd_route, "find which cables go where"),
                             ("capture", cmd_capture, "record the pedal at the settings of a plan")):
        p = command(name, func, help)
        p.add_argument("--pedal", default=pedals.DEFAULT_ID)
        p.add_argument("--device", help="audio interface (part of its name)")
        p.add_argument("--midi", help="MIDI output to the pedal (part of its name)")
        p.add_argument("--channel", type=int, help="MIDI channel (default: the pedal's)")
        if name == "route":
            p.add_argument("--baseline", action="store_true", help="scan with the pedal's cables unplugged")
            p.add_argument("--level", type=float, default=-30.0, help="test tone level in dBFS")
        else:
            p.add_argument("--send", default="1", help="interface output(s) wired to the pedal input")
            p.add_argument("--return", dest="returns", default="1,2", help="interface inputs wired to the pedal outputs")
            p.add_argument("--plan", help="JSON list of knob settings (default: built-in reverb plan)")
            p.add_argument("--out", help="session folder (an existing one is continued)")
            p.add_argument("--settle", type=float, default=6.0, help="seconds to let the last tail die away")
            p.add_argument("--latency-ms", type=float, help="skip the latency measurement")
            p.add_argument("--simulate", action="store_true", help="no hardware: use a made-up stand-in pedal")

    p = command("attack", cmd_attack, "let Claude search for the algorithm")
    p.add_argument("session")
    p.add_argument("--run", help="run folder (default: runs/<session name>); an existing one is continued")
    p.add_argument("--rounds", type=int, default=5)
    p.add_argument("--parallel", type=int, default=3, help="candidates per round (one Claude call each)")
    p.add_argument("--model", help="model for the Claude CLI (default: the CLI's own)")
    p.add_argument("--effort", help="reasoning effort for the Claude CLI")
    p.add_argument("--budget", type=int, default=25, help="optimizer generations per setting")
    p.add_argument("--jobs", type=int, default=0, help="settings tuned at once (default: cores - 2)")
    p.add_argument("--target", type=float, default=0.0, help="stop at this error in dB")
    p.add_argument("--max-cost", type=float, default=0.0, help="start no new round after this many USD")
    p.add_argument("--about", help="text file with notes about the pedal, passed to Claude")

    p = command("export", cmd_export, "turn the winner into a .vstai for VibePlugin / Klanghafen")
    p.add_argument("run")
    p.add_argument("--name", help="plugin name")
    p.add_argument("--out", help="folder (default: RUN/export)")
    p.add_argument("--candidate", help="export this candidate instead of the best one")

    command("gui", cmd_gui, "open the app (also what runs without a command)")
    command("show", cmd_show, "leaderboard of a run").add_argument("run")

    args = ap.parse_args(argv)
    from .capture import CaptureError
    try:
        args.func(args)
    except (CaptureError, RuntimeError, ValueError) as exc:
        raise SystemExit(f"error: {exc}")
    except KeyboardInterrupt:
        sys.exit("\nstopped. Run the same command again to continue.")


if __name__ == "__main__":
    main()
