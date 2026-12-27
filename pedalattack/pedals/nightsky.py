"""Strymon NightSky. CC numbers: NightSky manual, "MIDI Specifications" (pp. 35-38)."""
from __future__ import annotations

from ..params import Kind, Param
from ..pedal import LfoSpec, Pedal

INTERVALS = (
    "-8va", "-M7", "-m7", "-M6", "-m6", "-P5", "-tri", "-P4", "-M3", "-m3", "-M2", "-m2", "-det",
    "+det", "+m2", "+M2", "+m3", "+M3", "+P4", "+tri", "+P5", "+m6", "+M6", "+m7", "+M7", "+8va",
)
SCALES = ("min pent", "maj pent", "major", "dorian", "min blues", "harm min", "whole tone", "dim")

_K, _S, _C, _T, _M, _R = (Kind.KNOB, Kind.STEPPED, Kind.CHOICE, Kind.TOGGLE, Kind.MOMENTARY, Kind.TRIGGER)

PARAMS: tuple[Param, ...] = (
    # MIX
    Param("mix_reverb", "Reverb", 11, _K, default=80),
    Param("mix_dry", "Dry", 12, _K, default=100),
    # MOD
    Param("mod_speed", "Speed", 13, _K, default=40),
    Param("mod_target", "Target", 14, _C, ("verb", "pitch", "filter")),
    Param("mod_depth", "Depth", 15, _K, default=40),
    Param("mod_shape", "Shape", 16, _C, ("tri", "sqr", "ramp", "saw", "rand", "env")),
    # DECAY
    Param("decay_predelay", "Pre-Delay", 17, _K, default=0),
    Param("decay_length", "Length", 18, _K, default=64),
    Param("decay_texture", "Texture", 19, _C, ("sparse", "dense", "diffuse"), default=1),
    Param("decay_size", "Size/Pitch", 20, _K, default=64),
    Param("decay_quantize", "Quantize", 21, _C, ("smooth", "half step", "scale")),
    # TONE
    Param("tone_lowcut", "Low Cut", 22, _K, default=0),
    Param("tone_highcut", "High Cut", 23, _K, default=127),
    Param("tone_filter", "Filter", 24, _C, ("regen", "lowpass")),
    Param("tone_q", "Lowpass Q", 25, _K, default=0),
    # VOICE
    Param("voice_interval", "Interval", 26, _S, INTERVALS, default=25),
    Param("voice_scale", "Scale", 27, _S, SCALES, default=2),
    Param("voice_shimmer", "Shimmer", 28, _C, ("input", "regen")),
    Param("voice_shimmer_level", "Shimmer Lvl", 29, _K, default=0),
    Param("voice_glimmer", "Glimmer", 30, _C, ("off", "high", "low")),
    Param("voice_glimmer_gain", "Glimmer Gain", 31, _K, default=64),
    Param("voice_drive", "Drive", 33, _C, ("off", "pre", "post")),
    Param("voice_drive_level", "Drive Lvl", 34, _K, default=64),
    # LIVE
    Param("freeze", "Freeze", 35, _T),
    Param("morph", "Morph", 36, _T),
    Param("morph_speed", "Morph Speed", 37, _K, default=64),
    # SEQUENCER
    Param("seq_mode", "Sequence", 41, _T),
    *(Param(f"seq_step{i}_on", f"Step {i}", 41 + i, _T) for i in range(1, 9)),
    *(Param(f"seq_step{i}_size", f"Size {i}", 49 + i, _K, default=64) for i in range(1, 9)),
    Param("seq_glide", "Glide", 58, _K, default=0),
    Param("seq_tap", "Tap", 93, _R),
    # SYSTEM
    Param("bypass", "Effect On", 102, _T, default=1),
    Param("fs_on", "FS On", 80, _M),
    Param("fs_fav", "FS Fav", 81, _M),
    Param("fs_inf", "FS Inf", 82, _M),
    Param("persist", "Persist", 83, _T),
    Param("midi_exp", "MIDI Exp", 60, _T),
    Param("midi_clock", "MIDI Clock", 63, _T),
    Param("expression", "Expression", 100, _K, default=0),
)

