"""Audio effects: Spotify's pedalboard behind a small, typed chain format.

A chain is a list of stages. Each stage is ``{"type": <effect>, "params":
{...}, "bypass": bool}``. Effect types are either pedalboard plugins
(Reverb, Compressor, PitchShift, ...) or a few stages written here in numpy
for things pedalboard has no plugin for: background noise and mains hum,
tremolo, a ring modulator (robots), a radio squelch, tape speed, time
stretch, reverse, and impulse responses generated in code for the
Convolution stage (rooms, a spring, a plate, a phone box).

``EFFECTS`` describes every type and its parameters (range, unit, scale) so
the UI can draw knobs without knowing anything about pedalboard. ``PRESETS``
is the library of ready-made chains. ``render`` runs a chain on encoded
audio bytes and returns encoded bytes.

Everything here is CPU work in the calling thread: pedalboard releases the
GIL and renders a minute of speech through a typical chain in well under a
second, so there is no job queue.
"""
from __future__ import annotations

import io
import math
import zlib
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

# Hard limits for one render. Long enough for any voice line or a song.
MAX_SOURCE_SECONDS = 600
MAX_STAGES = 24
# How much silence to add after the source so reverb/delay tails are kept.
MAX_TAIL_SECONDS = 8.0
PEAK_BINS = 480


class EffectError(ValueError):
    """A user-facing problem with a chain or the source audio."""


# --------------------------------------------------------------------------
# Parameter + effect specs
# --------------------------------------------------------------------------


def _num(key, label, lo, hi, default, *, unit="", step=None, scale="linear"):
    return {
        "key": key, "label": label, "kind": "number", "min": lo, "max": hi,
        "default": default, "unit": unit,
        "step": step if step is not None else (hi - lo) / 100.0, "scale": scale,
    }


def _enum(key, label, options, default):
    return {"key": key, "label": label, "kind": "enum", "options": options, "default": default}


HZ = "Hz"
DB = "dB"
MS = "ms"
S = "s"

_LADDER_MODES = ["LPF12", "LPF24", "HPF12", "HPF24", "BPF12", "BPF24"]
_RESAMPLE_QUALITIES = ["ZeroOrderHold", "Linear", "CatmullRom", "Lagrange", "WindowedSinc"]
_IRS = ["small_room", "bathroom", "closet", "car", "phone_booth", "hall", "cathedral",
        "plate", "spring", "stairwell"]
_NOISES = ["pink", "white", "brown", "vinyl", "hum50", "hum60", "radio"]

