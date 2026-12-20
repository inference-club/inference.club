"""Endless (PRD 26): every prompt the loop sends, and the parsers for replies.

All templates live here, with ``PROMPT_VERSION`` stamped on every run, so two
overnight runs with different templates can be compared the next morning
(``scripts/endless/report.py``). Change a template → bump the version.

The models never choose: the dice (``endless.py``) pick the kind of scene, how
bold it is, which stimulus cards are dealt and which idea wins. The models get
the dealt hand and do the creative and perceptual work around it.
"""

import json
import re

PROMPT_VERSION = "2026-12-20.1"

# --- stimulus deck ------------------------------------------------------------
# Suggestions the ideas model may use or ignore. Concrete and visual, about the
# picture and its world, never about particular people or brands. Dealt by the
# dice, a few per scene; their index in this list is recorded with the draw, so
# append new cards at the end rather than reordering.
DECK = [
    # camera
    "The camera drops to ground level.",
    "The camera rises slowly, looking down.",
    "A slow push in toward one small detail.",
    "The camera pulls back to reveal more of the place.",
    "The camera drifts sideways, as if walking past.",
    "A long lens: the background presses close.",
    "A wide lens: the space opens up and bends at the edges.",
    "The camera turns to look the other way.",
    "The view is framed through a doorway or window.",
    "The camera tilts up to the sky.",
    "The camera tilts down to the ground.",
    "Focus pulls from near to far.",
    "Focus pulls from far to near.",
    "The camera circles slowly around the subject.",
    "A steady, locked-off shot: only the world moves.",
    "The camera follows something that moves through the frame.",
    "An overhead view, straight down.",
    "The camera looks up from below something tall.",
    "The camera passes through a gap, an opening or foliage.",
    "The frame tightens to an extreme close-up.",
    # weather
    "Rain begins, first a few drops.",
    "The rain stops and everything glistens.",
    "Fog rolls in and softens the distance.",
    "Fog lifts and the far shapes come clear.",
    "Wind picks up; loose things start to move.",
    "Snow starts to fall.",
    "A storm gathers on the horizon.",
    "Clouds part and a shaft of sunlight lands.",
    "Heat haze makes the far air shimmer.",
    "Mist rises off water or wet ground.",
    "Hail rattles down for a moment.",
    "A rainbow appears faintly.",
    # light
    "A light source switches on.",
    "A light source switches off.",
    "Light flickers, unsteady.",
    "Long shadows stretch across the ground.",
    "Everything turns to silhouette against a bright background.",
    "Colored light spills in from out of frame.",
    "A beam of light sweeps across the scene.",
    "Dappled light moves through leaves.",
    "Light reflects off water onto a wall or ceiling.",
    "A single bright highlight catches the eye.",
    "The light goes warm, like late afternoon.",
    "The light goes cold and blue.",
    "Lightning flashes once.",
    "Lanterns, lamps or windows glow in the dusk.",
    # time
    "Time jumps ahead an hour.",
    "Time jumps to night.",
    "Time jumps to dawn.",
    "The seasons turn: leaves, frost or blossom.",
    "Time slows almost to a stop.",
    "Time speeds up, like a timelapse.",
    "Years pass: the place is older, worn, overgrown.",
    "The moment just before something happens.",
    "The moment just after something happened.",
    "Stars wheel across the sky.",
    # scale
    "Scale shift: something small fills the frame like a landscape.",
    "Scale shift: the whole place is seen as tiny.",
    "Something enormous appears in the distance.",
    "A tiny detail turns out to be very important.",
    "The view zooms out to show where this place is.",
    "The world seen at insect height.",
    "Things in the scene are not the size they should be.",
    # arrivals and departures
    "Something enters the frame from the left.",
    "Something enters the frame from the right.",
    "Something leaves the frame.",
    "A vehicle passes through.",
    "Birds take off all at once.",
    "An animal wanders in.",
    "Something falls from above.",
    "Something rises out of the ground or water.",
    "A door or gate opens.",
    "A door or gate closes.",
    "A crowd of small things gathers.",
    "A crowd of small things scatters.",
    "Something that was there has gone.",
    "A shadow passes over, cast by something unseen.",
    "Something arrives by water.",
    # reflections and surfaces
    "A reflection shows something not otherwise in view.",
    "The scene is seen in a puddle.",
    "Glass between the camera and the scene: smudges, glare, raindrops.",
    "A mirror or polished surface doubles the scene.",
    "Ripples break up a reflection.",
    "Condensation forms on a cold surface.",
    # texture and material
    "Close on rough texture: bark, stone, rust or concrete.",
    "Fabric moves in the air.",
    "Paint peels, paper curls.",
    "Smoke or steam curls through the light.",
    "Dust motes float in a beam.",
    "Something melts.",
    "Something freezes over.",
    "Moss, vines or roots creep over a surface.",
    "Something cracks.",
    "Sparks fly.",
    "Something is wet, then dries.",
    # motion
    "Everything sways gently.",
    "Something spins.",
    "Something bounces and settles.",
    "A ripple travels across a surface.",
    "Things move in a repeating rhythm.",
    "Something unfolds or opens up.",
    "Something collapses or folds away.",
    "Something floats upward.",
    "Something sinks slowly.",
    "Water flows faster, a current or a flood.",
    "Leaves or petals swirl in a gust.",
    "Machinery starts turning.",
    "Machinery grinds to a halt.",
    # place and world
    "The ground underfoot changes: sand, tiles, grass, snow.",
    "A path or road leads off into the distance.",
    "The place turns out to be inside something larger.",
    "An unexpected room behind a wall.",
    "The horizon tilts or curves.",
    "Plants grow visibly.",
    "Water level rises.",
    "Water level falls, revealing what was underneath.",
    "Signs of someone having just been here.",
    "A small fire or flame is lit.",
    "A fire goes out, leaving smoke.",
    "The colours drain to almost black and white.",
    "One colour becomes very strong.",
    "A sound source is visible: a bell, a radio, an engine, a wave.",
    "Something mechanical lights up and comes alive.",
    "A trail is left behind: footprints, wake, tyre tracks.",
]