LAYOUT: dict[str, list[list]] = {
    "MOD": [["mod_speed", "mod_depth", ["mod_target", "mod_shape"]]],
    "DECAY": [["decay_predelay", "decay_length", "decay_size", ["decay_texture", "decay_quantize"]]],
    "MIX": [["mix_reverb", "mix_dry"]],
    "TONE": [["tone_lowcut", "tone_highcut", "tone_q", ["tone_filter"]]],
    "VOICE": [[
        "voice_interval", "voice_scale", "voice_shimmer_level", "voice_glimmer_gain", "voice_drive_level",
        ["voice_shimmer", "voice_glimmer", "voice_drive"],
    ]],
    "LIVE": [["freeze", "morph", "morph_speed"]],
    "SEQUENCER": [[*(["seq_step%d_on" % i, "seq_step%d_size" % i] for i in range(1, 9)), ["seq_mode", "seq_tap"], "seq_glide"]],
    "SYSTEM": [[["bypass", "fs_on"], ["fs_fav", "fs_inf"], ["persist", "midi_exp"], ["midi_clock"], "expression"]],
}

# Everything except the modulation controls is pinned during LFO probes so only the LFO changes between captures.
LFO = LfoSpec(
    target="mod_target", shape="mod_shape", speed="mod_speed", depth="mod_depth",
    targets=("verb", "pitch", "filter"),
    shapes=("triangle", "square", "ramp", "saw", "random"),      # 'env' follows playing dynamics: not an LFO
    target_probe=("tone", "tone", "noise"),                      # verb/pitch wobble a tone; filter wobbles noise brightness
    baseline={
        "mix_reverb": 110, "mix_dry": 0, "decay_predelay": 0, "decay_length": 70, "decay_texture": 1, "decay_size": 64,
        "decay_quantize": 0, "tone_lowcut": 0, "tone_highcut": 90, "tone_filter": 0, "tone_q": 0,
        "voice_shimmer_level": 0, "voice_glimmer": 0, "voice_drive": 0, "freeze": 0, "morph": 0, "seq_mode": 0, "bypass": 1,
    },
    speed_hz=(0.06, 12.0),   # manual: Speed adjusts the rate from 0.06 Hz (16 s sweep) to 12 Hz
)

NIGHTSKY = Pedal(
    id="nightsky", name="NightSky", maker="Strymon", params=PARAMS, layout=LAYOUT,
    panel=(("MOD", "DECAY", "MIX"), ("TONE", "VOICE", "LIVE"), ("SEQUENCER", "SYSTEM")),
    midi_channel=1, inputs=2, outputs=2,
    bank_cc=0, presets=300, manual_preset=127, program_section="SYSTEM",   # bank 0 / program 127 = Manual mode
    small_sections=("SEQUENCER",),
    performance=("freeze", "morph", "seq_mode", "persist", "midi_exp", "midi_clock", "bypass",
                 *("seq_step%d_on" % i for i in range(1, 9))),
    effect_on_key="bypass", lfo=LFO,
    about=("A reverb. Length sets the decay time, Size/Pitch the size of the space, Texture (0 sparse, 1 dense, 2 diffuse) "
           "how quickly echoes turn into a wash. Also has pre-delay, low and high cut, modulation and shimmer."),
    # dry signal straight through, effects silent: the cable test needs something to hear
    passthrough={"bypass": 1, "mix_dry": 127, "mix_reverb": 0, "freeze": 0, "morph": 0, "seq_mode": 0,
                 "voice_shimmer_level": 0, "voice_glimmer": 0, "voice_drive": 0},
    audio_notes=(
        "Mono source: use LEFT IN only. The output can still be stereo (manual, p.13).",
        "INPUT MODE switch: use LINE for an audio interface (line level; LINE adds 10 dB of clean headroom). INST is for guitars.",
    ),
)