# group → colour family the UI uses for the pedal and its chip.
EFFECTS: dict[str, dict] = {
    # --- EQ and filters -------------------------------------------------
    "highpass": {
        "label": "High-pass", "group": "filter", "plugin": "HighpassFilter",
        "summary": "Removes rumble and body below the cutoff (6 dB/octave). Stack two for a steeper cut.",
        "params": [_num("cutoff_frequency_hz", "Cutoff", 20, 5000, 120, unit=HZ, scale="log", step=1)],
    },
    "lowpass": {
        "label": "Low-pass", "group": "filter", "plugin": "LowpassFilter",
        "summary": "Removes air and sparkle above the cutoff (6 dB/octave).",
        "params": [_num("cutoff_frequency_hz", "Cutoff", 100, 20000, 6000, unit=HZ, scale="log", step=1)],
    },
    "ladder": {
        "label": "Ladder filter", "group": "filter", "plugin": "LadderFilter",
        "summary": "A Moog-style resonant filter: low-, high- or band-pass, 12 or 24 dB/octave.",
        "params": [
            _enum("mode", "Mode", _LADDER_MODES, "LPF24"),
            _num("cutoff_hz", "Cutoff", 20, 20000, 1200, unit=HZ, scale="log", step=1),
            _num("resonance", "Resonance", 0, 1, 0.2, step=0.01),
            _num("drive", "Drive", 1, 10, 1, step=0.1),
        ],
    },
    "low_shelf": {
        "label": "Low shelf", "group": "eq", "plugin": "LowShelfFilter",
        "summary": "Boosts or cuts everything below the corner: warmth, or less boom.",
        "params": [
            _num("cutoff_frequency_hz", "Corner", 20, 2000, 150, unit=HZ, scale="log", step=1),
            _num("gain_db", "Gain", -24, 24, 3, unit=DB, step=0.5),
            _num("q", "Q", 0.1, 4, 0.707, scale="log", step=0.01),
        ],
    },
    "high_shelf": {
        "label": "High shelf", "group": "eq", "plugin": "HighShelfFilter",
        "summary": "Boosts or cuts everything above the corner: air, or less hiss.",
        "params": [
            _num("cutoff_frequency_hz", "Corner", 1000, 20000, 8000, unit=HZ, scale="log", step=1),
            _num("gain_db", "Gain", -24, 24, 3, unit=DB, step=0.5),
            _num("q", "Q", 0.1, 4, 0.707, scale="log", step=0.01),
        ],
    },
    "peak": {
        "label": "Peak EQ", "group": "eq", "plugin": "PeakFilter",
        "summary": "A bell around one frequency: presence at 3–5 kHz, honk at 1 kHz, mud at 250 Hz.",
        "params": [
            _num("cutoff_frequency_hz", "Frequency", 20, 20000, 3000, unit=HZ, scale="log", step=1),
            _num("gain_db", "Gain", -24, 24, 4, unit=DB, step=0.5),
            _num("q", "Q", 0.1, 10, 1, scale="log", step=0.01),
        ],
    },
    # --- dynamics -------------------------------------------------------
    "compressor": {
        "label": "Compressor", "group": "dynamics", "plugin": "Compressor",
        "summary": "Evens out loud and quiet parts. Lower threshold and higher ratio squash harder.",
        "params": [
            _num("threshold_db", "Threshold", -60, 0, -18, unit=DB, step=0.5),
            _num("ratio", "Ratio", 1, 20, 3, scale="log", step=0.1),
            _num("attack_ms", "Attack", 0.1, 100, 5, unit=MS, scale="log", step=0.1),
            _num("release_ms", "Release", 10, 1000, 120, unit=MS, scale="log", step=1),
        ],
    },
    "limiter": {
        "label": "Limiter", "group": "dynamics", "plugin": "Limiter",
        "summary": "A ceiling: nothing gets louder than the threshold. Adds make-up gain.",
        "params": [
            _num("threshold_db", "Threshold", -30, 0, -3, unit=DB, step=0.5),
            _num("release_ms", "Release", 10, 1000, 100, unit=MS, scale="log", step=1),
        ],
    },
    "gate": {
        "label": "Noise gate", "group": "dynamics", "plugin": "NoiseGate",
        "summary": "Silences everything quieter than the threshold: breaths, room tone, hiss between words.",
        "params": [
            _num("threshold_db", "Threshold", -80, 0, -45, unit=DB, step=0.5),
            _num("ratio", "Ratio", 1, 20, 8, scale="log", step=0.1),
            _num("attack_ms", "Attack", 0.1, 100, 1, unit=MS, scale="log", step=0.1),
            _num("release_ms", "Release", 10, 1000, 120, unit=MS, scale="log", step=1),
        ],
    },
    "gain": {
        "label": "Gain", "group": "utility", "plugin": "Gain",
        "summary": "Turns the signal up or down.",
        "params": [_num("gain_db", "Gain", -24, 24, 0, unit=DB, step=0.5)],
    },
    # --- drive ----------------------------------------------------------
    "distortion": {
        "label": "Distortion", "group": "drive", "plugin": "Distortion",
        "summary": "Soft tanh saturation. A little warms, a lot fuzzes.",
        "params": [_num("drive_db", "Drive", 0, 60, 12, unit=DB, step=0.5)],
    },
    "clipping": {
        "label": "Hard clip", "group": "drive", "plugin": "Clipping",
        "summary": "Flat-tops the wave at the threshold: a cheap, blown speaker.",
        "params": [_num("threshold_db", "Threshold", -40, 0, -12, unit=DB, step=0.5)],
    },
    "bitcrush": {
        "label": "Bitcrush", "group": "lofi", "plugin": "Bitcrush",
        "summary": "Fewer bits per sample: grainy, 8-bit, broken.",
        "params": [_num("bit_depth", "Bits", 1, 16, 8, step=0.5)],
    },
    "downsample": {
        "label": "Sample rate", "group": "lofi", "plugin": "Resample",
        "summary": "Drops to a lower sample rate and back. Telephones are 8 kHz; zero-order hold aliases like old samplers.",
        "params": [
            _num("target_sample_rate", "Rate", 1000, 44100, 8000, unit=HZ, scale="log", step=1),
            _enum("quality", "Quality", _RESAMPLE_QUALITIES, "WindowedSinc"),
        ],
    },
    "mp3": {
        "label": "MP3 crush", "group": "lofi", "plugin": "MP3Compressor",
        "summary": "Runs the audio through a real MP3 encoder. 9+ is a bad 2003 stream.",
        "params": [_num("vbr_quality", "Badness", 0, 9.9, 9, step=0.1)],
    },
    "gsm": {
        "label": "GSM codec", "group": "lofi", "plugin": "GSMFullRateCompressor",
        "summary": "The 2G mobile phone codec, for real. Has no knobs.",
        "params": [],
    },
    # --- modulation -----------------------------------------------------
    "chorus": {
        "label": "Chorus", "group": "modulation", "plugin": "Chorus",
        "summary": "A detuned, delayed copy: doubling, shimmer, or (short delay + feedback) a flanger.",
        "params": [
            _num("rate_hz", "Rate", 0.01, 10, 1, unit=HZ, scale="log", step=0.01),
            _num("depth", "Depth", 0, 1, 0.25, step=0.01),
            _num("centre_delay_ms", "Delay", 0.5, 50, 7, unit=MS, scale="log", step=0.1),
            _num("feedback", "Feedback", -0.95, 0.95, 0, step=0.01),
            _num("mix", "Mix", 0, 1, 0.5, step=0.01),
        ],
    },
    "phaser": {
        "label": "Phaser", "group": "modulation", "plugin": "Phaser",
        "summary": "Sweeping notches: the 70s whoosh.",
        "params": [
            _num("rate_hz", "Rate", 0.01, 10, 0.5, unit=HZ, scale="log", step=0.01),
            _num("depth", "Depth", 0, 1, 0.5, step=0.01),
            _num("centre_frequency_hz", "Centre", 100, 5000, 1300, unit=HZ, scale="log", step=1),
            _num("feedback", "Feedback", -0.95, 0.95, 0.3, step=0.01),
            _num("mix", "Mix", 0, 1, 0.5, step=0.01),
        ],
    },
    "tremolo": {
        "label": "Tremolo", "group": "modulation", "plugin": None,
        "summary": "Volume wobbling at a steady rate: amp-style tremolo, or a helicopter at high depth.",
        "params": [
            _num("rate_hz", "Rate", 0.1, 30, 5, unit=HZ, scale="log", step=0.01),
            _num("depth", "Depth", 0, 1, 0.5, step=0.01),
            _enum("shape", "Shape", ["sine", "square", "triangle"], "sine"),
        ],
    },
    "ring_mod": {
        "label": "Ring modulator", "group": "modulation", "plugin": None,
        "summary": "Multiplies the voice by a sine wave. 30–60 Hz is the classic sci-fi robot.",
        "params": [
            _num("frequency_hz", "Carrier", 5, 2000, 40, unit=HZ, scale="log", step=0.1),
            _num("mix", "Mix", 0, 1, 1, step=0.01),
        ],
    },
    # --- space ----------------------------------------------------------
    "reverb": {
        "label": "Reverb", "group": "space", "plugin": "Reverb",
        "summary": "An algorithmic room (Freeverb). Room size is the length of the tail.",
        "params": [
            _num("room_size", "Size", 0, 1, 0.5, step=0.01),
            _num("damping", "Damping", 0, 1, 0.5, step=0.01),
            _num("wet_level", "Wet", 0, 1, 0.33, step=0.01),
            _num("dry_level", "Dry", 0, 1, 0.4, step=0.01),
            _num("width", "Width", 0, 1, 1, step=0.01),
        ],
    },
    "delay": {
        "label": "Delay", "group": "space", "plugin": "Delay",
        "summary": "Echoes. Short is slapback, long with feedback is a canyon.",
        "params": [
            _num("delay_seconds", "Time", 0.01, 2, 0.3, unit=S, scale="log", step=0.005),
            _num("feedback", "Feedback", 0, 0.95, 0.3, step=0.01),
            _num("mix", "Mix", 0, 1, 0.3, step=0.01),
        ],
    },
    "convolution": {
        "label": "Space (IR)", "group": "space", "plugin": "Convolution",
        "summary": "Puts the voice in a real-shaped space from an impulse response.",
        "params": [
            _enum("ir", "Space", _IRS, "small_room"),
            _num("mix", "Mix", 0, 1, 0.35, step=0.01),
        ],
    },
    # --- pitch and time -------------------------------------------------
    "pitch": {
        "label": "Pitch shift", "group": "pitch", "plugin": "PitchShift",
        "summary": "Changes pitch without changing speed (Rubber Band).",
        "params": [_num("semitones", "Semitones", -24, 24, 0, step=0.5)],
    },
    "speed": {
        "label": "Tape speed", "group": "pitch", "plugin": None,
        "summary": "Speeds up or slows down like a tape: pitch and tempo move together.",
        "params": [_num("rate", "Speed", 0.5, 2, 1, unit="×", scale="log", step=0.01)],
    },
    "stretch": {
        "label": "Time stretch", "group": "pitch", "plugin": None,
        "summary": "Slower or faster at the same pitch.",
        "params": [_num("rate", "Speed", 0.5, 2, 1, unit="×", scale="log", step=0.01)],
    },
    "reverse": {
        "label": "Reverse", "group": "pitch", "plugin": None,
        "summary": "Plays it backwards. Reverse, reverb, reverse again = a swell into each word.",
        "params": [],
    },
    # --- texture --------------------------------------------------------
    "noise": {
        "label": "Noise bed", "group": "texture", "plugin": None,
        "summary": "Mixes in hiss, rumble, vinyl crackle, mains hum or radio static.",
        "params": [
            _enum("color", "Kind", _NOISES, "pink"),
            # relative to the voice: 0 dB would be as loud as the speech
            _num("level_db", "Level", -50, 0, -28, unit=DB, step=0.5),
        ],
    },
    "squelch": {
        "label": "Radio squelch", "group": "texture", "plugin": None,
        "summary": "A burst of static and a click when the walkie-talkie key opens and closes.",
        "params": [
            _num("burst_ms", "Burst", 20, 400, 140, unit=MS, step=5),
            # relative to the voice, like the noise bed
            _num("level_db", "Level", -30, 6, -6, unit=DB, step=0.5),
        ],
    },
    "mono": {
        "label": "Mono", "group": "utility", "plugin": None,
        "summary": "Sums to one channel, like any phone or radio.",
        "params": [],
    },
}

GROUPS = ["filter", "eq", "dynamics", "drive", "lofi", "modulation", "space", "pitch", "texture", "utility"]


# --------------------------------------------------------------------------
# Presets
# --------------------------------------------------------------------------


def st(type_, **params):
    return {"type": type_, "params": params}


# Categories, in the order the UI shows them.
CATEGORIES = [
    ("broadcast", "Phones & radio"),
    ("studio", "Voice polish"),
    ("space", "Rooms & echoes"),
    ("character", "Characters"),
    ("lofi", "Lo-fi & texture"),
    ("music", "Music & creative"),
]