KIND_TEXT = {
    "continue": (
        "CONTINUE: the same shot carries on from the frame. Something develops "
        "inside it; the place and the camera's point of view stay recognizably the same."
    ),
    "camera": (
        "CAMERA: the same world and moment, but the camera does something new: it "
        "moves, changes angle, height or lens, or turns to look elsewhere."
    ),
    "cut": (
        "CUT: a new shot. A different place, time or point of view that still belongs "
        "to this story. A new first picture will be painted for it."
    ),
    "callback": (
        "CALLBACK: return to something from an earlier scene (a place, a thing, a "
        "light, a motif) and bring it back changed. A new first picture will be "
        "painted with earlier frames as references."
    ),
}

BOLDNESS_TEXT = {
    "subtle": "SUBTLE: small, quiet changes. A viewer might only feel it.",
    "clear": "CLEAR: a change anyone would notice, without breaking the flow.",
    "bold": "BOLD: a big, surprising turn. Still possible from where we are.",
}

# --- look ---------------------------------------------------------------------

LOOK_SYSTEM = (
    "You look at one still frame from a video and describe exactly what is visible, "
    "plainly and concretely. Then you judge it for one purpose: how good is this as "
    "the first frame of a new video clip? Score sharpness, exposure, and whether a "
    "subject and setting are clearly readable, with no smearing, ghosting, melting, "
    "warping, heavy noise or text garbage. 100 is a crisp, well-exposed, coherent "
    "frame; 60 is soft but clearly readable. A hazy, blown-out, nearly empty or "
    "blurred frame scores under 40, even if it looks atmospheric. usable is false "
    "when a new clip could not sensibly start from this frame.\n\n"
    "Reply with ONE JSON object and nothing else:\n"
    '{"subject": "...", "setting": "...", "camera": "shot size, angle, lens feel", '
    '"light": "...", "mood": "...", "motion_hint": "what looks like it is about to move", '
    '"quality": 0-100, "usable": true or false, "problems": ["short phrases, empty if none"]}'
)


def look_text(brief: str) -> str:
    return (
        f"The video is about: {brief.strip()}\n\n"
        "This is the last frame of the most recent clip; the next clip would start "
        "from it. Describe it and score it."
    )


