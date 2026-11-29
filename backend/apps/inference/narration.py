"""Narration Studio pipeline primitives (PRD 12 V3).

Pure-ish helpers + a central (worker-side) audio trimmer for the per-segment
narration pipeline: clean (StudioVoice) → ASR (word timestamps) → TRIM (here) →
grade. Like ``render.py``, the trim runs on the worker with FFmpeg (no provider)
— it's a deterministic transform over audio we already store.

- ``normalize_words`` canonicalizes ASR word lists to ``[{word,start,end}]`` (s).
- ``plan_trim_intervals`` turns word timestamps into keep-ranges: trims leading/
  trailing silence and collapses long internal pauses.
- ``run_trim_job`` is the TRIM job runner (central, no provider).
- ``grade_transcription`` scores ASR-vs-original with an LLM (SequenceMatcher
  fallback), ported from inference-club-studio.
"""
import json
import logging
import os
import re
import subprocess
import tempfile
import time
from difflib import SequenceMatcher

logger = logging.getLogger("django")

TRIM_TIMEOUT_SECONDS = 300

# Trim defaults (seconds). Word-timestamp-driven; tunable per job via payload.
TRIM_PAD = 0.06          # keep this much audio around speech at head/tail
TRIM_GAP_THRESHOLD = 0.6  # only collapse internal gaps longer than this
TRIM_MAX_GAP = 0.3        # ...down to about this much


def normalize_words(raw) -> list[dict]:
    """Canonicalize an ASR word list to ``[{word, start, end}]`` in SECONDS.

    Accepts the shapes we see in the wild: ``{word, start_ms, duration_ms}``
    (hn.fm / Riva), ``{word|text, start, end}`` (seconds, OpenAI-ish), and
    tolerates a ``{words: [...]}`` wrapper. Skips blanks; gives a zero-length
    word a small floor so downstream math stays sane."""
    if isinstance(raw, dict):
        raw = raw.get("words")
    if not isinstance(raw, list):
        return []
    out = []
    for w in raw:
        if not isinstance(w, dict):
            continue
        text = str(w.get("word") or w.get("text") or "").strip()
        if not text:
            continue
        if "start_ms" in w or "duration_ms" in w:
            start = float(w.get("start_ms") or 0) / 1000.0
            end = start + float(w.get("duration_ms") or 0) / 1000.0
        else:
            start = float(w.get("start") or 0)
            end = float(w.get("end") or start)
        if end <= start:
            end = start + 0.05
        out.append({"word": text, "start": round(start, 3), "end": round(end, 3)})
    out.sort(key=lambda x: x["start"])
    return out


def plan_trim_intervals(words, duration, *, pad=TRIM_PAD,
                        gap_threshold=TRIM_GAP_THRESHOLD, max_gap=TRIM_MAX_GAP):
    """Keep-ranges ``[(start, end), …]`` (seconds) for trimming. Trims silence
    before the first / after the last word (leaving ``pad``), and where the gap
    between two words exceeds ``gap_threshold`` it drops the excess so only about
    ``max_gap`` of pause remains. Returns ``[]`` when there's nothing to do
    (no words), signalling the caller to keep the original audio."""
    words = [w for w in (words or []) if isinstance(w, dict) and "start" in w]
    if not words:
        return []
    duration = float(duration or 0) or (words[-1]["end"] + pad)
    keep = max(0.0, max_gap / 2.0)

    intervals = []
    seg_start = max(0.0, words[0]["start"] - pad)
    prev_end = words[0]["end"]
    for w in words[1:]:
        gap = w["start"] - prev_end
        if gap > gap_threshold:
            # Close this run a touch after the last word, reopen a touch before
            # the next — removing (gap - max_gap) of dead air in between.
            intervals.append((seg_start, min(prev_end + keep, w["start"])))
            seg_start = max(w["start"] - keep, prev_end)
        prev_end = w["end"]
    intervals.append((seg_start, min(duration, words[-1]["end"] + pad)))
    # Drop empty/inverted ranges that can arise from very tight word spacing.
    return [(round(a, 3), round(b, 3)) for a, b in intervals if b - a > 0.01]


def _aselect_filter(intervals) -> str:
    """An ffmpeg ``aselect`` expression that keeps only ``intervals`` and resets
    timestamps so the kept pieces play back-to-back (no gaps where we cut)."""
    between = "+".join(f"between(t,{a},{b})" for a, b in intervals)
    return f"aselect='{between}',asetpts=N/SR/TB"


TRIM_FADE = 0.008  # seconds of fade at every cut, so joins don't click


START_FADE = 0.015     # fade-in at the very start of a take
END_FADE = 0.045       # fade-out at the very end


def _trim_filter(intervals, *, fade=TRIM_FADE, loudness=None) -> str:
    """A filter_complex graph that keeps ``intervals``, fades each piece in and
    out by ``fade`` seconds (a hard cut in the middle of a waveform clicks), joins
    them, and optionally loudness-normalises the result to ``loudness`` LUFS
    (EBU R128, true peak -1.5 dBTP) so every segment of an episode sits at the
    same level."""
    parts, labels = [], []
    for i, (a, b) in enumerate(intervals):
        length = max(0.0, b - a)
        f = min(fade, length / 4) if fade else 0
        # The take's own start and end get a longer fade than the joins inside
        # it: a word that stops dead at the end of a clip sounds like a glitch.
        f_in = min(START_FADE, length / 4) if fade and i == 0 else f
        f_out = min(END_FADE, length / 3) if fade and i == len(intervals) - 1 else f
        chain = f"[0:a]atrim={a}:{b},asetpts=PTS-STARTPTS"
        if f > 0:
            chain += (f",afade=t=in:d={f_in:.4f}"
                      f",afade=t=out:st={max(0.0, length - f_out):.4f}:d={f_out:.4f}")
        parts.append(chain + f"[p{i}]")
        labels.append(f"[p{i}]")
    graph = ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(labels)}:v=0:a=1"
    if loudness is not None:
        graph += f",loudnorm=I={float(loudness)}:TP=-1.5:LRA=11"
    return graph + "[out]"


def trim_audio(in_path, out_path, intervals, *, fade=TRIM_FADE, loudness=None) -> None:
    """Apply the keep-``intervals`` to ``in_path`` → ``out_path`` in one ffmpeg
    pass (PCM WAV out at 48 kHz — loudnorm would otherwise upsample to 192 kHz).
    Each cut is faded; ``loudness`` (LUFS) normalises the whole clip."""
    proc = subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", in_path,
         "-filter_complex", _trim_filter(intervals, fade=fade, loudness=loudness),
         "-map", "[out]", "-ar", "48000", "-c:a", "pcm_s16le", out_path],
        capture_output=True, text=True, timeout=TRIM_TIMEOUT_SECONDS,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg trim failed: {proc.stderr.strip()[:500]}")


def _probe_duration(path) -> float:
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "json", path],
        capture_output=True, text=True, timeout=60,
    )
    try:
        return float(json.loads(probe.stdout)["format"]["duration"])
    except (ValueError, KeyError):
        return 0.0


def remap_words(words, intervals):
    """Shift word timestamps onto the trimmed timeline. A word moves with the
    kept interval it overlaps most (kept-length before it + offset into its
    interval), clamped to that interval — streaming ASR often stretches a word's
    end across the silence after it, and that silence may have been cut. Words
    with no overlap at all fell in a removed gap and are dropped."""
    spans, cum = [], 0.0
    for a, b in intervals:
        spans.append((a, b, cum))
        cum += (b - a)
    out = []
    for w in words:
        best, best_ov = None, 0.0
        for a, b, off in spans:
            ov = min(b, w["end"]) - max(a, w["start"])
            if ov > best_ov + 1e-9:
                best, best_ov = (a, b, off), ov
        if best is None:
            continue
        a, b, off = best
        st, en = max(a, w["start"]), min(b, w["end"])
        out.append({"word": w["word"], "start": round(off + (st - a), 3),
                    "end": round(off + (en - a), 3)})
    return out