PRESETS: list[dict] = [
    # --- phones and radio ------------------------------------------------
    {"slug": "telephone", "name": "Landline telephone", "category": "broadcast",
     "description": "The 300–3400 Hz band of a copper phone line, sampled at 8 kHz with a touch of grit.",
     "tags": ["voice", "phone"],
     "chain": [st("mono"), st("highpass", cutoff_frequency_hz=350), st("highpass", cutoff_frequency_hz=350),
               st("lowpass", cutoff_frequency_hz=3400), st("lowpass", cutoff_frequency_hz=3400),
               st("peak", cutoff_frequency_hz=1800, gain_db=4, q=0.8),
               st("distortion", drive_db=8), st("downsample", target_sample_rate=8000, quality="WindowedSinc"),
               st("compressor", threshold_db=-20, ratio=4, attack_ms=5, release_ms=80)]},
    {"slug": "cell-phone", "name": "Mobile phone (GSM)", "category": "broadcast",
     "description": "A real 2G GSM codec: metallic, smeared, unmistakably a call from 2005.",
     "tags": ["voice", "phone"],
     "chain": [st("mono"), st("highpass", cutoff_frequency_hz=300), st("lowpass", cutoff_frequency_hz=3600),
               st("compressor", threshold_db=-22, ratio=5, attack_ms=3, release_ms=60), st("gsm")]},
    {"slug": "old-time-radio", "name": "Old-time radio", "category": "broadcast",
     "description": "A 1940s wireless set: a narrow, honky band, valve warmth, hiss and mains hum.",
     "tags": ["voice", "radio", "vintage"],
     "chain": [st("mono"), st("highpass", cutoff_frequency_hz=500), st("highpass", cutoff_frequency_hz=500),
               st("lowpass", cutoff_frequency_hz=3200), st("lowpass", cutoff_frequency_hz=3200),
               st("peak", cutoff_frequency_hz=1400, gain_db=6, q=0.9), st("distortion", drive_db=14),
               st("compressor", threshold_db=-24, ratio=6, attack_ms=10, release_ms=150),
               st("convolution", ir="small_room", mix=0.15),
               st("noise", color="radio", level_db=-28), st("noise", color="hum60", level_db=-36)]},
    {"slug": "am-radio", "name": "AM radio", "category": "broadcast",
     "description": "A talk station on medium wave: squashed, 5 kHz wide, a little static.",
     "tags": ["voice", "radio"],
     "chain": [st("mono"), st("highpass", cutoff_frequency_hz=180), st("lowpass", cutoff_frequency_hz=5000),
               st("lowpass", cutoff_frequency_hz=5000),
               st("compressor", threshold_db=-28, ratio=8, attack_ms=2, release_ms=200),
               st("distortion", drive_db=6), st("noise", color="white", level_db=-34)]},
    {"slug": "walkie-talkie", "name": "Walkie-talkie", "category": "broadcast",
     "description": "Push-to-talk: crunchy, band-limited, with a squelch burst at each end.",
     "tags": ["voice", "radio"],
     "chain": [st("mono"), st("highpass", cutoff_frequency_hz=650), st("highpass", cutoff_frequency_hz=650),
               st("lowpass", cutoff_frequency_hz=2800), st("lowpass", cutoff_frequency_hz=2800),
               st("distortion", drive_db=22), st("downsample", target_sample_rate=11025, quality="Linear"),
               st("compressor", threshold_db=-24, ratio=8, attack_ms=1, release_ms=60),
               st("squelch", burst_ms=150, level_db=-4)]},
    {"slug": "intercom", "name": "Drive-thru speaker", "category": "broadcast",
     "description": "A cheap speaker in a metal box: honky, clipped, boxy.",
     "tags": ["voice"],
     "chain": [st("mono"), st("highpass", cutoff_frequency_hz=900), st("highpass", cutoff_frequency_hz=900),
               st("lowpass", cutoff_frequency_hz=3500), st("peak", cutoff_frequency_hz=1600, gain_db=8, q=1.4),
               st("distortion", drive_db=24), st("clipping", threshold_db=-14),
               st("convolution", ir="closet", mix=0.4), st("noise", color="white", level_db=-34)]},
    {"slug": "megaphone", "name": "Megaphone", "category": "broadcast",
     "description": "A bullhorn at a protest: all midrange, driven hard, bouncing off buildings.",
     "tags": ["voice"],
     "chain": [st("mono"), st("highpass", cutoff_frequency_hz=750), st("highpass", cutoff_frequency_hz=750),
               st("lowpass", cutoff_frequency_hz=4500), st("peak", cutoff_frequency_hz=2200, gain_db=10, q=1.2),
               st("distortion", drive_db=30), st("clipping", threshold_db=-10),
               st("delay", delay_seconds=0.18, feedback=0.15, mix=0.12),
               st("reverb", room_size=0.6, damping=0.6, wet_level=0.12, dry_level=0.9, width=1)]},
    {"slug": "police-scanner", "name": "Police scanner", "category": "broadcast",
     "description": "Dispatch over a scanner: narrow, crushed to a low bit rate, under heavy static.",
     "tags": ["voice", "radio"],
     "chain": [st("mono"), st("highpass", cutoff_frequency_hz=500), st("lowpass", cutoff_frequency_hz=2600),
               st("lowpass", cutoff_frequency_hz=2600), st("bitcrush", bit_depth=7),
               st("downsample", target_sample_rate=6000, quality="ZeroOrderHold"),
               st("compressor", threshold_db=-26, ratio=10, attack_ms=1, release_ms=50),
               st("noise", color="radio", level_db=-22), st("squelch", burst_ms=90, level_db=-8)]},
    # --- voice polish -----------------------------------------------------
    {"slug": "podcast", "name": "Podcast ready", "category": "studio",
     "description": "Clean and even: rumble cut, gentle gate, 3:1 compression, a little air, a ceiling.",
     "tags": ["voice", "clean"],
     "chain": [st("highpass", cutoff_frequency_hz=80), st("gate", threshold_db=-50, ratio=4, attack_ms=1, release_ms=150),
               st("peak", cutoff_frequency_hz=250, gain_db=-2, q=1),
               st("compressor", threshold_db=-20, ratio=3, attack_ms=8, release_ms=120),
               st("peak", cutoff_frequency_hz=4000, gain_db=2, q=0.8), st("high_shelf", cutoff_frequency_hz=10000, gain_db=2, q=0.707),
               st("limiter", threshold_db=-2, release_ms=80)]},
    {"slug": "radio-dj", "name": "Radio DJ", "category": "studio",
     "description": "FM breakfast-show voice: big low end, forward presence, compressed hard and loud.",
     "tags": ["voice", "broadcast"],
     "chain": [st("highpass", cutoff_frequency_hz=70), st("low_shelf", cutoff_frequency_hz=130, gain_db=5, q=0.8),
               st("peak", cutoff_frequency_hz=350, gain_db=-3, q=1.2), st("peak", cutoff_frequency_hz=3500, gain_db=4, q=0.9),
               st("high_shelf", cutoff_frequency_hz=11000, gain_db=4, q=0.707),
               st("compressor", threshold_db=-26, ratio=6, attack_ms=3, release_ms=90),
               st("limiter", threshold_db=-4, release_ms=60)]},
    {"slug": "warm-close", "name": "Warm and close", "category": "studio",
     "description": "Proximity warmth and a softer top: an intimate, late-night read.",
     "tags": ["voice", "calm"],
     "chain": [st("highpass", cutoff_frequency_hz=60), st("low_shelf", cutoff_frequency_hz=180, gain_db=4, q=0.7),
               st("high_shelf", cutoff_frequency_hz=7000, gain_db=-3, q=0.7),
               st("compressor", threshold_db=-22, ratio=2.5, attack_ms=15, release_ms=200),
               st("distortion", drive_db=3)]},
    {"slug": "crisp", "name": "Crisp and present", "category": "studio",
     "description": "Cuts the mud and lifts 4 kHz and the air band so speech cuts through.",
     "tags": ["voice", "clean"],
     "chain": [st("highpass", cutoff_frequency_hz=100), st("peak", cutoff_frequency_hz=300, gain_db=-3, q=1),
               st("peak", cutoff_frequency_hz=4500, gain_db=5, q=0.9), st("high_shelf", cutoff_frequency_hz=12000, gain_db=4, q=0.707),
               st("compressor", threshold_db=-18, ratio=2.5, attack_ms=10, release_ms=120)]},
    {"slug": "trailer-voice", "name": "Movie trailer", "category": "studio",
     "description": "\"In a world…\" — pitched down a little, huge low end, squashed, in a big hall.",
     "tags": ["voice", "epic"],
     "chain": [st("pitch", semitones=-3), st("low_shelf", cutoff_frequency_hz=120, gain_db=7, q=0.8),
               st("peak", cutoff_frequency_hz=3000, gain_db=3, q=1),
               st("compressor", threshold_db=-28, ratio=8, attack_ms=5, release_ms=150), st("distortion", drive_db=5),
               st("reverb", room_size=0.85, damping=0.5, wet_level=0.18, dry_level=0.85, width=1),
               st("limiter", threshold_db=-3, release_ms=100)]},
    {"slug": "de-ess-soft", "name": "Soft and smooth", "category": "studio",
     "description": "Tames harsh S sounds and brightness for a gentle, sleepy voice.",
     "tags": ["voice", "calm"],
     "chain": [st("peak", cutoff_frequency_hz=6500, gain_db=-6, q=2), st("high_shelf", cutoff_frequency_hz=9000, gain_db=-4, q=0.7),
               st("low_shelf", cutoff_frequency_hz=200, gain_db=2, q=0.7),
               st("compressor", threshold_db=-24, ratio=2, attack_ms=20, release_ms=250),
               st("reverb", room_size=0.3, damping=0.7, wet_level=0.08, dry_level=0.95, width=0.8)]},
    # --- rooms and echoes -------------------------------------------------
    {"slug": "small-room", "name": "Small room", "category": "space",
     "description": "A carpeted office: a short, natural reflection that takes the dryness off.",
     "tags": ["voice", "reverb"],
     "chain": [st("convolution", ir="small_room", mix=0.3)]},
    {"slug": "bathroom", "name": "Bathroom", "category": "space",
     "description": "Tiles everywhere: bright, ringy, under a second of decay.",
     "tags": ["voice", "reverb"],
     "chain": [st("convolution", ir="bathroom", mix=0.45)]},
    {"slug": "stairwell", "name": "Concrete stairwell", "category": "space",
     "description": "Hard walls and a fluttering, metallic tail.",
     "tags": ["voice", "reverb"],
     "chain": [st("convolution", ir="stairwell", mix=0.45)]},
    {"slug": "concert-hall", "name": "Concert hall", "category": "space",
     "description": "A large, warm hall with a two-second tail.",
     "tags": ["voice", "music", "reverb"],
     "chain": [st("convolution", ir="hall", mix=0.35), st("high_shelf", cutoff_frequency_hz=9000, gain_db=-1.5, q=0.7)]},
    {"slug": "cathedral", "name": "Cathedral", "category": "space",
     "description": "Stone and five seconds of decay. Speak slowly.",
     "tags": ["voice", "reverb", "epic"],
     "chain": [st("convolution", ir="cathedral", mix=0.45), st("reverb", room_size=0.95, damping=0.6, wet_level=0.12, dry_level=1, width=1)]},
    {"slug": "subtle-echo", "name": "A little echo", "category": "space",
     "description": "One quiet repeat and a touch of room, so a dry voice sits somewhere.",
     "tags": ["voice", "echo"],
     "chain": [st("delay", delay_seconds=0.14, feedback=0.15, mix=0.14),
               st("reverb", room_size=0.35, damping=0.6, wet_level=0.12, dry_level=0.9, width=0.9)]},
    {"slug": "slapback", "name": "Slapback", "category": "space",
     "description": "The single 90 ms bounce of 50s rockabilly records.",
     "tags": ["voice", "music", "echo"],
     "chain": [st("delay", delay_seconds=0.09, feedback=0, mix=0.35)]},
    {"slug": "canyon", "name": "Canyon echo", "category": "space",
     "description": "Hello… hello… hello. Long repeats that fade into the distance.",
     "tags": ["voice", "echo"],
     "chain": [st("delay", delay_seconds=0.55, feedback=0.45, mix=0.38), st("lowpass", cutoff_frequency_hz=7000),
               st("reverb", room_size=0.7, damping=0.6, wet_level=0.18, dry_level=0.9, width=1)]},
    {"slug": "stadium", "name": "Stadium PA", "category": "space",
     "description": "An announcer in a stadium: horn-speaker band, late echoes off the far stand.",
     "tags": ["voice", "echo"],
     "chain": [st("highpass", cutoff_frequency_hz=250), st("lowpass", cutoff_frequency_hz=6500),
               st("peak", cutoff_frequency_hz=2000, gain_db=4, q=1),
               st("compressor", threshold_db=-22, ratio=5, attack_ms=5, release_ms=100),
               st("delay", delay_seconds=0.32, feedback=0.3, mix=0.25),
               st("reverb", room_size=0.92, damping=0.4, wet_level=0.28, dry_level=0.8, width=1)]},
    {"slug": "next-room", "name": "Through the wall", "category": "space",
     "description": "Someone talking in the next room: muffled, quiet and roomy.",
     "tags": ["voice"],
     "chain": [st("lowpass", cutoff_frequency_hz=700), st("lowpass", cutoff_frequency_hz=700),
               st("convolution", ir="small_room", mix=0.5), st("gain", gain_db=-10)],
     "match_loudness": False},
    {"slug": "underwater", "name": "Underwater", "category": "space",
     "description": "Muffled and wobbling, as if your head were under the bath water.",
     "tags": ["voice", "creative"],
     "chain": [st("ladder", mode="LPF24", cutoff_hz=550, resonance=0.35, drive=1.2),
               st("chorus", rate_hz=0.6, depth=0.7, centre_delay_ms=12, feedback=0.2, mix=0.6),
               st("reverb", room_size=0.6, damping=0.9, wet_level=0.35, dry_level=0.6, width=1)]},
    {"slug": "spring-reverb", "name": "Spring reverb", "category": "space",
     "description": "The boingy tank in a guitar amp or a dub mixing desk.",
     "tags": ["music", "voice", "reverb", "vintage"],
     "chain": [st("convolution", ir="spring", mix=0.35)]},
    {"slug": "plate-reverb", "name": "Plate reverb", "category": "space",
     "description": "The dense, bright studio plate on every 70s vocal.",
     "tags": ["music", "voice", "reverb"],
     "chain": [st("highpass", cutoff_frequency_hz=90), st("convolution", ir="plate", mix=0.3)]},
    {"slug": "reverse-reverb", "name": "Reverse reverb", "category": "space",
     "description": "Each word is approached by its own echo, swelling in before it is spoken.",
     "tags": ["voice", "creative", "horror"],
     "chain": [st("reverse"), st("reverb", room_size=0.9, damping=0.4, wet_level=0.55, dry_level=0.7, width=1),
               st("reverse")]},
    # --- characters -------------------------------------------------------
    {"slug": "chipmunk", "name": "Chipmunk", "category": "character",
     "description": "Seven semitones up, same speed.",
     "tags": ["voice", "fun"],
     "chain": [st("pitch", semitones=7), st("high_shelf", cutoff_frequency_hz=6000, gain_db=-2, q=0.7)]},
    {"slug": "giant", "name": "Giant", "category": "character",
     "description": "An octave-ish down with a boom: Fee-fi-fo-fum.",
     "tags": ["voice", "fun"],
     "chain": [st("pitch", semitones=-8), st("low_shelf", cutoff_frequency_hz=150, gain_db=4, q=0.7),
               st("convolution", ir="hall", mix=0.2)]},
    {"slug": "demon", "name": "Demon", "category": "character",
     "description": "A full octave down, distorted, in a dark cave.",
     "tags": ["voice", "horror"],
     "chain": [st("pitch", semitones=-12), st("distortion", drive_db=14), st("lowpass", cutoff_frequency_hz=4000),
               st("reverb", room_size=0.8, damping=0.8, wet_level=0.3, dry_level=0.8, width=1)]},
    {"slug": "robot", "name": "Robot", "category": "character",
     "description": "A ring-modulated, bit-crushed machine voice.",
     "tags": ["voice", "sci-fi"],
     "chain": [st("ring_mod", frequency_hz=55, mix=0.85), st("bitcrush", bit_depth=9),
               st("chorus", rate_hz=0.1, depth=0.1, centre_delay_ms=3, feedback=0.6, mix=0.4),
               st("compressor", threshold_db=-18, ratio=4, attack_ms=2, release_ms=60)]},
    {"slug": "dalek", "name": "Sci-fi villain", "category": "character",
     "description": "The 30 Hz ring modulator behind a century of TV aliens.",
     "tags": ["voice", "sci-fi"],
     "chain": [st("highpass", cutoff_frequency_hz=200), st("ring_mod", frequency_hz=30, mix=1),
               st("distortion", drive_db=10), st("compressor", threshold_db=-20, ratio=6, attack_ms=1, release_ms=40)]},
    {"slug": "alien", "name": "Alien transmission", "category": "character",
     "description": "Pitched up, phased and modulated, coming in from far away.",
     "tags": ["voice", "sci-fi"],
     "chain": [st("pitch", semitones=4), st("ring_mod", frequency_hz=420, mix=0.35),
               st("phaser", rate_hz=0.8, depth=0.9, centre_frequency_hz=1200, feedback=0.6, mix=0.6),
               st("delay", delay_seconds=0.2, feedback=0.35, mix=0.2)]},
    {"slug": "ghost", "name": "Ghost", "category": "character",
     "description": "A breathy, wavering voice that arrives before itself.",
     "tags": ["voice", "horror"],
     "chain": [st("pitch", semitones=-2), st("chorus", rate_hz=0.3, depth=0.6, centre_delay_ms=15, feedback=0.3, mix=0.5),
               st("reverse"), st("reverb", room_size=0.9, damping=0.5, wet_level=0.6, dry_level=0.5, width=1), st("reverse"),
               st("lowpass", cutoff_frequency_hz=6000), st("noise", color="pink", level_db=-36)]},
    {"slug": "cartoon", "name": "Cartoon speed-up", "category": "character",
     "description": "Played fast like a sped-up tape: higher and quicker.",
     "tags": ["voice", "fun"],
     "chain": [st("speed", rate=1.35)]},
    {"slug": "slow-mo", "name": "Slow motion", "category": "character",
     "description": "Played slow like a tape winding down: deep and dragging.",
     "tags": ["voice", "fun"],
     "chain": [st("speed", rate=0.7), st("reverb", room_size=0.5, damping=0.6, wet_level=0.12, dry_level=0.9, width=1)]},
    {"slug": "helicopter", "name": "Helicopter", "category": "character",
     "description": "Square-wave tremolo chopping the voice, like talking through rotor blades.",
     "tags": ["voice", "fun"],
     "chain": [st("tremolo", rate_hz=14, depth=0.9, shape="square"), st("highpass", cutoff_frequency_hz=200)]},
    # --- lo-fi and texture --------------------------------------------------
    {"slug": "lofi", "name": "Lo-fi", "category": "lofi",
     "description": "Fewer bits, lower rate, a darker top and vinyl underneath.",
     "tags": ["music", "voice", "lofi"],
     "chain": [st("bitcrush", bit_depth=10), st("downsample", target_sample_rate=12000, quality="Linear"),
               st("lowpass", cutoff_frequency_hz=5000), st("low_shelf", cutoff_frequency_hz=150, gain_db=2, q=0.7),
               st("noise", color="vinyl", level_db=-28)]},
    {"slug": "vinyl", "name": "Vinyl record", "category": "lofi",
     "description": "Crackle, surface rumble and a slightly dull top, like a well-loved LP.",
     "tags": ["music", "voice", "vintage"],
     "chain": [st("highpass", cutoff_frequency_hz=50), st("lowpass", cutoff_frequency_hz=9000),
               st("tremolo", rate_hz=0.55, depth=0.04, shape="sine"), st("noise", color="vinyl", level_db=-26)]},
    {"slug": "cassette", "name": "Cassette tape", "category": "lofi",
     "description": "Tape hiss, saturation and a little wow and flutter.",
     "tags": ["music", "voice", "vintage"],
     "chain": [st("distortion", drive_db=7), st("lowpass", cutoff_frequency_hz=10000), st("highpass", cutoff_frequency_hz=40),
               st("chorus", rate_hz=0.8, depth=0.05, centre_delay_ms=4, feedback=0, mix=0.5),
               st("noise", color="white", level_db=-34)]},
    {"slug": "8-bit", "name": "8-bit", "category": "lofi",
     "description": "4-bit samples at 8 kHz with no smoothing: a game console from 1987.",
     "tags": ["music", "voice", "fun"],
     "chain": [st("bitcrush", bit_depth=4), st("downsample", target_sample_rate=8000, quality="ZeroOrderHold")]},
    {"slug": "bad-stream", "name": "Bad internet stream", "category": "lofi",
     "description": "The worst MP3 encoder setting at 16 kHz: swirly, watery artefacts.",
     "tags": ["music", "voice"],
     "chain": [st("downsample", target_sample_rate=16000, quality="WindowedSinc"), st("mp3", vbr_quality=9.8)]},
    {"slug": "broken-speaker", "name": "Blown speaker", "category": "lofi",
     "description": "A tiny, torn speaker cone: no bass, no top, all fizz.",
     "tags": ["voice"],
     "chain": [st("highpass", cutoff_frequency_hz=1100), st("lowpass", cutoff_frequency_hz=3200),
               st("distortion", drive_db=38), st("clipping", threshold_db=-18), st("gain", gain_db=-6)]},
    {"slug": "fuzz", "name": "Fuzz", "category": "lofi",
     "description": "Driven to square waves, with the fizz filtered off.",
     "tags": ["music", "voice"],
     "chain": [st("distortion", drive_db=42), st("lowpass", cutoff_frequency_hz=5000), st("gain", gain_db=-12)]},
    {"slug": "warm-drive", "name": "Warm overdrive", "category": "lofi",
     "description": "Gentle valve-style saturation that thickens without crunching.",
     "tags": ["music", "voice"],
     "chain": [st("low_shelf", cutoff_frequency_hz=200, gain_db=2, q=0.7), st("distortion", drive_db=14),
               st("high_shelf", cutoff_frequency_hz=8000, gain_db=-4, q=0.7), st("gain", gain_db=-6)]},
    # --- music and creative -----------------------------------------------
    {"slug": "slowed-reverb", "name": "Slowed + reverb", "category": "music",
     "description": "The internet edit: 85% speed and a big, washy hall.",
     "tags": ["music"],
     "chain": [st("speed", rate=0.85), st("reverb", room_size=0.88, damping=0.5, wet_level=0.35, dry_level=0.75, width=1)]},
    {"slug": "nightcore", "name": "Nightcore", "category": "music",
     "description": "Sped up to 125%: higher, faster, brighter.",
     "tags": ["music"],
     "chain": [st("speed", rate=1.25), st("high_shelf", cutoff_frequency_hz=8000, gain_db=2, q=0.7)]},
    {"slug": "doubler", "name": "Vocal doubler", "category": "music",
     "description": "A second, slightly detuned take behind the first for a thicker voice.",
     "tags": ["voice", "music"],
     "chain": [st("chorus", rate_hz=0.4, depth=0.15, centre_delay_ms=22, feedback=0, mix=0.4)]},
    {"slug": "jet-flanger", "name": "Jet flanger", "category": "music",
     "description": "A short, fed-back chorus sweeping like a jet overhead.",
     "tags": ["music", "voice"],
     "chain": [st("chorus", rate_hz=0.25, depth=0.9, centre_delay_ms=2, feedback=0.75, mix=0.5)]},
    {"slug": "phaser-70s", "name": "70s phaser", "category": "music",
     "description": "A slow, deep phase sweep.",
     "tags": ["music", "voice"],
     "chain": [st("phaser", rate_hz=0.35, depth=0.8, centre_frequency_hz=900, feedback=0.5, mix=0.55)]},
    {"slug": "amp-tremolo", "name": "Amp tremolo", "category": "music",
     "description": "The pulsing volume of a vintage guitar amp.",
     "tags": ["music"],
     "chain": [st("tremolo", rate_hz=5.5, depth=0.55, shape="sine")]},
    {"slug": "filter-sweep", "name": "Resonant filter", "category": "music",
     "description": "A dark, resonant 24 dB low-pass like an analog synth.",
     "tags": ["music"],
     "chain": [st("ladder", mode="LPF24", cutoff_hz=900, resonance=0.65, drive=2)]},
    {"slug": "dream", "name": "Dreamy", "category": "music",
     "description": "Chorus, long echoes and a cloud of reverb, for intros and memories.",
     "tags": ["voice", "music", "calm"],
     "chain": [st("chorus", rate_hz=0.5, depth=0.35, centre_delay_ms=9, feedback=0.1, mix=0.4),
               st("delay", delay_seconds=0.42, feedback=0.4, mix=0.25),
               st("reverb", room_size=0.95, damping=0.3, wet_level=0.4, dry_level=0.7, width=1),
               st("high_shelf", cutoff_frequency_hz=7000, gain_db=-2, q=0.7)]},
]