# --- ideate -------------------------------------------------------------------

IDEATE_SYSTEM = (
    "You are the story mind of an endless, continuous video that is made one "
    "five-second clip at a time. Each clip starts from the last frame of the one "
    "before. You propose what could happen next. Ideas must be visual and "
    "filmable in about five seconds, follow from what is on screen now, and keep "
    "the video's brief alive. Be inventive and varied: different movements, "
    "framings, scales and moods across the options. No text, captions, logos or "
    "brands in the picture; no named real people.\n\n"
    "Every option must leave the picture readable at the end of its clip, because "
    "that last frame starts the next clip. No beat may end by obscuring the frame: "
    "no fog, smoke, steam, mist or dust swallowing the view, no whiteout, blackout "
    "or fade, no flare or glare filling the frame, no extreme motion blur, no "
    "camera pushed into a surface, and not everything leaving frame so it is empty. "
    "Atmosphere is welcome as long as the subject and setting stay clearly "
    "visible.\n\n"
    "Reply with ONE JSON object and nothing else:\n"
    '{"options": [{"title": "two to five words", "beat": "one or two sentences of '
    'what happens on screen", "why": "a few words on why it is interesting"}, ...]}'
)


def _bullets(items):
    return "\n".join(f"- {i}" for i in items) if items else "- (none)"


def ideate_text(*, brief, scene_index, target, recent_beats, look, kind, boldness,
                cards, notes, avoid, count, opening=False, callbacks=None,
                recut=False) -> str:
    """The user message for the ideas model."""
    parts = [f"Brief: {brief.strip()}", f"This is scene {scene_index + 1} of {target}."]
    if opening:
        parts.append(
            "This is the opening scene. There is no picture yet: propose openings "
            "that set the place, the light and the feeling. Every option must show "
            "the brief's main subject clearly in frame. Options differ in framing, "
            "moment, distance and light, not in subject."
        )
    else:
        parts.append(
            "The brief is the spine. Most options should keep its main subject or "
            "its direct surroundings in play, and the story should make progress "
            "toward what the brief describes rather than circling."
        )
    if recut:
        parts.append(
            "The last clip ended on an unusable frame, so this scene starts from a "
            "freshly painted picture. Pick the story up again with the brief's "
            "subject clearly in view."
        )
    if recent_beats:
        parts.append("The story so far (oldest first):\n" + _bullets(recent_beats))
    if look:
        seen = {k: look.get(k) for k in ("subject", "setting", "camera", "light", "mood", "motion_hint")
                if look.get(k)}
        if seen:
            parts.append("On screen now:\n" + _bullets(f"{k}: {v}" for k, v in seen.items()))
    parts.append("The dice say what KIND of next scene this is:\n" + KIND_TEXT.get(kind, kind))
    parts.append("And how bold:\n" + BOLDNESS_TEXT.get(boldness, boldness))
    if callbacks:
        parts.append("Earlier scenes you may call back to:\n" + _bullets(callbacks))
    if cards:
        parts.append(
            "Stimulus cards dealt for this scene. Suggestions: use one or more in "
            "some options, ignore them in others:\n" + _bullets(cards)
        )
    if notes:
        parts.append("Notes from the director. Follow them:\n" + _bullets(notes))
    if avoid:
        parts.append("Do not repeat these (already done):\n" + _bullets(avoid))
    parts.append(f"Give exactly {count} different options.")
    return "\n\n".join(parts)


# --- write --------------------------------------------------------------------

_WRITE_ENDING = (
    "Its last sentence describes the final moment of the clip as a clear, sharp, "
    "well-exposed, stable composition with the subject and setting visible: that "
    "moment becomes the first frame of the next clip. Keep the look consistent "
    "throughout: no fades or transitions, no text or captions on screen."
)

WRITE_SYSTEM = (
    "You write prompts for an image-to-video model (LTX). The clip starts from a "
    "given first frame and lasts about {seconds} seconds. Write ONE flowing "
    "paragraph in present tense, 60 to 120 words: the subject, the action as it "
    "unfolds over the clip, the camera move, the light, and the sound you would "
    "hear. Describe only what is seen and heard; no titles, no lists, no "
    "camera-settings jargon. " + _WRITE_ENDING + "\n\n"
    "Reply with ONE JSON object and nothing else:\n"
    '{"video_prompt": "..."}'
)

