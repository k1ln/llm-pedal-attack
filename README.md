# llm-pedal-attack

Brute-force the algorithm inside an effect pedal, with an LLM in the loop, and get a plugin out of it.

The app sets the pedal's knobs over MIDI and records what comes out. Claude then writes candidate algorithms, a numeric
optimizer tunes each one to every recording, and the best one is exported as a plugin for
[VibePlugin](https://github.com/k1ln/VibePlugin) and [Klanghafen](https://github.com/k1ln/Klanghafen).

```
pedal  --MIDI + audio-->  recordings at several knob positions
                                |
        +-----------------------v------------------------+
        |  Claude writes an algorithm (AssemblyScript)   |
        |  it is compiled to wasm                        |
        |  the optimizer tunes it to each recording      |<---- error report
        |  the best one so far is kept                   |------+
        +-----------------------+------------------------+
                                |
                     NAME.vstai + NAME.wasm
```

The first target is the **Strymon NightSky**. Other MIDI pedals are added with a form in the app.

> **Status: early.** The whole chain runs on a built-in *simulated* pedal. It has **not yet been run against a real
> NightSky** or any other hardware, so nothing here says how close it gets to a real pedal.

## Requirements

- Python 3.10+ and [Node.js](https://nodejs.org) (for the AssemblyScript compiler)
- [Claude Code](https://claude.com/claude-code), installed and logged in: the app calls `claude -p`
- For real hardware: a MIDI connection to the pedal and an audio interface

Developed on macOS. It has not been tried on Windows or Linux.

```sh
git clone https://github.com/k1ln/llm-pedal-attack && cd llm-pedal-attack
npm install
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/llm-pedal-attack
```

## Using the app

The main window shows the pedal's panel. Pick the MIDI output, then press **ATTACK…**

1. **Audio interface:** choose it and the channels. **TEST CABLES** finds them for you.
2. **What to learn:** tick the knobs the plugin should have. Everything else stays as set on the main panel.
   For the NightSky, **PLAIN REVERB PRESET** sets the panel to reverb only and ticks Length, Size and Texture.
3. **Record:** every ticked knob is moved on its own while the others stay put.
4. **Attack:** choose rounds and candidates per round, then start. The leaderboard fills as candidates are tuned.
5. **Winner:** compare **PLAY PEDAL** with **PLAY COPY**, then **EXPORT .vstai**.

Sessions are saved in `~/Documents/Pedal Attack/`. To try all of it without hardware, tick *use the simulated pedal*.

### A new pedal

**ADD PEDAL…** takes the name and one line per control (label, CC number, type) from the pedal's manual. The pedal then
gets its own panel and can be attacked like the built-in one. The text about what the pedal does is passed to Claude.

## The result

| File | Use |
|---|---|
| `NAME.vstai` | open it in VibePlugin |
| `NAME.vstai` | `./hafen import NAME.vstai` in Klanghafen, which builds CLAP, VST3, AU and more |
| `NAME.wasm` | the compiled audio module on its own |
| `report.txt` | the error at every recorded setting |

The plugin has the knobs you ticked, plus *Dry* and *Level*. Between recorded positions it interpolates, and the
recorded settings are stored as presets.

## From the command line

```sh
llm-pedal-attack ports
llm-pedal-attack route   --device EVO4 --midi "USB MIDI"
llm-pedal-attack capture --device EVO4 --midi "USB MIDI" --send 1 --return 1,2 --out sessions/sky
llm-pedal-attack attack  sessions/sky --rounds 5 --parallel 3 --model opus
llm-pedal-attack show    runs/sky
llm-pedal-attack export  runs/sky --name "My Sky"
```

`capture --simulate` needs no hardware. `capture` without the app uses the built-in NightSky reverb plan
(`pedalattack/plans/`); pass `--plan` for your own.

## How it works

**Test signal** (18 s, three parts):

| Part | Material | Used for |
|---|---|---|
| fit | click, noise burst, sweep | the optimizer tunes on this |
| select | plucked notes | decides which algorithm wins |
| test | chords and drum-like hits | only reported, never used to choose |

**Error:** reverbs never match sample by sample, so the comparison is how the energy in 24 frequency bands rises and
decays over time, plus how grainy each band is, in dB. Phase is ignored.

**Candidates** are single AssemblyScript files with `// @tune` lines and three functions (`reset`, `update`, `tick`).
The search starts from a feedback delay network, a comb reverb and a simple drive/filter in
[pedalattack/seeds/](pedalattack/seeds/). The same source is compiled with the flags VibePlugin uses, so what is scored
is what ships.

**What Claude sees:** its earlier code, the knob settings, your notes about the pedal and error numbers. No audio is
sent.

**Running LLM-written code:** candidates run only as WebAssembly modules that import nothing, so they cannot reach your
files or the network. The compiler accepts one file with no imports.

**Time and cost:** tuning one candidate to seven settings took about 1.5 minutes on a 12-core Apple M4 Pro. Recording
seven settings takes about 3 minutes. Each candidate is one `claude` call (two if it has to be repaired), billed or
counted against your plan as usual; `--max-cost` stops a command-line run.

## Limits

- **Reverbs are what it is built for.** The error measure says little about distortion character or slow modulation.
- Knobs are learned **one at a time**; how two knobs interact is not measured.
- The pedal is played and recorded at one level, with a mono input. Stereo width is not measured.
- Exported plugins were checked by importing one into Klanghafen, building it and running `hafen check`. They have not
  been tried in a DAW.
- A pedal that cannot be set over MIDI is not supported.

## License

[MIT](LICENSE). Not affiliated with or endorsed by Strymon; product names belong to their owners. Make sure you are
allowed to copy what you measure before you publish a plugin made from it.