for _p in PRESETS:
    # Loudness matching makes A/B honest (louder always sounds "better"), but a
    # preset whose point is being quiet opts out.
    _p.setdefault("match_loudness", True)

PRESETS_BY_SLUG = {p["slug"]: p for p in PRESETS}


def catalog() -> dict:
    """Everything the UI needs to draw the effect library and the pedalboard."""
    return {
        "effects": [{"type": k, **{kk: vv for kk, vv in v.items() if kk != "plugin"},
                     "engine": f"pedalboard.{v['plugin']}" if v["plugin"] else "numpy"}
                    for k, v in EFFECTS.items()],
        "groups": GROUPS,
        "categories": [{"key": k, "label": label} for k, label in CATEGORIES],
        "presets": PRESETS,
        "limits": {"max_source_seconds": MAX_SOURCE_SECONDS, "max_stages": MAX_STAGES},
    }


# --------------------------------------------------------------------------
# Chain validation
# --------------------------------------------------------------------------


def normalize_chain(chain) -> list[dict]:
    """Validate a client-supplied chain and fill every parameter, clamped to
    its range. Unknown stage types and parameters are errors, not ignored."""
    if not isinstance(chain, list) or not chain:
        raise EffectError("`chain` must be a non-empty list of stages.")
    if len(chain) > MAX_STAGES:
        raise EffectError(f"A chain has at most {MAX_STAGES} stages.")
    out = []
    for i, stage in enumerate(chain):
        if not isinstance(stage, dict):
            raise EffectError(f"Stage {i + 1} must be an object.")
        t = stage.get("type")
        spec = EFFECTS.get(t)
        if spec is None:
            raise EffectError(f"Stage {i + 1}: unknown effect type {t!r}.")
        given = stage.get("params") or {}
        if not isinstance(given, dict):
            raise EffectError(f"Stage {i + 1}: `params` must be an object.")
        known = {p["key"] for p in spec["params"]}
        extra = set(given) - known
        if extra:
            raise EffectError(f"Stage {i + 1} ({t}): unknown parameter(s) {sorted(extra)}.")
        params = {}
        for p in spec["params"]:
            v = given.get(p["key"], p["default"])
            if p["kind"] == "enum":
                if v not in p["options"]:
                    raise EffectError(f"Stage {i + 1} ({t}): {p['key']} must be one of {p['options']}.")
                params[p["key"]] = v
            else:
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    raise EffectError(f"Stage {i + 1} ({t}): {p['key']} must be a number.")
                if not math.isfinite(v):
                    raise EffectError(f"Stage {i + 1} ({t}): {p['key']} must be finite.")
                params[p["key"]] = min(max(v, p["min"]), p["max"])
        out.append({"type": t, "params": params, "bypass": bool(stage.get("bypass", False))})
    return out