WRITE_SYSTEM_CUT = (
    "You write prompts for a two-stage shot. First an image model paints the "
    "shot's first frame; then an image-to-video model (LTX) animates it for about "
    "{seconds} seconds.\n\n"
    "image_prompt: one paragraph, 40 to 90 words, describing a single still "
    "picture: subject, composition, setting, light, colour, style. No motion, no "
    "text in the picture.\n"
    "video_prompt: one flowing paragraph in present tense, 60 to 120 words: the "
    "action as it unfolds, the camera move, the light and the sound. "
    + _WRITE_ENDING + "\n"
    "reference_scenes: the numbers of up to 3 earlier scenes whose frames the "
    "painter should use as references (to bring back a place, a thing or a look). "
    "Only numbers from the list you are given; may be empty.\n\n"
    "Reply with ONE JSON object and nothing else:\n"
    '{"image_prompt": "...", "video_prompt": "...", "reference_scenes": [numbers]}'
)


def write_system(*, needs_image: bool, seconds: float) -> str:
    template = WRITE_SYSTEM_CUT if needs_image else WRITE_SYSTEM
    return template.replace("{seconds}", f"{seconds:g}")


def write_text(*, brief, beat, title, look, kind, style, references, recut=False) -> str:
    parts = [f"Brief: {brief.strip()}", f"Kind of scene: {kind}.",
             f"What happens ({title}): {beat}"]
    if recut:
        parts.append(
            "The previous clip ended on an unusable frame. Paint a fresh, clear first "
            "frame that carries the story on, with the brief's subject in view; use "
            "earlier scenes as references."
        )
    elif look:
        seen = {k: look.get(k) for k in ("subject", "setting", "camera", "light", "mood")
                if look.get(k)}
        if seen:
            parts.append("The first frame shows:\n" + _bullets(f"{k}: {v}" for k, v in seen.items()))
    if references:
        parts.append("Earlier scenes (number: what happened):\n" + _bullets(references))
    if style:
        parts.append(f"Visual style to keep throughout: {style}")
    return "\n\n".join(parts)


# --- refresh ------------------------------------------------------------------

# A fixed instruction for the FLUX Klein edit that restores a frame that has
# gone soft over many generations, without changing what it shows.
REFRESH_PROMPT = (
    "The same picture, restored: identical subject, composition, camera angle, "
    "colours and light, with crisp sharp detail, clean coherent shapes and natural "
    "texture. Remove blur, smearing, warping and noise. Change nothing else."
)


def reference_prompt(image_prompt: str, n_refs: int) -> str:
    """The image prompt for a cut painted with earlier frames as references."""
    if not n_refs:
        return image_prompt
    which = "the reference image" if n_refs == 1 else "the reference images"
    return (
        f"{image_prompt.strip()} Keep the places, things and look from {which} "
        "consistent where they appear; this is a new shot, not a copy."
    )


def with_style(text: str, style: str) -> str:
    text = (text or "").strip()
    style = (style or "").strip()
    if not style or style.lower() in text.lower():
        return text
    sep = "" if text.endswith((".", "!", "?")) else "."
    return f"{text}{sep} {style}".strip()


# --- tolerant parsing ---------------------------------------------------------

_THINK_RE = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S | re.I)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


def _balanced(text: str, start: int) -> str | None:
    """The bracketed span starting at ``start`` ('{' or '['), quote-aware."""
    open_ch = text[start]
    close_ch = "}" if open_ch == "{" else "]"
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def _loads(s: str):
    try:
        return json.loads(s)
    except ValueError:
        pass
    try:
        return json.loads(_TRAILING_COMMA_RE.sub(r"\1", s))
    except ValueError:
        return None