SILENCE_DB = -45.0     # below this (dBFS) counts as silence for the energy pass
SILENCE_MIN = 0.25     # ignore dips shorter than this (seconds)


def detect_silences(path, *, noise_db=SILENCE_DB, min_len=SILENCE_MIN):
    """``[(start, end), …]`` silent stretches of ``path`` (ffmpeg silencedetect).
    A silence still open at the end of the file runs to its duration."""
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af",
         f"silencedetect=n={noise_db}dB:d={min_len}", "-f", "null", "-"],
        capture_output=True, text=True, timeout=TRIM_TIMEOUT_SECONDS,
    )
    out, start = [], None
    for m in re.finditer(r"silence_(start|end): (-?[0-9.]+)", proc.stderr):
        t = max(0.0, float(m.group(2)))
        if m.group(1) == "start":
            start = t
        elif start is not None:
            out.append((round(start, 3), round(t, 3)))
            start = None
    if start is not None:
        out.append((round(start, 3), round(_probe_duration(path), 3)))
    return out


def energy_cuts(silences, duration, *, pad=TRIM_PAD, gap_threshold=TRIM_GAP_THRESHOLD,
                max_gap=TRIM_MAX_GAP):
    """Ranges to remove judged by the audio itself, not the transcript: the
    leading and trailing silence (leaving ``pad``) and every internal silence
    longer than ``gap_threshold`` (leaving about ``max_gap``). Catches the dead
    air a word-only trim keeps when the ASR stretches or misses a word."""
    keep = max(0.0, max_gap / 2.0)
    cuts = []
    for a, b in silences:
        if a <= 0.01:
            cuts.append((0.0, max(0.0, b - pad)))
        elif duration and b >= duration - 0.01:
            cuts.append((min(duration, a + pad), duration))
        elif b - a > gap_threshold:
            cuts.append((a + keep, b - keep))
    return [(round(a, 3), round(b, 3)) for a, b in cuts if b - a > 0.02]


def subtract_intervals(keep, cuts):
    """``keep`` ranges minus ``cuts`` ranges (both lists of (start, end))."""
    out = []
    for a, b in keep:
        pieces = [(a, b)]
        for c, d in cuts:
            nxt = []
            for x, y in pieces:
                if d <= x or c >= y:
                    nxt.append((x, y))
                    continue
                if c > x:
                    nxt.append((x, c))
                if d < y:
                    nxt.append((d, y))
            pieces = nxt
        out.extend(pieces)
    return [(round(a, 3), round(b, 3)) for a, b in out if b - a > 0.01]


HEAD_PAD = 0.15        # keep this much silence before the first sound
TAIL_PAD = 0.2         # ...and after the last


def align_words_to_onset(words, silences):
    """Streaming ASR reports word times late (Nemotron: ~0.6 s). Shift every
    word so the first one starts at the audio's real speech onset (the end of
    the leading silence). Words are only ever moved earlier, never later."""
    if not words or not silences or silences[0][0] > 0.01:
        return words
    onset = silences[0][1]
    lag = words[0]["start"] - onset
    if lag <= 0.05:
        return words
    return [{"word": w["word"], "start": round(max(0.0, w["start"] - lag), 3),
             "end": round(max(0.05, w["end"] - lag), 3)} for w in words]


TAIL_MARGIN = 0.2          # a stray sound must begin this long after the last word starts
FINE_SILENCE_DB = -40.0    # a finer silence pass, used only to look at the tail
FINE_SILENCE_MIN = 0.12


def tail_artifact_cut(fine_silences, words, duration, *, margin=TAIL_MARGIN, tail_pad=None):
    """Where a take should end when the voice model kept making sound after
    the last word (a breath, a click, a half-syllable, a second of babble).

    The take is split into stretches of sound separated by short silences.
    Speech recognition reports words late, never early, so the last word was
    really spoken in the stretch that holds its reported start, or an earlier
    one. Any later stretch of sound is therefore not that word, and is cut.
    (A word's reported *end* is not used: recognisers stretch it across the
    silence that follows.) Returns the time to cut at, a little after the
    speech really ends, or None when the take ends cleanly.

    ``words`` should end with the last word that belongs to the script; pass
    a shorter list to treat later recognised words as babble."""
    if not words:
        return None
    tail_pad = TAIL_PAD if tail_pad is None else tail_pad
    last_start = words[-1]["start"]
    islands, cursor = [], 0.0
    for a, b in fine_silences:
        if a > cursor + 0.01:
            islands.append((cursor, a))
        cursor = max(cursor, b)
    if duration > cursor + 0.01:
        islands.append((cursor, duration))
    # The stretch holding the last word: the last one that begins at or
    # before the word's reported start.
    home = None
    for k, (a, _b) in enumerate(islands):
        if a <= last_start + 0.02:
            home = k
    if home is None or home == len(islands) - 1:
        return None
    speech_end = islands[home][1]
    stray_start = islands[home + 1][0]
    if stray_start < last_start + margin:
        return None  # too close to the word to be sure
    cut = min(stray_start - 0.02, speech_end + tail_pad)
    return round(cut, 3) if cut < duration - 0.05 else None


def last_script_word(words, script_text):
    """Index of the last recognised word that is the script's last word,
    looking only at the final few recognised words; None when the take does
    not end the way the script does. Words after that index are babble the
    voice model added after finishing the line."""
    said = _normalize_for_similarity(strip_speaker_tags(script_text)).split()
    if not said or not words:
        return None
    target = said[-1]
    for i in range(len(words) - 1, max(-1, len(words) - 5), -1):
        token = _normalize_for_similarity(words[i]["word"]).split()
        if token and token[-1] == target:
            return i
    return None


def plan_energy_trim(silences, duration, *, gap_threshold=TRIM_GAP_THRESHOLD,
                     max_gap=TRIM_MAX_GAP, head_pad=HEAD_PAD, tail_pad=TAIL_PAD):
    """Keep-ranges that remove ONLY silence measured in the waveform: the lead-in
    (leaving ``head_pad``), the tail (leaving ``tail_pad``) and internal pauses
    longer than ``gap_threshold`` (leaving about ``max_gap``). Audible audio is
    never cut, whatever the ASR timestamps say."""
    keep = max(0.0, max_gap / 2.0)
    cuts = []
    for a, b in silences:
        if a <= 0.01:
            cuts.append((0.0, max(0.0, b - head_pad)))
        elif duration and b >= duration - 0.01:
            cuts.append((min(duration, a + tail_pad), duration))
        elif b - a > gap_threshold:
            cuts.append((a + keep, b - keep))
    cuts = [(round(a, 3), round(b, 3)) for a, b in cuts if b - a > 0.02]
    return subtract_intervals([(0.0, round(float(duration), 3))], cuts)