def resolve_chain(preset: str | None, chain) -> list[dict]:
    """A chain from an explicit list, or a preset's chain when none is given."""
    if chain:
        return normalize_chain(chain)
    if preset:
        p = PRESETS_BY_SLUG.get(preset)
        if p is None:
            raise EffectError(f"Unknown preset {preset!r}.")
        return normalize_chain(p["chain"])
    raise EffectError("Give a `preset` or a `chain`.")


# --------------------------------------------------------------------------
# Decoding / encoding
# --------------------------------------------------------------------------


def decode(data: bytes) -> tuple[np.ndarray, float]:
    """Encoded bytes → float32 (channels, samples) and sample rate. Tries
    pedalboard's own reader (wav/flac/mp3/ogg/aiff), then ffmpeg for
    everything else (webm/opus from a browser mic, m4a)."""
    from pedalboard.io import AudioFile

    def _read(b):
        with AudioFile(io.BytesIO(b)) as f:
            if f.duration > MAX_SOURCE_SECONDS:
                raise EffectError(f"Audio is longer than {MAX_SOURCE_SECONDS // 60} minutes.")
            return f.read(f.frames), float(f.samplerate)

    try:
        audio, sr = _read(data)
    except EffectError:
        raise
    except Exception:
        from .openai_views import _ffmpeg_to_wav

        wav = _ffmpeg_to_wav(data)
        if not wav:
            raise EffectError("Could not decode the audio file.")
        audio, sr = _read(wav)
    if audio.size == 0:
        raise EffectError("The audio file is empty.")
    if audio.shape[0] > 2:  # surround → stereo, keeps the maths simple
        audio = audio[:2]
    return np.ascontiguousarray(audio, dtype=np.float32), sr