def parse_json(text):
    """The first JSON object or list in a model reply, or None. Tolerates
    thinking blocks, code fences, prose around the JSON, trailing commas and a
    reply cut off after the last complete item of a list."""
    if not isinstance(text, str) or not text.strip():
        return None
    s = _THINK_RE.sub("", text).strip()
    # An unclosed <think> (cut off mid-thought) leaves nothing useful before it.
    if "<think>" in s.lower():
        s = s[s.lower().rfind("</think>") + 8:] if "</think>" in s.lower() else s
    m = _FENCE_RE.search(s)
    candidates = [m.group(1)] if m else []
    candidates.append(s)
    for cand in candidates:
        val = _loads(cand.strip())
        if val is not None:
            return val
        for i, c in enumerate(cand):
            if c in "{[":
                span = _balanced(cand, i)
                if span:
                    val = _loads(span)
                    if val is not None:
                        return val
                break
    return None


def _clip(v, n):
    return str(v).strip()[:n] if v is not None else ""


def parse_look(text) -> dict | None:
    data = parse_json(text)
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]
    if not isinstance(data, dict):
        return None
    out = {k: _clip(data.get(k), 300) for k in
           ("subject", "setting", "camera", "light", "mood", "motion_hint")}
    q = data.get("quality")
    try:
        q = int(round(float(q)))
        out["quality"] = max(0, min(100, q))
    except (TypeError, ValueError):
        out["quality"] = None
    probs = data.get("problems")
    if isinstance(probs, str):
        probs = [probs] if probs.strip() else []
    out["problems"] = [_clip(p, 160) for p in (probs or []) if str(p).strip()][:8] \
        if isinstance(probs, list) else []
    usable = data.get("usable", True)
    if isinstance(usable, str):
        usable = usable.strip().lower() not in ("false", "no", "0")
    out["usable"] = True if usable is None else bool(usable)
    if not any(out[k] for k in ("subject", "setting")) and out["quality"] is None:
        return None
    return out


def _salvage_options(text):
    """Options from a reply whose list was cut off: every complete
    ``{...}`` object that has a beat."""
    out = []
    s = _THINK_RE.sub("", text or "")
    i = 0
    while True:
        i = s.find("{", i + 1)
        if i < 0:
            break
        span = _balanced(s, i)
        if not span:
            break
        val = _loads(span)
        if isinstance(val, dict) and (val.get("beat") or val.get("description")):
            out.append(val)
            i += len(span) - 1
    return out


def parse_options(text) -> list[dict]:
    """``[{title, beat, why}]`` from an ideas reply (possibly empty)."""
    data = parse_json(text)
    items = None
    if isinstance(data, dict):
        for key in ("options", "ideas", "beats", "items"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
    elif isinstance(data, list):
        items = data
    if items is None:
        items = _salvage_options(text)
    out, seen = [], set()
    for it in items or []:
        if isinstance(it, str):
            it = {"title": "", "beat": it}
        if not isinstance(it, dict):
            continue
        beat = _clip(it.get("beat") or it.get("description") or it.get("idea"), 600)
        if not beat or beat.lower() in seen:
            continue
        seen.add(beat.lower())
        title = _clip(it.get("title"), 80) or " ".join(beat.split()[:5])
        out.append({"title": title, "beat": beat, "why": _clip(it.get("why"), 240)})
    return out


def parse_write(text, *, needs_image: bool, allowed_refs) -> dict | None:
    data = parse_json(text)
    if isinstance(data, list) and data and isinstance(data[0], dict):
        data = data[0]
    if not isinstance(data, dict):
        return None
    video = _clip(data.get("video_prompt") or data.get("prompt"), 3000)
    image = _clip(data.get("image_prompt"), 2000)
    if not video or (needs_image and not image):
        return None
    refs = []
    raw = data.get("reference_scenes") or []
    if isinstance(raw, (int, str)):
        raw = [raw]
    allowed = set(allowed_refs or [])
    for r in raw if isinstance(raw, list) else []:
        try:
            n = int(str(r).strip().lstrip("#"))
        except ValueError:
            continue
        # The model sees 1-based scene numbers; store 0-based indexes.
        idx = n - 1
        if idx in allowed and idx not in refs:
            refs.append(idx)
    return {"video_prompt": video, "image_prompt": image if needs_image else "",
            "reference_scenes": refs[:3]}