def trim_asset(user, src, words, *, pad=TRIM_PAD, gap_threshold=TRIM_GAP_THRESHOLD,
               max_gap=TRIM_MAX_GAP, inference_request=None, loudness=None,
               cut_tail=False, last_word=None, info=None):
    """Trim dead air from ``src`` (a MediaAsset); store the result as a new
    OUTPUT_AUDIO (original untouched) and return ``(asset, remapped_words,
    src_duration, out_duration, keep_intervals)``.

    Cuts come from the waveform only (ffmpeg silencedetect): the lead-in, the
    tail and long pauses. ASR word timings are NOT used to decide cuts: streaming
    ASR reports words late, and cutting at its first word clipped the real first
    word of every take. Words are aligned to the speech onset and remapped onto
    the trimmed timeline. ``pad`` is kept for API compatibility (the head and
    tail pads are HEAD_PAD / TAIL_PAD). With no measurable silence the source
    is returned unchanged.

    ``cut_tail`` additionally removes stray sound after the last word (see
    ``tail_artifact_cut``); pass it only when the transcript is known to end
    with the right word, since it trusts the last word's timing. ``last_word``
    is the index of that word when recognition heard extra words after it;
    those are then cut too. ``info``, a
    dict, is filled with ``aligned_words`` (the words on the untrimmed
    timeline, corrected for recognition lag) and ``tail_cut`` (seconds
    removed from the end, or 0)."""
    words = normalize_words(words)
    with tempfile.TemporaryDirectory() as td:
        in_path = _download_asset(src, td)
        src_dur = _probe_duration(in_path)
        silences = detect_silences(in_path)
        words = align_words_to_onset(words, silences)
        intervals = plan_energy_trim(silences, src_dur, gap_threshold=gap_threshold,
                                     max_gap=max_gap)
        if info is not None:
            info.update(aligned_words=words, tail_cut=0.0)
        if cut_tail:
            fine = detect_silences(in_path, noise_db=FINE_SILENCE_DB, min_len=FINE_SILENCE_MIN)
            spoken = words if last_word is None else words[: last_word + 1]
            cut = tail_artifact_cut(fine, spoken, src_dur)
            if cut is not None:
                before = sum(b - a for a, b in intervals)
                intervals = subtract_intervals(intervals, [(cut, src_dur)])
                if info is not None:
                    info["tail_cut"] = round(before - sum(b - a for a, b in intervals), 3)
        full = [(0.0, round(src_dur, 3))]
        if not intervals or intervals == full:
            if loudness is None:
                return src, words, src_dur, src_dur, [[0.0, round(src_dur, 3)]]
            intervals = full
        asset, out_dur = _cut_asset(user, src, in_path, td, intervals,
                                    inference_request=inference_request,
                                    loudness=loudness)
    return asset, remap_words(words, intervals), src_dur, out_dur, intervals


def _download_asset(src, td) -> str:
    """Stream a MediaAsset's bytes to a temp file and return the path."""
    ext = (src.content_type or "audio/wav").rsplit("/", 1)[-1] or "wav"
    in_path = os.path.join(td, f"in.{ext}")
    with src.file.open("rb") as f, open(in_path, "wb") as dst:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            dst.write(chunk)
    return in_path


def _cut_asset(user, src, in_path, td, intervals, *, inference_request=None, loudness=None):
    """Run the keep-``intervals`` cut over ``in_path`` and store the result as a
    new OUTPUT_AUDIO derived from ``src``. Returns ``(asset, out_duration)``."""
    from django.core.files.base import ContentFile

    from .models import MediaAsset

    src_dur = _probe_duration(in_path)
    out_path = os.path.join(td, "trimmed.wav")
    trim_audio(in_path, out_path, [tuple(i) for i in intervals], loudness=loudness)
    out_dur = _probe_duration(out_path)
    with open(out_path, "rb") as fh:
        audio = fh.read()
    asset = MediaAsset(
        user=user, inference_request=inference_request, kind=MediaAsset.OUTPUT_AUDIO,
        content_type="audio/wav", size_bytes=len(audio), duration_seconds=out_dur,
        metadata={"trimmed_from": src.id, "saved_seconds": round(src_dur - out_dur, 3),
                  "loudness_lufs": loudness},
    )
    asset.file.save("trimmed.wav", ContentFile(audio), save=False)
    asset.save()
    asset.record_derivation([src])
    return asset, out_dur


def run_trim_job(ir):
    """TRIM job runner (central, no provider). Payload: ``{audio_asset_id, words,
    [pad, gap_threshold, max_gap]}``. Returns ``(ok, error)``."""
    from .models import MediaAsset

    payload = ir.payload or {}
    aid = payload.get("audio_asset_id")
    src = MediaAsset.objects.filter(id=aid, user=ir.user).first() if aid else None
    if src is None or not src.file:
        return _fail(ir, "trim could not load the source audio asset.")

    def _f(key, default):
        try:
            return float(payload[key])
        except (KeyError, TypeError, ValueError):
            return default

    started = time.monotonic()
    try:
        asset, words_out, src_dur, out_dur, _intervals = trim_asset(
            ir.user, src, payload.get("words"), pad=_f("pad", TRIM_PAD),
            gap_threshold=_f("gap_threshold", TRIM_GAP_THRESHOLD),
            max_gap=_f("max_gap", TRIM_MAX_GAP), inference_request=ir,
        )
    except subprocess.TimeoutExpired:
        return _fail(ir, "trim timed out.")
    except Exception as e:
        logger.exception("trim job %s failed", ir.id)
        return _fail(ir, f"trim failed: {e}")

    ir.status = "PROCESSED"
    ir.audio_seconds = out_dur
    ir.results = {
        "audio_asset_id": asset.id, "content_type": "audio/wav",
        "duration": out_dur, "source_duration": src_dur,
        "source_asset_id": src.id, "words": words_out,
    }
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=["status", "audio_seconds", "results", "latency_ms", "modified_on"])
    return True, None


def _fail(ir, message):
    ir.status = "REQUESTED"
    ir.results = {"error": message}
    ir.save(update_fields=["status", "results", "modified_on"])
    return False, message


# --- transcription grading (ported from inference-club-studio) ---------------

QUALITY_THRESHOLD = 8.0  # accept a take whose score is >= this (0–10)

_QUALITY_PROMPT = (
    "You evaluate text-to-speech output quality using the original script and an "
    "ASR transcription of the generated audio.\n\n"
    "Return ONLY valid JSON with this exact schema:\n"
    "{\"score\": number, \"should_regenerate\": boolean, \"reason\": string}\n"
    "- score: 0 to 10 (higher is better)\n"
    "- should_regenerate: true if quality is not acceptable\n"
    "- reason: short reason (max 160 chars)\n\n"
    "Scoring: 9-10 near-perfect; 7-8 minor issues, acceptable; 4-6 noticeable "
    "errors; 0-3 severe mismatch. Ignore punctuation/casing unless meaning "
    "changes. Numbers, dates and money written as digits in the script and as "
    "words in the transcription are the same thing, and so is an acronym "
    "written with or without spaces between its letters; never mark those "
    "down. A proper name spelled differently but sounding the same is a minor "
    "issue. On major omissions, substitutions, hallucinations, or wrong "
    "names/numbers set should_regenerate=true. Respond with ONLY the JSON."
)


_SPEAKER_TAG_RE = re.compile(r"\[S\d+\]")


def strip_speaker_tags(text: str) -> str:
    """Drop Dia ``[S1]/[S2]`` tags + extra whitespace — so grading compares the
    *spoken words* to the transcript, not the control tokens."""
    return re.sub(r"\s+", " ", _SPEAKER_TAG_RE.sub("", text or "")).strip()


_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
         "fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_ORDINALS = {"first": "one", "second": "two", "third": "three", "fifth": "five", "eighth": "eight",
             "ninth": "nine", "twelfth": "twelve"}