_MP3_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)


def encode(audio: np.ndarray, sr: float, fmt: str = "mp3") -> tuple[bytes, str]:
    """float32 (channels, samples) → encoded bytes and a content type."""
    from pedalboard.io import AudioFile

    sr_i = int(round(sr))
    if fmt == "mp3" and sr_i not in _MP3_RATES:
        audio, sr_i = _resample(audio, sr, 44100), 44100
    buf = io.BytesIO()
    kwargs = {"quality": "V2"} if fmt == "mp3" else {}
    with AudioFile(buf, "w", samplerate=sr_i, num_channels=audio.shape[0], format=fmt, **kwargs) as f:
        f.write(audio)
    ct = {"mp3": "audio/mpeg", "wav": "audio/wav", "flac": "audio/flac", "ogg": "audio/ogg"}[fmt]
    return buf.getvalue(), ct


def _resample(audio: np.ndarray, sr_from: float, sr_to: float) -> np.ndarray:
    n_out = int(round(audio.shape[1] * sr_to / sr_from))
    x_old = np.linspace(0, 1, audio.shape[1], endpoint=False)
    x_new = np.linspace(0, 1, n_out, endpoint=False)
    return np.stack([np.interp(x_new, x_old, ch) for ch in audio]).astype(np.float32)


# --------------------------------------------------------------------------
# Numpy stages
# --------------------------------------------------------------------------


def _rng(seed: int) -> np.random.Generator:
    return np.random.default_rng(seed)


def _colored_noise(n: int, color: str, sr: float, seed: int = 7) -> np.ndarray:
    rng = _rng(seed)
    white = rng.standard_normal(n).astype(np.float32)
    if color == "white":
        return white
    spec = np.fft.rfft(white)
    f = np.fft.rfftfreq(n, 1 / sr)
    f[0] = f[1] if len(f) > 1 else 1
    shaped = spec / (np.sqrt(f) if color == "pink" else f)
    out = np.fft.irfft(shaped, n).astype(np.float32)
    return out / (np.std(out) + 1e-9)


def _noise_bed(n: int, sr: float, color: str) -> np.ndarray:
    """Unit-RMS noise of the given kind."""
    t = np.arange(n) / sr
    if color in ("hum50", "hum60"):
        f0 = 50.0 if color == "hum50" else 60.0
        x = sum(a * np.sin(2 * np.pi * f0 * k * t) for k, a in ((1, 1.0), (2, 0.5), (3, 0.35), (5, 0.15)))
        x = x.astype(np.float32)
    elif color == "vinyl":
        rng = _rng(11)
        rumble = _colored_noise(n, "brown", sr, seed=12) * 0.6
        hiss = _colored_noise(n, "pink", sr, seed=13) * 0.25
        clicks = np.zeros(n, dtype=np.float32)
        count = max(1, int(n / sr * 9))
        pos = rng.integers(0, n, count)
        amp = rng.uniform(1.5, 8.0, count) * rng.choice([-1, 1], count)
        clicks[pos] = amp
        # each click a tiny decaying burst
        k = np.exp(-np.arange(int(sr * 0.002)) / (sr * 0.0004)).astype(np.float32)
        clicks = np.convolve(clicks, k, mode="same")
        x = rumble + hiss + clicks
    elif color == "radio":
        rng = _rng(21)
        hiss = _colored_noise(n, "white", sr, seed=22)
        # static that swells and fades a few times a second
        env = np.interp(np.arange(n), np.linspace(0, n, max(2, int(n / sr * 3))),
                        rng.uniform(0.4, 1.3, max(2, int(n / sr * 3))))
        crackle = (rng.random(n) < 0.0008) * rng.uniform(-4, 4, n)
        x = (hiss * env + crackle).astype(np.float32)
    else:
        x = _colored_noise(n, color, sr)
    return (x / (np.sqrt(np.mean(x ** 2)) + 1e-9)).astype(np.float32)


def _db(v):
    return 10 ** (v / 20.0)


def _ref_level(audio) -> float:
    """Noise is set relative to the voice (its RMS while speaking), not to
    full scale, so a quiet clip and a loud one get the same amount of hiss."""
    r = _active_rms(audio)
    return r if r > 1e-5 else 0.1


def _stage_noise(audio, sr, color, level_db):
    bed = _noise_bed(audio.shape[1], sr, color) * _db(level_db) * _ref_level(audio)
    return audio + bed[None, :], sr


def _stage_squelch(audio, sr, burst_ms, level_db):
    n = int(sr * burst_ms / 1000)
    burst = _colored_noise(n, "white", sr, seed=31) * _db(level_db) * _ref_level(audio)
    env = np.ones(n, dtype=np.float32)
    fade = max(1, int(n * 0.15))
    env[-fade:] = np.linspace(1, 0, fade)
    click = np.zeros(int(sr * 0.004), dtype=np.float32)
    click[0] = _db(level_db + 6)
    head = np.concatenate([burst * env, np.zeros(int(sr * 0.05), dtype=np.float32)])
    tail = np.concatenate([np.zeros(int(sr * 0.08), dtype=np.float32), click, burst[::-1] * env[::-1] * 0.8])
    ch = audio.shape[0]
    return np.concatenate([np.tile(head, (ch, 1)), audio, np.tile(tail, (ch, 1))], axis=1), sr


def _stage_tremolo(audio, sr, rate_hz, depth, shape):
    t = np.arange(audio.shape[1]) / sr
    phase = 2 * np.pi * rate_hz * t
    if shape == "square":
        lfo = np.sign(np.sin(phase))
        # soften the edges a touch so it doesn't click
        k = max(1, int(sr * 0.003))
        lfo = np.convolve(lfo, np.ones(k) / k, mode="same")
    elif shape == "triangle":
        lfo = 2 * np.abs(2 * ((rate_hz * t) % 1) - 1) - 1
    else:
        lfo = np.sin(phase)
    gain = 1 - depth * (0.5 + 0.5 * lfo)
    return (audio * gain[None, :].astype(np.float32)), sr


def _stage_ring_mod(audio, sr, frequency_hz, mix):
    t = np.arange(audio.shape[1]) / sr
    carrier = np.sin(2 * np.pi * frequency_hz * t).astype(np.float32)
    return audio * (1 - mix) + audio * carrier[None, :] * mix, sr


def _stage_speed(audio, sr, rate):
    # Tape speed: read the same samples faster → shorter + higher.
    if abs(rate - 1) < 1e-3:
        return audio, sr
    n_out = max(1, int(audio.shape[1] / rate))
    x_old = np.arange(audio.shape[1])
    x_new = np.linspace(0, audio.shape[1] - 1, n_out)
    return np.stack([np.interp(x_new, x_old, c) for c in audio]).astype(np.float32), sr


def _stage_stretch(audio, sr, rate):
    if abs(rate - 1) < 1e-3:
        return audio, sr
    from pedalboard import time_stretch

    return time_stretch(audio, sr, stretch_factor=rate, high_quality=True).astype(np.float32), sr


def _stage_reverse(audio, sr):
    return np.ascontiguousarray(audio[:, ::-1]), sr


def _stage_mono(audio, sr):
    return audio.mean(axis=0, keepdims=True).astype(np.float32), sr


NUMPY_STAGES = {
    "noise": _stage_noise, "squelch": _stage_squelch, "tremolo": _stage_tremolo,
    "ring_mod": _stage_ring_mod, "speed": _stage_speed, "stretch": _stage_stretch,
    "reverse": _stage_reverse, "mono": _stage_mono,
}


# --------------------------------------------------------------------------
# Impulse responses, generated in code
# --------------------------------------------------------------------------

# name → (rt60 seconds, pre-delay ms, lowpass Hz on the tail, early reflections ms, extra)
_IR_SHAPES = {
    "small_room": (0.35, 2, 7000, (5, 9, 13, 21), None),
    "bathroom": (0.9, 1, 12000, (3, 5, 8, 11, 14), None),
    "closet": (0.12, 0, 5000, (1.5, 3, 4.5), None),
    "car": (0.08, 0, 4000, (1.2, 2.5, 3.1), None),
    "phone_booth": (0.2, 0, 6000, (1.5, 2.2, 3.7, 5.0), None),
    "hall": (2.2, 18, 6000, (15, 23, 31, 42, 57), None),
    "cathedral": (5.0, 40, 4000, (30, 47, 62, 85, 110), None),
    "plate": (1.8, 0, 14000, (), None),
    "stairwell": (1.6, 4, 9000, (6, 12, 18, 24, 30, 36, 42), "flutter"),
    "spring": (1.6, 6, 5000, (), "spring"),
}