def _number_words(n: int) -> str:
    """Cardinal number in words, the way speech recognition writes it out."""
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10 - 2] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        return _ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + _number_words(n % 100))
    for size, name in ((10**12, "trillion"), (10**9, "billion"), (10**6, "million"), (1000, "thousand")):
        if n >= size:
            return _number_words(n // size) + " " + name + ("" if n % size == 0 else " " + _number_words(n % size))
    return str(n)


def _spell_number(m) -> str:
    raw = m.group(0).replace(",", "")
    n = int(raw)
    # A bare four-digit number in this range is almost always a year.
    if "," not in m.group(0) and 1100 <= n <= 2099 and n % 100:
        return _number_words(n // 100) + " " + (("oh " if n % 100 < 10 else "") + _number_words(n % 100))
    return _number_words(n) if n < 10**15 else raw


def _normalize_for_similarity(text: str) -> str:
    """Reduce a line and its transcript to the same plain form, so that
    writing differences are not counted as speaking mistakes: "$245,000" and
    "two hundred forty five thousand dollars", "24" and "twenty fourth",
    "U B I" and "UBI", "20%" and "twenty percent" all compare equal."""
    text = (text or "").lower()
    text = re.sub(r"\$\s?([\d,]+)", r"\1 dollars", text)
    text = text.replace("%", " percent")
    text = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", text)  # 21st → 21
    text = re.sub(r"\d{1,3}(?:,\d{3})+|\d+", _spell_number, text)
    text = re.sub(r"[^a-z\s]", " ", text)
    words = []
    for w in text.split():
        if w == "and":
            continue  # "two hundred and forty" vs "two hundred forty"
        w = _ORDINALS.get(w, w)
        if w.endswith("ieth"):
            w = w[:-4] + "y"  # twentieth → twenty
        elif w.endswith("th") and (w[:-2] in _ONES or w[:-2] in ("hundred", "thousand", "million")):
            w = w[:-2]  # fourth → four
        words.append(w)
    # Letters said one at a time are one acronym.
    out = []
    for w in words:
        if out and out[-1][1] and (len(w) == 1 or (len(w) == 2 and w[1] == "s")):
            # "p m" → "pm"; a plural ("p ms") closes the run.
            out[-1] = (out[-1][0] + w, len(w) == 1)
        else:
            out.append((w, len(w) == 1))
    return " ".join(w for w, _ in out)


MISSING_RUN_MAX = 2      # this many script words in a row may go unheard; more is a dropped phrase
COVERAGE_MIN = 0.9       # at least this share of the script's words must be heard
COVERAGE_CAP = 6.0       # a take that fails either test scores at most this


def word_coverage(original: str, transcript: str) -> dict:
    """How much of the script the ear actually heard, word by word, without
    asking a model: ``{coverage, missing_run, missing}``. A judge model will
    call a dropped clause "a minor omission" and pass it (measured: four
    missing words out of twenty-two scored 9 of 10); this does not."""
    a = _normalize_for_similarity(strip_speaker_tags(original)).split()
    b = _normalize_for_similarity(transcript).split()
    if not a:
        return {"coverage": 1.0, "missing_run": 0, "missing": []}
    sm = SequenceMatcher(None, a, b, autojunk=False)
    # Only words with nothing heard in their place count as missing: a name
    # heard as another word ("Qwen" as "Quinn") is a spelling problem of the
    # ear, and a retake would not change it.
    unheard, missing, run = 0, [], 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        gone = (i2 - i1) if tag == "delete" else max(0, (i2 - i1) - (j2 - j1)) if tag == "replace" else 0
        if gone:
            unheard += gone
            run = max(run, gone)
            missing.append(" ".join(a[i1:i2]))
    heard = len(a) - unheard
    return {"coverage": round(heard / len(a), 3), "missing_run": run, "missing": missing[:6]}


def fallback_grade(original: str, transcript: str) -> dict:
    """No-LLM grade: normalized string similarity → 0–10."""
    ratio = SequenceMatcher(
        None, _normalize_for_similarity(original), _normalize_for_similarity(transcript)
    ).ratio()
    score = max(0.0, min(10.0, ratio * 10.0))
    return {
        "score": round(score, 2),
        "should_regenerate": score < QUALITY_THRESHOLD,
        "reason": f"Fallback similarity {int(round(ratio * 100))}%",
        "method": "similarity",
    }


def grade_transcription(user, original: str, transcript: str) -> dict:
    """Grade ASR ``transcript`` against the intended ``original`` text. Uses the
    user's LLM (JSON judge); falls back to string similarity if no LLM is
    reachable or the reply doesn't parse. Returns
    ``{score, should_regenerate, reason, method}``."""
    if not (original or "").strip() or not (transcript or "").strip():
        return {"score": 0.0, "should_regenerate": True,
                "reason": "Missing text or transcript.", "method": "guard"}
    try:
        import requests

        from . import jobs
        from .models import Provider  # noqa: F401
        from .openai_views import _find_provider_for_model, _retry_endpoint, _tailnet_proxies, UPSTREAM_TIMEOUT_SECONDS

        model = jobs.auto_model_for(user, "")
        pm = _find_provider_for_model(user, model, service_type=None) if model else None
        if pm is None:
            return fallback_grade(original, transcript)
        body = {
            "model": pm.name or model,
            "messages": [
                {"role": "system", "content": _QUALITY_PROMPT},
                {"role": "user", "content":
                    f"Original text:\n{original.strip()}\n\nTranscription:\n{transcript.strip()}"},
            ],
            "max_tokens": 256, "temperature": 0.1, "stream": False,
            # A reasoning model spends the whole token budget thinking and
            # returns no answer; the judge needs the answer, not the thoughts.
            "chat_template_kwargs": {"enable_thinking": False},
        }
        from .locks import device_lock, provider_device_key
        with device_lock(provider_device_key(pm), ttl=UPSTREAM_TIMEOUT_SECONDS + 60):
            r = requests.post(
                _retry_endpoint(pm.provider, "/chat/completions"), json=body,
                timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
            )
        if not r.ok:
            return fallback_grade(original, transcript)
        content = r.json()["choices"][0]["message"].get("content") or ""
        parsed = _parse_quality_json(content)
        if parsed is None:
            return fallback_grade(original, transcript)
        return parsed
    except Exception:
        logger.warning("grade_transcription LLM path failed; using fallback", exc_info=True)
        return fallback_grade(original, transcript)


def _parse_quality_json(content: str):
    s = (content or "").strip()
    if s.startswith("```"):
        s = s.strip("`")
        s = s[4:] if s.lower().startswith("json") else s
        s = s.strip()
    # Tolerate prose around the JSON object.
    m = re.search(r"\{.*\}", s, re.DOTALL)
    if not m:
        return None
    try:
        data = json.loads(m.group())
    except ValueError:
        return None
    try:
        score = max(0.0, min(10.0, float(data.get("score"))))
    except (TypeError, ValueError):
        return None
    return {
        "score": round(score, 2),
        "should_regenerate": bool(data.get("should_regenerate", score < QUALITY_THRESHOLD)),
        "reason": str(data.get("reason") or "")[:200],
        "method": "llm",
    }


# --- ASR helper + per-segment orchestrator -----------------------------------


def _synthesize_words(text: str, duration: float) -> list[dict]:
    """Uniformly distribute words across ``duration`` when the ASR engine returns
    text but no timestamps (e.g. Qwen3-ASR). Better than nothing for the editor."""
    toks = (text or "").split()
    if not toks or not duration or duration <= 0:
        return []
    slice_s = duration / len(toks)
    return [{"word": t, "start": round(i * slice_s, 3), "end": round((i + 1) * slice_s, 3)}
            for i, t in enumerate(toks)]


def _words_from_segments(segments, text, duration):
    """Best-effort word timings when the ASR gives only *segment* timing (e.g.
    Qwen3-ASR). Distribute each segment's words across its real ``[start, end]``
    span — far better than spreading uniformly over the whole clip, which would
    drop words into leading/trailing silence and inter-segment pauses."""
    out = []
    for s in segments or []:
        if not isinstance(s, dict):
            continue
        try:
            start, end = float(s.get("start") or 0), float(s.get("end") or 0)
        except (TypeError, ValueError):
            continue
        toks = str(s.get("text") or "").split()
        if not toks or end <= start:
            continue
        step = (end - start) / len(toks)
        for i, t in enumerate(toks):
            out.append({"word": t, "start": round(start + i * step, 3),
                        "end": round(start + (i + 1) * step, 3)})
    return out or _synthesize_words(text, duration)


def transcribe_asset(user, audio_asset):
    """ASR an audio MediaAsset → ``(text, words)`` with word timestamps. Asks the
    STT provider for **word-level** timing (verbose_json + word granularity); if
    the engine only returns segments, distributes words across each segment's
    real span; only as a last resort spreads them uniformly. ``("", [])`` if no
    STT is reachable."""
    import requests

    from . import jobs
    from .openai_views import (UPSTREAM_TIMEOUT_SECONDS, _find_provider_for_model,
                               _retry_endpoint, _tailnet_proxies)

    model = jobs.auto_model_for(user, "stt")
    pm = _find_provider_for_model(user, model, service_type="stt") if model else None
    if pm is None or not audio_asset or not audio_asset.file:
        return "", []
    try:
        with audio_asset.file.open("rb") as f:
            data = f.read()
    except Exception:
        return "", []
    ct = audio_asset.content_type or "audio/wav"
    ext = ct.rsplit("/", 1)[-1] or "wav"
    from .locks import device_lock, provider_device_key
    try:
        with device_lock(provider_device_key(pm), ttl=UPSTREAM_TIMEOUT_SECONDS + 60):
            r = requests.post(
                _retry_endpoint(pm.provider, "/audio/transcriptions"),
                files={"file": (f"audio.{ext}", data, ct)},
                data=[
                    ("model", pm.name or model),
                    ("response_format", "verbose_json"),
                    # Ask for real per-word timestamps — without this the engine
                    # returns only segments and we'd have to fake the cadence.
                    ("timestamp_granularities[]", "word"),
                    ("timestamp_granularities[]", "segment"),
                ],
                timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
            )
    except requests.RequestException:
        logger.warning("transcribe_asset: STT request failed", exc_info=True)
        return "", []
    if not r.ok:
        return "", []
    try:
        payload = r.json()
    except ValueError:
        return r.text or "", []
    text = (payload.get("text") or "").strip()
    segments = payload.get("segments") or []
    # Prefer real word timings: top-level `words`, else nested `segments[].words`.
    words = normalize_words(payload.get("words"))
    if not words:
        nested = [w for s in segments if isinstance(s, dict) for w in (s.get("words") or [])]
        words = normalize_words(nested)
    if not words and text:
        # No per-word timing — distribute within each segment's real span (or,
        # failing even that, uniformly).
        words = _words_from_segments(segments, text, audio_asset.duration_seconds or 0)
    return text, words


def _mark_generating(segment):
    """Flip a queued segment to 'generating' the moment its device work starts
    (i.e. when the device lock is acquired). Idempotent."""
    from .models import Segment

    if segment.status != Segment.STATUS_GENERATING:
        segment.status = Segment.STATUS_GENERATING
        segment.save(update_fields=["status", "modified_on"])


def process_segment(segment):
    """Run the per-segment narration pipeline on the segment's selected take:
    clean (StudioVoice) → ASR (word timestamps) → trim (silence/pauses) → grade
    (ASR vs intended text). Updates the Variant (cleaned_audio/words/transcript/
    grade) and the Segment status (ready vs flagged). Returns a summary dict.

    Non-destructive: the original ``Variant.audio`` is untouched; each stage
    degrades gracefully if its provider is unavailable."""
    from .models import InferenceRequest, MediaAsset, Segment, Variant
    from . import jobs
    from .openai_views import _find_provider_for_model, _rerun_enhance

    variant = segment.selected_variant
    if variant is None or variant.audio_id is None:
        return {"ok": False, "error": "Segment has no audio take to process."}
    user = segment.episode.user

    base = variant.audio

    # 1) Clean (StudioVoice). Reuses the ENHANCE runner (reads by asset id). The
    #    segment stays 'queued' until we hold the clean device (on_acquire flips
    #    it to 'generating'); with no clean provider we flip right away.
    cleaned = base
    enh_model = jobs.auto_model_for(user, "audio-enhance")
    pm = _find_provider_for_model(user, enh_model, service_type="audio-enhance") if enh_model else None
    if pm is not None:
        ir = InferenceRequest.objects.create(
            user=user, provider=pm.provider, inference_type="ENHANCE",
            status="PROCESSING", model_name=enh_model,
            payload={"audio_asset_id": base.id, "model": enh_model},
        )
        from .locks import device_lock, provider_device_key
        with device_lock(provider_device_key(pm), on_acquire=lambda: _mark_generating(segment)):
            ok, _err = _rerun_enhance(ir, pm)
        cid = (ir.results or {}).get("audio_asset_id") if ok else None
        if cid:
            cleaned = MediaAsset.objects.get(id=cid)
            variant.clean_status = Variant.CLEAN_DONE
        else:
            variant.clean_status = Variant.CLEAN_ERROR
    else:
        variant.clean_status = Variant.CLEAN_UNAVAILABLE

    _mark_generating(segment)  # past the queue: this take is now actively processing

    # 2) ASR the cleaned audio for word timestamps + transcript.
    text, words = transcribe_asset(user, cleaned)

    # 3) Trim silence + long pauses (central FFmpeg), remapping words. We keep
    #    the untrimmed cleaned audio + its words + the keep-intervals so the
    #    Studio editor can show the trim diff and re-cut from manual regions.
    enhanced_words = words
    enhanced_dur = cleaned.duration_seconds or 0.0
    cfg = episode_settings(segment.episode)
    # Stray sound after the last word is cut only when the transcript ends
    # with the word the script ends with, i.e. the ending was heard correctly.
    # If recognition heard a few more words after the script's last one, the
    # voice model babbled on; those go as well.
    heard_words = normalize_words(words)
    last_word = last_script_word(heard_words, variant.text or segment.text)
    ends_right = last_word is not None
    trim_info = {}
    try:
        final, words_out, _src_dur, out_dur, intervals = trim_asset(
            user, cleaned, words, pad=cfg["trim_pad"], gap_threshold=cfg["trim_gap_threshold"],
            max_gap=cfg["trim_max_gap"], loudness=cfg["loudness_lufs"],
            cut_tail=ends_right, last_word=last_word, info=trim_info)
        if ends_right and trim_info.get("tail_cut") and last_word < len(heard_words) - 1:
            # The babble is no longer in the audio, so it leaves the transcript.
            text = " ".join(w["word"] for w in heard_words[: last_word + 1])
        # Keep the lag-corrected words for the untrimmed audio too, so every
        # view of this take (trimmed or not) lines up with what is heard.
        enhanced_words = trim_info.get("aligned_words") or enhanced_words
    except Exception:
        logger.exception("process_segment: trim failed for segment %s", segment.id)
        final, words_out, out_dur = cleaned, words, enhanced_dur
        intervals = [[0.0, round(enhanced_dur, 3)]] if enhanced_dur else []

    variant.cleaned_audio = final
    variant.enhanced_audio = cleaned
    variant.enhanced_words = enhanced_words
    variant.trim_intervals = [[round(float(a), 3), round(float(b), 3)] for a, b in intervals]
    variant.words = words_out
    variant.duration_seconds = out_dur
    variant.transcript = text

    # 4) Grade the transcript against the intended text.
    grade = grade_transcription(user, strip_speaker_tags(variant.text or segment.text), text)
    # Re-processing keeps the autopilot's bookkeeping (attempt, seed) and re-scores
    # the take with the fresh grade, pace and duration.
    prior = variant.grade or {}
    grade = {**{k: prior[k] for k in ("attempt", "seed") if k in prior}, **grade}
    # The ear's own count of what was heard, next to the judge's opinion.
    cov = word_coverage(variant.text or segment.text, text)
    grade.update(coverage=cov["coverage"], missing_run=cov["missing_run"], missing=cov["missing"])
    if cov["coverage"] < COVERAGE_MIN or cov["missing_run"] > MISSING_RUN_MAX:
        grade["should_regenerate"] = True
        grade["reason"] = (f"Words not heard: {'; '.join(cov['missing'][:3])}. "
                           + (grade.get("reason") or "")).strip()[:200]
    variant.grade = grade
    variant.duration_seconds = out_dur
    variant.words = words_out
    variant.grade = {**grade, **take_score(variant, cfg),
                     "tail_cut": trim_info.get("tail_cut", 0.0)}
    grade = variant.grade
    variant.save(update_fields=[
        "cleaned_audio", "enhanced_audio", "enhanced_words", "trim_intervals",
        "words", "duration_seconds", "transcript", "grade",
        "clean_status", "modified_on",
    ])

    segment.status = (Segment.STATUS_FLAGGED if grade.get("should_regenerate")
                      else Segment.STATUS_READY)
    segment.save(update_fields=["status", "modified_on"])
    return {"ok": True, "status": segment.status, "grade": grade,
            "duration": out_dur, "audio_asset_id": final.id if final else None}


def _complement_intervals(remove, total):
    """Keep-ranges = ``[0, total]`` minus the ``remove`` ranges (seconds). Clamps
    to bounds, drops slivers, merges overlaps, then returns the gaps to keep."""
    total = float(total or 0)
    rem = []
    for r in remove or []:
        try:
            a, b = float(r[0]), float(r[1])
        except (TypeError, ValueError, IndexError):
            continue
        a, b = max(0.0, min(a, b)), min(total, max(a, b))
        if b - a > 0.001:
            rem.append((a, b))
    rem.sort()
    merged = []
    for a, b in rem:
        if merged and a <= merged[-1][1] + 1e-6:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    keep, cursor = [], 0.0
    for a, b in merged:
        if a - cursor > 0.01:
            keep.append((round(cursor, 3), round(a, 3)))
        cursor = max(cursor, b)
    if total - cursor > 0.01:
        keep.append((round(cursor, 3), round(total, 3)))
    return keep


def retrim_variant(variant, remove_ranges):
    """Re-cut a variant's output from manually-chosen *remove* ranges (seconds,
    on the enhanced/untrimmed timeline). Rebuilds ``cleaned_audio``, remaps the
    words, and records the new ``trim_intervals``. Non-destructive: the enhanced
    and original audio are untouched, so the user can keep adjusting. Returns a
    summary dict."""
    from .models import Segment

    segment = variant.segment
    user = segment.episode.user
    base = variant.enhanced_audio or variant.audio
    if base is None or not base.file:
        return {"ok": False, "error": "No cleaned audio to trim — process the take first."}

    with tempfile.TemporaryDirectory() as td:
        in_path = _download_asset(base, td)
        total = _probe_duration(in_path) or (base.duration_seconds or 0.0)
        keep = _complement_intervals(remove_ranges, total)
        if not keep:
            return {"ok": False, "error": "That would remove the entire clip."}
        asset, out_dur = _cut_asset(user, base, in_path, td, keep,
                                    loudness=episode_settings(segment.episode)["loudness_lufs"])

    variant.cleaned_audio = asset
    variant.trim_intervals = [[round(a, 3), round(b, 3)] for a, b in keep]
    variant.words = remap_words(normalize_words(variant.enhanced_words), [tuple(i) for i in keep])
    variant.duration_seconds = out_dur
    variant.save(update_fields=[
        "cleaned_audio", "trim_intervals", "words", "duration_seconds", "modified_on",
    ])
    segment.status = Segment.STATUS_READY
    segment.save(update_fields=["status", "modified_on"])
    return {"ok": True, "duration": out_dur, "trim_intervals": variant.trim_intervals,
            "audio_asset_id": asset.id}


# --- take generation + regenerate (PRD 12 V3) --------------------------------


def generate_take(segment, *, text_override=None, seed=None):
    """Generate a fresh Dia take for ``segment`` → a new Variant (made the
    selected take). Honors the segment's ``voice_sample`` (voice cloning) when
    set; otherwise a seeded plain generation. Returns the Variant, or None if no
    voice provider is reachable / generation failed."""
    import random

    import requests
    from django.core.files.base import ContentFile

    from .models import InferenceRequest, MediaAsset, Variant
    from django.conf import settings

    from .openai_views import (UPSTREAM_TIMEOUT_SECONDS, _append_dia_end_tag,
                               _ffmpeg_to_wav, _find_voice_provider, _has_feature,
                               _is_wav, _normalize_script, _read_asset_bytes,
                               _riva_encoding, _tailnet_proxies, _wav_seconds)

    episode = segment.episode
    user = episode.user
    cfg = episode_settings(episode)
    raw = (text_override if text_override is not None else segment.text or "").strip()
    if not raw:
        return None
    raw = apply_lexicon(raw, cfg["lexicon"])
    text, _spk, err = _normalize_script(raw)
    if err or not text:
        text = _append_dia_end_tag("[S1] " + raw)
    if seed is None:
        seed = random.randint(0, 2_147_483_647)

    # The episode picks the voice model ("" → auto voice-cloning model); a
    # segment's own sample overrides the episode default.
    chosen_model = (episode.voice_model or "").strip() or None
    pm = _find_voice_provider(user, chosen_model)
    if pm is None:
        return None
    provider = pm.provider
    cloning = bool(_has_feature(pm, "voice-cloning"))
    voice_sample = segment.voice_sample or episode.voice_sample

    # Optional voice-cloning prompt from the chosen sample (Dia-style only).
    audio_prompt, prompt_text = None, ""
    if cloning and voice_sample and (voice_sample.transcript or "").strip():
        try:
            raw_bytes = _read_asset_bytes(voice_sample.audio)
            wav = _ffmpeg_to_wav(raw_bytes)
            if wav is None and _is_wav(raw_bytes):
                wav = raw_bytes
            if wav:
                audio_prompt = wav
                prompt_text = f"[S1] {voice_sample.transcript.strip()}"
        except Exception:
            logger.warning("generate_take: voice-sample read failed", exc_info=True)

    ir = InferenceRequest.objects.create(
        user=user, provider=provider, inference_type="VOICE", status="PROCESSING",
        model_name=pm.name or "",
        payload={"input": text, "seed": seed,
                 "voice_sample_id": voice_sample.id if voice_sample else None},
    )
    try:
        if cloning:
            fields = {
                "text": (None, text), "max_new_tokens": (None, "3072"),
                "cfg_scale": (None, str(cfg["cfg_scale"])),
                "temperature": (None, str(cfg["temperature"])),
                "top_p": (None, str(cfg["top_p"])),
                "cfg_filter_top_k": (None, str(cfg["cfg_filter_top_k"])),
                "speed_factor": (None, str(cfg["speed_factor"])), "seed": (None, str(seed)),
            }
            if audio_prompt is not None:
                fields["audio_prompt_text"] = (None, prompt_text)
                fields["audio_prompt"] = ("prompt.wav", audio_prompt, "audio/wav")
            endpoint = "/voice/generations"
        else:
            # Plain TTS (no cloning): speak the bare line on the chosen voice
            # service; speaker tags only matter to Dia, so strip them here.
            encoding, _ct, _ext = _riva_encoding("wav")
            fields = {
                "text": (None, strip_speaker_tags(text)),
                "language": (None, settings.TTS_DEFAULT_LANGUAGE),
                "voice": (None, settings.TTS_DEFAULT_VOICE),
                "sample_rate_hz": (None, str(settings.TTS_DEFAULT_SAMPLE_RATE)),
                "encoding": (None, encoding),
            }
            endpoint = "/audio/synthesize"
        # Serialize per device: the voice server (Dia) handles one request at a
        # time, so concurrent takes queue here rather than piling onto it. The
        # segment shows 'queued' until we actually hold the lock (on_acquire).
        from .locks import device_lock, provider_device_key
        with device_lock(provider_device_key(pm), ttl=UPSTREAM_TIMEOUT_SECONDS + 60,
                         on_acquire=lambda: _mark_generating(segment)):
            # Plain TTS carries ?model= so the agent picks the right tts service
            # when a host runs several; the Dia path needs no hint.
            params = {"model": pm.name} if endpoint == "/audio/synthesize" and pm.name else None
            up = requests.post(
                provider.tailnet_base_url.rstrip("/") + endpoint, files=fields, params=params,
                timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
            )
    except requests.RequestException as e:
        ir.status = "REQUESTED"
        ir.results = {"error": str(e)}
        ir.save(update_fields=["status", "results", "modified_on"])
        return None
    if not up.ok:
        ir.status = "REQUESTED"
        ir.results = {"upstream_status": up.status_code, "error": (up.text or "")[:300]}
        ir.save(update_fields=["status", "results", "modified_on"])
        return None

    audio = up.content
    out_ct = (up.headers.get("content-type") or "audio/wav").split(";", 1)[0]
    try:
        seconds = float(up.headers.get("x-duration-seconds") or 0) or _wav_seconds(audio)
    except (TypeError, ValueError):
        seconds = _wav_seconds(audio)
    asset = MediaAsset(
        user=user, inference_request=ir, kind=MediaAsset.OUTPUT_AUDIO,
        content_type=out_ct, size_bytes=len(audio), duration_seconds=seconds,
    )
    asset.file.save("voice.wav", ContentFile(audio), save=False)
    asset.save()
    ir.status = "PROCESSED"
    ir.audio_seconds = seconds
    ir.results = {"audio_asset_id": asset.id, "content_type": out_ct,
                  "seed": up.headers.get("x-seed")}
    ir.save(update_fields=["status", "audio_seconds", "results", "modified_on"])

    variant = Variant.objects.create(
        segment=segment, text=text, audio=asset, inference_request=ir,
        duration_seconds=seconds,
    )
    segment.selected_variant = variant
    segment.save(update_fields=["selected_variant", "modified_on"])
    return variant


def regenerate_segment(segment, *, text_override=None, seed=None):
    """Redo a segment end to end: generate a fresh take, then run the full
    pipeline (clean → ASR → trim → grade) on it. Returns the process summary."""
    from .models import Segment

    variant = generate_take(segment, text_override=text_override, seed=seed)
    if variant is None:
        segment.status = Segment.STATUS_ERROR
        segment.save(update_fields=["status", "modified_on"])
        return {"ok": False, "error": "Could not generate a new take (no voice provider?)."}
    return process_segment(segment)


# --- text → sized chunks (ported from inference-club-studio) ------------------

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
CHUNK_TARGET_WORDS = 32   # default words per segment
CHUNK_MIN_WORDS = 8
CHUNK_MAX_WORDS = 120
_CHUNK_MIN_RATIO = 0.7
_CHUNK_MAX_RATIO = 1.3


def _split_sentences(text: str) -> list[str]:
    """Sentence list from free text: strip speaker tags, split paragraphs, then
    sentences on .!? boundaries; collapse whitespace; drop blanks."""
    out = []
    for para in re.split(r"\n\s*\n", strip_speaker_tags(text).strip()):
        para = re.sub(r"\s+", " ", para).strip()
        if not para:
            continue
        out.extend(s.strip() for s in _SENTENCE_SPLIT_RE.split(para) if s.strip())
    return out


def _chunk_penalty(count, target, lo, hi) -> float:
    if lo <= count <= hi:
        return abs(count - target)
    if count < lo:
        return (lo - count) * 8 + abs(count - target)
    return (count - hi) * 6 + abs(count - target)


def split_into_segments(text: str, target_words: int = CHUNK_TARGET_WORDS) -> list[str]:
    """Split pasted text into narration-sized segments by grouping whole
    sentences toward ``target_words`` words each (dynamic programming that
    minimizes deviation, with a soft min/max around the target). Ported from
    inference-club-studio. Returns a list of segment strings."""
    try:
        target = int(target_words or CHUNK_TARGET_WORDS)
    except (TypeError, ValueError):
        target = CHUNK_TARGET_WORDS
    target = max(CHUNK_MIN_WORDS, min(CHUNK_MAX_WORDS, target))
    lo = max(CHUNK_MIN_WORDS, round(target * _CHUNK_MIN_RATIO))
    hi = min(CHUNK_MAX_WORDS, round(target * _CHUNK_MAX_RATIO))
    if hi < lo:
        hi = lo

    sentences = _split_sentences(text)
    n = len(sentences)
    if n == 0:
        return []
    prefix = [0]
    for s in sentences:
        prefix.append(prefix[-1] + len(s.split()))

    def span(a, b):
        return prefix[b] - prefix[a]

    best = [float("inf")] * (n + 1)
    nxt = [n] * (n + 1)
    best[n] = 0.0
    for start in range(n - 1, -1, -1):
        for end in range(start + 1, n + 1):
            wc = span(start, end)
            cost = _chunk_penalty(wc, target, lo, hi) + best[end]
            if cost < best[start]:
                best[start] = cost
                nxt[start] = end
            if wc > hi * 2 and end > start + 1:
                break  # no point growing a group far past the max

    groups, i = [], 0
    while i < n:
        j = nxt[i]
        groups.append(" ".join(sentences[i:j]))
        i = j
    return groups


# --- episode settings, lexicon, autopilot, voice samples, export ------------

DEFAULT_EPISODE_SETTINGS = {
    # Written form -> spoken form, applied (whole words, case-insensitive) to the
    # text Dia speaks. Grading compares the ASR against the SPOKEN form.
    "lexicon": {},
    # Dia sampling. 1.3 is the model card's default; the old hard-coded 1.8
    # drifted voice and pace between takes.
    "temperature": 1.3,
    "cfg_scale": 3.0,
    "top_p": 0.95,
    "cfg_filter_top_k": 35,
    "speed_factor": 1.0,
    # Retake policy for autopilot: up to `max_attempts` takes per segment, stop
    # at the first whose take score reaches `accept_score` (0-10).
    "max_attempts": 3,
    "accept_score": 8.5,
    # Pace sanity band (spoken words per second); outside it the take score drops.
    "min_wps": 1.8,
    "max_wps": 3.6,
    # Trim + level.
    "trim_pad": TRIM_PAD,
    "trim_gap_threshold": TRIM_GAP_THRESHOLD,
    "trim_max_gap": TRIM_MAX_GAP,
    "loudness_lufs": -16.0,
}

_FLOAT_SETTINGS = {
    "temperature": (0.1, 2.0), "cfg_scale": (1.0, 5.0), "top_p": (0.1, 1.0),
    "speed_factor": (0.5, 2.0), "accept_score": (0.0, 10.0), "min_wps": (0.5, 6.0),
    "max_wps": (0.5, 8.0), "trim_pad": (0.0, 1.0), "trim_gap_threshold": (0.1, 5.0),
    "trim_max_gap": (0.0, 3.0), "loudness_lufs": (-36.0, -8.0),
}
_INT_SETTINGS = {"cfg_filter_top_k": (1, 100), "max_attempts": (1, 8)}


def episode_settings(episode) -> dict:
    """The episode's settings merged over ``DEFAULT_EPISODE_SETTINGS``."""
    merged = dict(DEFAULT_EPISODE_SETTINGS)
    stored = getattr(episode, "settings", None) or {}
    if isinstance(stored, dict):
        merged.update({k: v for k, v in stored.items() if k in DEFAULT_EPISODE_SETTINGS})
    if merged.get("loudness_lufs") in ("", "off"):
        merged["loudness_lufs"] = None
    return merged


def validate_settings(patch) -> tuple[dict, str | None]:
    """Validate a settings PATCH. Returns ``(clean, error)``; unknown keys are
    an error so typos don't silently do nothing. ``None`` resets a key."""
    if not isinstance(patch, dict):
        return {}, "`settings` must be an object."
    clean = {}
    for k, v in patch.items():
        if k not in DEFAULT_EPISODE_SETTINGS:
            return {}, f"Unknown setting `{k}`."
        if v is None:
            clean[k] = None
            continue
        if k == "lexicon":
            if not isinstance(v, dict) or not all(
                    isinstance(a, str) and isinstance(b, str) for a, b in v.items()):
                return {}, "`lexicon` must map written text to spoken text (strings)."
            clean[k] = {a.strip(): b.strip() for a, b in v.items() if a.strip()}
            continue
        if k == "loudness_lufs" and v in ("", "off", False):
            clean[k] = "off"
            continue
        bounds = _FLOAT_SETTINGS.get(k) or _INT_SETTINGS.get(k)
        try:
            num = int(v) if k in _INT_SETTINGS else float(v)
        except (TypeError, ValueError):
            return {}, f"`{k}` must be a number."
        lo, hi = bounds
        if not lo <= num <= hi:
            return {}, f"`{k}` must be between {lo} and {hi}."
        clean[k] = num
    return clean, None


def apply_lexicon(text: str, lexicon) -> str:
    """Replace each written form with its spoken form (whole words, case-
    insensitive, longest entries first so "Hermes OTel" wins over "OTel")."""
    if not text or not isinstance(lexicon, dict) or not lexicon:
        return text
    for written in sorted(lexicon, key=len, reverse=True):
        spoken = lexicon[written]
        if not written:
            continue
        text = re.sub(rf"(?<![\w]){re.escape(written)}(?![\w])", spoken, text, flags=re.IGNORECASE)
    return text


def take_score(variant, cfg) -> dict:
    """Score a processed take 0-10: the transcript grade, minus a pace penalty
    when the spoken words-per-second falls outside ``[min_wps, max_wps]`` (Dia
    sometimes drawls, rushes, or pads a line with mumbling the ASR drops)."""
    grade = variant.grade or {}
    score = float(grade.get("score") or 0.0)
    words = variant.words or []
    dur = float(variant.duration_seconds or 0.0)
    wps = (len(words) / dur) if dur > 0 and words else 0.0
    penalty = 0.0
    if wps:
        if wps < cfg["min_wps"]:
            penalty = min(4.0, (cfg["min_wps"] - wps) * 4.0)
        elif wps > cfg["max_wps"]:
            penalty = min(4.0, (wps - cfg["max_wps"]) * 4.0)
    else:
        penalty = 5.0
    total = max(0.0, round(score - penalty, 2))
    # A dropped phrase fails the take whatever the judge said.
    cov = grade.get("coverage")
    dropped = cov is not None and (cov < COVERAGE_MIN or grade.get("missing_run", 0) > MISSING_RUN_MAX)
    if dropped:
        total = min(total, COVERAGE_CAP)
    return {"take_score": total, "grade_score": score, "wps": round(wps, 2),
            "pace_penalty": round(penalty, 2), "dropped_words": dropped,
            "accepted": total >= cfg["accept_score"] and not grade.get("should_regenerate") and not dropped}


def _seed_of(variant):
    ir = variant.inference_request
    return (ir.payload or {}).get("seed") if ir else None


def produce_segment(segment, *, attempts=None, accept=None, explore=False, seeds=None):
    """Autopilot for one segment: generate a take, run clean -> ASR -> trim ->
    grade, score it, and retake until one is accepted or ``attempts`` run out;
    the best-scoring take becomes the selected one. ``explore`` makes every
    attempt (no early stop) — used to audition several seeds of one line.
    ``seeds`` pins the seed of each attempt. Returns a summary dict."""
    from .models import Segment, Variant

    cfg = episode_settings(segment.episode)
    attempts = int(attempts or cfg["max_attempts"])
    if seeds:
        attempts = len(seeds)
    if accept is not None:
        cfg = {**cfg, "accept_score": float(accept)}
    tried = []
    for i in range(attempts):
        seed = seeds[i] if seeds else None
        variant = generate_take(segment, seed=seed)
        if variant is None:
            break
        process_segment(segment)
        variant.refresh_from_db()
        sc = take_score(variant, cfg)
        variant.grade = {**(variant.grade or {}), **sc, "attempt": i + 1, "seed": _seed_of(variant)}
        variant.save(update_fields=["grade", "modified_on"])
        tried.append((sc["take_score"], variant.id, sc["accepted"]))
        if sc["accepted"] and not explore:
            break
    if not tried:
        segment.status = Segment.STATUS_ERROR
        segment.save(update_fields=["status", "modified_on"])
        return {"ok": False, "error": "Could not generate a take (no voice provider?)."}
    best_score, best_id, best_ok = max(tried)
    segment.selected_variant = Variant.objects.get(id=best_id)
    segment.status = Segment.STATUS_READY if best_ok else Segment.STATUS_FLAGGED
    segment.save(update_fields=["selected_variant", "status", "modified_on"])
    return {"ok": True, "attempts": len(tried), "best_variant_id": best_id,
            "best_score": best_score, "accepted": best_ok, "status": segment.status}


def produce_episode(episode, *, force=False, attempts=None, accept=None):
    """Autopilot for a whole episode, segment by segment (the voice device is
    serial anyway). Skips segments that are already ``ready`` unless ``force``."""
    from .models import Segment

    results = []
    for seg in episode.segments.order_by("position", "id"):
        if seg.status == Segment.STATUS_READY and not force:
            continue
        try:
            results.append({"segment_id": seg.id,
                            **produce_segment(seg, attempts=attempts, accept=accept)})
        except Exception as e:  # one bad segment must not stop the rest
            logger.exception("produce_episode: segment %s failed", seg.id)
            seg.status = Segment.STATUS_ERROR
            seg.save(update_fields=["status", "modified_on"])
            results.append({"segment_id": seg.id, "ok": False, "error": str(e)[:200]})
    return results


def save_variant_as_voice_sample(variant, *, speaker_name, label="", make_default=False,
                                 use_for_episode=False):
    """Save a take's cleaned (StudioVoice + trimmed) audio as a voice sample, so
    every later take can clone it — the way to lock one consistent voice for an
    episode. The transcript is the line as spoken when the take graded well,
    else the ASR transcript (Dia clones best when the transcript is exact)."""
    from django.core.files.base import ContentFile
    from django.db import transaction

    from .models import MediaAsset, VoiceSample

    segment = variant.segment
    episode = segment.episode
    user = episode.user
    src = variant.cleaned_audio or variant.audio
    if src is None or not src.file:
        raise ValueError("This take has no audio yet.")
    with src.file.open("rb") as f:
        data = f.read()
    asset = MediaAsset(user=user, kind=MediaAsset.INPUT_AUDIO,
                       content_type=src.content_type or "audio/wav", size_bytes=len(data),
                       duration_seconds=variant.duration_seconds or src.duration_seconds,
                       metadata={"from_variant": variant.id})
    asset.file.save("voice-sample.wav", ContentFile(data), save=False)
    asset.save()
    asset.record_derivation([src])

    grade = variant.grade or {}
    spoken = strip_speaker_tags(variant.text or segment.text)
    good = float(grade.get("take_score", grade.get("score") or 0)) >= 9.0
    transcript = spoken if good or not (variant.transcript or "").strip() else variant.transcript
    source = VoiceSample.SOURCE_MANUAL if transcript == spoken else VoiceSample.SOURCE_STT
    speaker_name = (speaker_name or "Narrator").strip()[:120]
    with transaction.atomic():
        existing = VoiceSample.objects.filter(user=user, speaker_name=speaker_name)
        if make_default or not existing.exists():
            make_default = True
            existing.filter(is_default=True).update(is_default=False)
        sample = VoiceSample.objects.create(
            user=user, speaker_name=speaker_name, label=(label or "").strip()[:120],
            is_default=make_default, audio=asset, transcript=transcript,
            transcript_source=source, language="en", duration_seconds=asset.duration_seconds,
            metadata={"from_variant": variant.id, "seed": _seed_of(variant),
                      "episode_id": episode.id, "grade": grade},
        )
        if use_for_episode:
            episode.voice_sample = sample
            episode.save(update_fields=["voice_sample", "modified_on"])
    return sample


def export_episode_zip(episode) -> bytes:
    """A zip of the episode's selected takes — ``NN.wav`` (cleaned, trimmed,
    level-matched) in order — plus ``manifest.json`` with each segment's text,
    spoken form, duration, word timestamps, grade and seed. This is what a video
    editor (or a HyperFrames build) consumes."""
    import io
    import zipfile

    cfg = episode_settings(episode)
    manifest = {"episode": {"id": episode.id, "title": episode.title},
                "voice": {"model": episode.voice_model or "auto",
                          "sample_id": episode.voice_sample_id},
                "settings": cfg, "segments": []}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for n, seg in enumerate(episode.segments.order_by("position", "id"), start=1):
            v = seg.selected_variant
            entry = {"index": n, "segment_id": seg.id, "text": seg.text, "status": seg.status}
            asset = (v.cleaned_audio or v.audio) if v else None
            if v is not None and asset is not None and asset.file:
                name = f"{n:02d}.wav"
                with asset.file.open("rb") as f:
                    zf.writestr(name, f.read())
                entry.update({"file": name, "variant_id": v.id,
                              "spoken": strip_speaker_tags(v.text or seg.text),
                              "duration": v.duration_seconds, "words": v.words or [],
                              "transcript": v.transcript, "grade": v.grade or {},
                              "seed": _seed_of(v)})
            manifest["segments"].append(entry)
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    return buf.getvalue()