@lru_cache(maxsize=64)
def impulse_response(name: str, sr: int) -> np.ndarray:
    rt60, pre_ms, lp_hz, early, extra = _IR_SHAPES[name]
    n = int(sr * min(rt60 * 1.2, 6.0)) + int(sr * pre_ms / 1000) + 1
    rng = _rng(zlib.crc32(name.encode()))
    t = np.arange(n) / sr
    tail = rng.standard_normal(n) * np.exp(-6.91 * t / rt60)
    # darker as it decays: blend a lowpassed copy in over time
    from pedalboard import LowpassFilter, Pedalboard

    lp = Pedalboard([LowpassFilter(lp_hz), LowpassFilter(lp_hz)])(
        tail.astype(np.float32)[None, :], float(sr))[0].astype(np.float64)
    mix = np.clip(t / max(rt60 * 0.5, 1e-3), 0, 1)
    tail = tail * (1 - mix) + lp * mix * 2.5
    if extra == "flutter":
        period = int(sr * 0.006)
        comb = np.zeros(n)
        comb[::period] = 1.0
        tail = tail * 0.6 + np.convolve(comb, tail[: period * 4], mode="full")[:n] * 0.08
    elif extra == "spring":
        # springs ring: a chirpy, metallic resonance repeated every ~40 ms
        chirp = np.sin(2 * np.pi * (800 * t + 2500 * t ** 2)) * np.exp(-t / 0.05)
        taps = np.zeros(n)
        for k in range(30):
            pos = int(sr * 0.038 * k)
            if pos < n:
                taps[pos] = 0.75 ** k
        tail = tail * 0.35 + np.convolve(taps, chirp[: int(sr * 0.12)], mode="full")[:n]
    pre = int(sr * pre_ms / 1000)
    ir = np.zeros(n)
    ir[0] = 1.0
    if pre:
        tail = np.concatenate([np.zeros(pre), tail[:-pre]])
    for k, ms in enumerate(early):
        p = int(sr * ms / 1000)
        if p < n:
            ir[p] += 0.6 * (0.8 ** k) * (1 if k % 2 == 0 else -1)
    ir = ir * 0.5 + tail * 0.5
    ir[0] = 1.0
    ir = ir / (np.sqrt(np.sum(ir ** 2)) + 1e-9)
    return ir.astype(np.float32)


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def _plugin(stage: dict, sr: float):
    import pedalboard as pb

    spec = EFFECTS[stage["type"]]
    p = dict(stage["params"])
    cls = getattr(pb, spec["plugin"])
    if stage["type"] == "ladder":
        p["mode"] = getattr(pb.LadderFilter.Mode, p["mode"])
    if stage["type"] == "downsample":
        p["quality"] = getattr(pb.Resample.Quality, p["quality"])
    if stage["type"] == "convolution":
        ir = impulse_response(p.pop("ir"), int(round(sr)))
        return cls(ir, mix=p["mix"], sample_rate=float(int(round(sr))))
    if stage["type"] == "mp3":
        p["vbr_quality"] = min(p["vbr_quality"], 9.99)
    return cls(**p)


def tail_seconds(chain: list[dict]) -> float:
    """How long the chain rings on after the input stops."""
    tail = 0.0
    for s in chain:
        if s["bypass"]:
            continue
        p = s["params"]
        if s["type"] == "reverb":
            tail = max(tail, 0.4 + 4.0 * p["room_size"] ** 2)
        elif s["type"] == "delay":
            fb = max(p["feedback"], 0.05)
            repeats = math.log(0.001) / math.log(fb) if fb < 1 else 20
            tail = max(tail, p["delay_seconds"] * min(repeats, 20) + 0.1)
        elif s["type"] == "convolution":
            tail = max(tail, _IR_SHAPES[p["ir"]][0] * 1.2)
        elif s["type"] == "chorus":
            tail = max(tail, 0.1)
    return min(tail, MAX_TAIL_SECONDS)


def _trim_silence(audio: np.ndarray, sr: float, keep_samples: int, front_pad: int = 0) -> np.ndarray:
    """Drop padding that stayed silent: at the end (keeping at least the
    source length) and, for reversed chains, up to ``front_pad`` at the start."""
    env = np.max(np.abs(audio), axis=0)
    loud = np.nonzero(env > 10 ** (-66 / 20))[0]
    start = 0
    if front_pad and loud.size:
        start = max(0, min(front_pad, loud[0] - int(sr * 0.02)))
    min_end = start + keep_samples + max(0, front_pad - start)
    end = max(min_end, (loud[-1] + int(sr * 0.05)) if loud.size else min_end)
    out = audio[:, start: min(end, audio.shape[1])]
    fade = min(int(sr * 0.02), out.shape[1])
    if fade and out.shape[1] > keep_samples:
        out[:, -fade:] *= np.linspace(1, 0, fade, dtype=np.float32)[None, :]
    return out


def _active_rms(audio: np.ndarray) -> float:
    """RMS over the parts that aren't silence, so pauses don't skew loudness."""
    mono = audio.mean(axis=0)
    block = 1024
    n = (len(mono) // block) * block
    if n == 0:
        return float(np.sqrt(np.mean(mono ** 2)) + 1e-12)
    blocks = np.sqrt(np.mean(mono[:n].reshape(-1, block) ** 2, axis=1))
    gate = blocks.max() * 10 ** (-40 / 20)
    active = blocks[blocks > gate]
    return float(np.sqrt(np.mean(active ** 2)) if active.size else 1e-12)


@dataclass
class Rendered:
    audio: np.ndarray
    sample_rate: float
    source_seconds: float
    seconds: float
    render_ms: int
    gain_match_db: float = 0.0
    stages: list[dict] = field(default_factory=list)


def process(audio: np.ndarray, sr: float, chain: list[dict], *, match_loudness: bool = True) -> Rendered:
    """Run a normalized chain over decoded audio."""
    import time

    from pedalboard import Limiter, Pedalboard

    started = time.monotonic()
    src_len = audio.shape[1]
    src_rms = _active_rms(audio)
    active = [s for s in chain if not s["bypass"]]
    pad = int(sr * tail_seconds(active))
    # A reversed stage rings out *before* the sound, so it needs room in front.
    pre = pad if any(s["type"] == "reverse" for s in active) else 0
    ch = audio.shape[0]
    x = np.concatenate([np.zeros((ch, pre), dtype=np.float32), audio,
                        np.zeros((ch, pad), dtype=np.float32)], axis=1)

    pending = []  # consecutive pedalboard plugins run as one board

    def flush(x):
        if pending:
            x = Pedalboard(list(pending))(x, sr)
            pending.clear()
        return x

    expected_len = src_len
    for s in active:
        if EFFECTS[s["type"]]["plugin"]:
            pending.append(_plugin(s, sr))
            continue
        x = flush(x)
        before = x.shape[1]
        x, sr = NUMPY_STAGES[s["type"]](x, sr, **s["params"])
        if s["type"] in ("speed", "stretch"):
            expected_len = int(expected_len / s["params"]["rate"])
            pre = int(pre / s["params"]["rate"])
        elif s["type"] == "squelch":
            expected_len += x.shape[1] - before
    x = flush(x)
    x = np.nan_to_num(x.astype(np.float32), nan=0.0, posinf=0.0, neginf=0.0)
    x = _trim_silence(x, sr, expected_len, pre)

    gain_db = 0.0
    if match_loudness:
        out_rms = _active_rms(x)
        if out_rms > 1e-6:
            g = min(src_rms / out_rms, _db(24))
            gain_db = 20 * math.log10(max(g, 1e-6))
            x = x * g
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak > _db(-1):
        x = Limiter(threshold_db=-1.5, release_ms=60)(x, sr)
        x = np.clip(x, -_db(-0.3), _db(-0.3))
    return Rendered(
        audio=x.astype(np.float32), sample_rate=sr, source_seconds=src_len / sr,
        seconds=x.shape[1] / sr, render_ms=int((time.monotonic() - started) * 1000),
        gain_match_db=round(gain_db, 2), stages=chain,
    )


def peaks(audio: np.ndarray, bins: int = PEAK_BINS) -> list[float]:
    """Max-abs per bin, 0..1, for drawing a waveform."""
    mono = np.max(np.abs(audio), axis=0)
    if mono.size == 0:
        return []
    edges = np.linspace(0, mono.size, bins + 1).astype(int)
    out = [float(mono[a:b].max()) if b > a else 0.0 for a, b in zip(edges[:-1], edges[1:])]
    top = max(out) or 1.0
    return [round(v / top, 3) for v in out]


def render(data: bytes, chain: list[dict], *, fmt: str = "mp3", match_loudness: bool = True):
    """Encoded source bytes → (encoded output bytes, content type, Rendered, source audio)."""
    audio, sr = decode(data)
    r = process(audio, sr, chain, match_loudness=match_loudness)
    out, ct = encode(r.audio, r.sample_rate, fmt)
    return out, ct, r, audio
