"""Endless (PRD 26): a video that swallows its own tail.

One picture becomes a five-second clip; the clip's last frame is looked at, the
dice deal what kind of thing happens next, a language model proposes many
ideas, the dice pick one, it is written as a prompt, and the frame (as is,
restored, or a freshly painted cut) becomes the first frame of the next clip.
Then again, until the run has made its target number of scenes.

How the work is split (see docs/prd/26-endless-video.md):

- **Models** do the creative and perceptual work: look, ideate, write, paint,
  film. Every call is an ordinary async job (``jobs.enqueue_job``), so it
  queues for a GPU like everything else and is a normal request in the library.
- **Python ``random``** makes every choice: kind of scene, boldness, cards,
  which idea wins, clip seeds. Each scene has its own RNG seeded from the run's
  seed and the scene index, and every draw is stored on the scene.
- **This state machine** orders the work. ``advance(run_id)`` does the next
  small thing and returns; it never waits for a GPU. The job hook
  (``on_job_finished``) and a beat tick (``tick``) call it again.

Durability: a short cache lease per run keeps two workers from advancing the
same run; a step row and its job are created in one transaction (with the step
id as the job's idempotency key), so a redelivered advance finds the step and
waits instead of asking twice.
"""

import copy
import logging
import os
import random
import secrets
import subprocess
import tempfile
import time

from django.conf import settings as dj_settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from . import endless_prompts as P
from .endless_models import EndlessScene, EndlessStep, EndlessVideo

logger = logging.getLogger("django")

# --- settings -----------------------------------------------------------------

DEFAULT_SETTINGS = {
    "models": {"language": "", "vision": "", "image": "", "video": "ltx-2.5"},
    "clip": {"seconds": 5, "width": 1024, "height": 576, "fps": 24,
             "quality": "fast", "steps": None, "guidance": None, "image_strength": None,
             "negative_prompt": ""},
    "image": {"steps": None, "guidance": None},
    "ideas": {"count": 20, "temperature": 1.15, "top_p": 0.95},
    "writing": {"temperature": 0.6},
    "dice": {"continue": 55, "camera": 22, "cut": 13, "callback": 10,
             "subtle": 35, "clear": 45, "bold": 20, "cards": 3},
    "refresh": {"policy": "auto", "threshold": 70, "every": 4, "recut_below": 45},
    "style": "",
}

KINDS = ("continue", "camera", "cut", "callback")
BOLDNESS = ("subtle", "clear", "bold")
REFRESH_POLICIES = ("never", "auto", "every_n", "always")
CARRIED_KINDS = ("continue", "camera")

MAX_SCENES_PER_REQUEST = 500
MAX_TARGET_SCENES = 5000
MAX_BRIEF = 4000
MAX_NOTE = 500
MAX_NOTES = 100
RECENT_BEATS = 12
RECUT_REFERENCES = 2  # recent good frames a forced re-cut paints from
MAX_AVOID = 40
MAX_REFERENCES = 3
CALLBACK_MIN_SCENES = 4
FAILS_TO_STOP = 3
STEP_ATTEMPTS = 2  # a step that still fails after the job queue's retries gets one fresh try
MAX_EVENTS = 100
# Pictures are never larger than this (the FLUX host falls over above it).
MAX_IMAGE_LONG, MAX_IMAGE_SHORT = 1344, 768

LEASE_SECONDS = 300
ASSEMBLE_LEASE_SECONDS = 3600
FFMPEG_TIMEOUT = 1800

# (min, max) per numeric setting; None in the default means "model default".
_RANGES = {
    ("clip", "seconds"): (2, 10, float),
    ("clip", "width"): (256, 1920, int),
    ("clip", "height"): (256, 1920, int),
    ("clip", "fps"): (8, 60, int),
    ("clip", "steps"): (1, 100, int),
    ("clip", "guidance"): (0, 30, float),
    ("clip", "image_strength"): (0, 1, float),
    ("image", "steps"): (1, 100, int),
    ("image", "guidance"): (0, 30, float),
    ("ideas", "count"): (3, 40, int),
    ("ideas", "temperature"): (0, 2, float),
    ("ideas", "top_p"): (0.05, 1, float),
    ("writing", "temperature"): (0, 2, float),
    ("refresh", "threshold"): (0, 100, int),
    ("refresh", "every"): (1, 100, int),
    ("refresh", "recut_below"): (0, 100, int),
    ("dice", "cards"): (0, 8, int),
    **{("dice", k): (0, 1000, int) for k in (*KINDS, *BOLDNESS)},
}
_STRINGS = {
    ("models", "language"): 255, ("models", "vision"): 255, ("models", "image"): 255,
    ("models", "video"): 255, ("clip", "negative_prompt"): 2000,
}
_NULLABLE = {("clip", "steps"), ("clip", "guidance"), ("clip", "image_strength"),
             ("image", "steps"), ("image", "guidance")}


class EndlessError(ValueError):
    """A request the engine can't accept, with a message for a person."""


def default_settings() -> dict:
    return copy.deepcopy(DEFAULT_SETTINGS)


def validate_settings(raw) -> dict:
    """Defaults merged with ``raw``. Unknown keys are rejected; numbers are
    range-checked and coerced. Raises ``EndlessError``."""
    out = default_settings()
    if raw in (None, ""):
        return out
    if not isinstance(raw, dict):
        raise EndlessError("`settings` must be an object.")
    for group, value in raw.items():
        if group not in DEFAULT_SETTINGS:
            raise EndlessError(f"Unknown setting `{group}`.")
        if group == "style":
            if value is None:
                value = ""
            if not isinstance(value, str) or len(value) > 1000:
                raise EndlessError("`style` must be text of at most 1000 characters.")
            out["style"] = value.strip()
            continue
        if not isinstance(value, dict):
            raise EndlessError(f"`{group}` must be an object.")
        for key, v in value.items():
            if key not in DEFAULT_SETTINGS[group]:
                raise EndlessError(f"Unknown setting `{group}.{key}`.")
            out[group][key] = _check_value(group, key, v)
    if sum(out["dice"][k] for k in KINDS) <= 0:
        raise EndlessError("At least one of the scene-kind weights must be above 0.")
    if sum(out["dice"][k] for k in BOLDNESS) <= 0:
        raise EndlessError("At least one of the boldness weights must be above 0.")
    return out


def _check_value(group, key, v):
    name = f"{group}.{key}"
    if (group, key) in _STRINGS:
        if v is None:
            v = ""
        if not isinstance(v, str) or len(v) > _STRINGS[(group, key)]:
            raise EndlessError(f"`{name}` must be text.")
        return v.strip()
    if (group, key) == ("clip", "quality"):
        if v not in ("fast", "hq"):
            raise EndlessError("`clip.quality` must be `fast` or `hq`.")
        return v
    if (group, key) == ("refresh", "policy"):
        if v not in REFRESH_POLICIES:
            raise EndlessError(f"`refresh.policy` must be one of {', '.join(REFRESH_POLICIES)}.")
        return v
    lo, hi, typ = _RANGES[(group, key)]
    if v is None or v == "":
        if (group, key) in _NULLABLE:
            return None
        raise EndlessError(f"`{name}` is required.")
    if isinstance(v, bool):
        raise EndlessError(f"`{name}` must be a number.")
    try:
        num = float(v)
    except (TypeError, ValueError):
        raise EndlessError(f"`{name}` must be a number.") from None
    if typ is int and num != int(num):
        raise EndlessError(f"`{name}` must be a whole number.")
    if not (lo <= num <= hi):
        raise EndlessError(f"`{name}` must be between {lo:g} and {hi:g}.")
    return int(num) if typ is int else num


def image_size(cfg) -> tuple[int, int]:
    """The picture size for a frame: the clip's size scaled down to fit inside
    1344x768 (768x1344 for a portrait clip), in multiples of 16."""
    w, h = cfg["clip"]["width"], cfg["clip"]["height"]
    box_w, box_h = (MAX_IMAGE_LONG, MAX_IMAGE_SHORT) if w >= h else (MAX_IMAGE_SHORT, MAX_IMAGE_LONG)
    scale = min(1.0, box_w / w, box_h / h)
    return max(16, int(w * scale) // 16 * 16), max(16, int(h * scale) // 16 * 16)


# --- dice ---------------------------------------------------------------------


def scene_rng(run_seed, index, purpose="") -> tuple[random.Random, str]:
    """The RNG for one scene (and one purpose within it). A string seed is
    hashed deterministically by ``random``, so the same run seed always deals
    the same hand, on any machine."""
    key = f"{run_seed}:{index}" + (f":{purpose}" if purpose else "")
    return random.Random(key), key


def _weighted(rng, weights: dict):
    """(choice, draw) — one ``rng.random()`` spread over the weights in order."""
    total = sum(weights.values())
    r = rng.random()
    x = r * total
    for name, w in weights.items():
        if x < w:
            return name, r
        x -= w
    return next(reversed(weights)), r  # float edge: the last one


def roll_dice(cfg, run_seed, index, *, done_scenes, previous_kind, forced=None) -> dict:
    """Draw kind, boldness and cards for scene ``index``. No model involved.

    ``callback`` needs CALLBACK_MIN_SCENES finished scenes to call back to; a
    ``cut`` never follows a ``cut``. ``forced`` (an opening, or a start picture)
    fixes the kind but the rest is still drawn, so every scene's draws are
    recorded the same way."""
    rng, key = scene_rng(run_seed, index)
    dice = cfg["dice"]
    weights = {k: dice[k] for k in KINDS}
    if done_scenes < CALLBACK_MIN_SCENES:
        weights["callback"] = 0
    if previous_kind == "cut":
        weights["cut"] = 0
    weights = {k: w for k, w in weights.items() if w > 0}
    if not weights:
        weights = {"continue": 1}
    kind, r_kind = _weighted(rng, weights)
    bold_w = {k: dice[k] for k in BOLDNESS if dice[k] > 0}
    boldness, r_bold = _weighted(rng, bold_w)
    k = min(dice["cards"], len(P.DECK))
    card_idx = rng.sample(range(len(P.DECK)), k) if k else []
    if forced:
        kind = forced[1]
    return {
        "kind": kind,
        "boldness": boldness,
        "cards": [P.DECK[i] for i in card_idx],
        "draw": {
            "seed": key,
            "weights": {"kind": weights, "boldness": bold_w},
            "draws": {"kind": r_kind, "boldness": r_bold, "cards": card_idx},
            "forced": forced[0] if forced else None,
        },
    }


def pick_index(run_seed, index, count) -> tuple[int, str]:
    rng, key = scene_rng(run_seed, index, "pick")
    return rng.randrange(count), key


def clip_seed(run_seed, index, purpose="clip") -> int:
    rng, _ = scene_rng(run_seed, index, purpose)
    return rng.randrange(2**31)


# --- small helpers --------------------------------------------------------------


def _now():
    return timezone.now()


def _event(run, message, **extra):
    """Append to the run's short event log (kept to the last MAX_EVENTS)."""
    state = run.state or {}
    events = list(state.get("events") or [])
    events.append({"at": _now().isoformat(), "message": message[:500], **extra})
    state["events"] = events[-MAX_EVENTS:]
    run.state = state


def _save_state(run):
    EndlessVideo.objects.filter(id=run.id).update(state=run.state, modified_on=_now())


def _resolve_asset_ref(user, ref, *, kinds=None, label="asset"):
    """A MediaAsset from ``asset:<public_id>`` (or a bare public id) that
    ``user`` may read; raises EndlessError."""
    from .models import MediaAsset

    ref = (str(ref or "")).strip()
    if ref.startswith("asset:"):
        ref = ref[len("asset:"):]
    if not ref:
        raise EndlessError(f"`{label}` must be an asset reference like asset:<id>.")
    asset = MediaAsset.objects.filter(public_id=ref).select_related("inference_request").first()
    if asset is None or not asset.is_visible_to(user) or not asset.file:
        raise EndlessError(f"`{label}`: asset '{ref}' not found.")
    if kinds and asset.kind not in kinds:
        raise EndlessError(f"`{label}` is not the right kind of media.")
    return asset


def _active_scene(run):
    return run.scenes.filter(status__in=[EndlessScene.PENDING, EndlessScene.RUNNING]) \
        .order_by("index").first()


def _prev_frame(run, index):
    """The last good frame before scene ``index``: the newest finished scene's
    last frame, else the start picture. Failed scenes are skipped over."""
    from .models import MediaAsset

    s = (run.scenes.filter(index__lt=index, status=EndlessScene.DONE, last_frame__isnull=False)
         .select_related("last_frame").order_by("-index").first())
    if s is not None:
        return s.last_frame
    sid = (run.state or {}).get("start_image_id")
    return MediaAsset.objects.filter(id=sid).first() if sid else None


def _llm_text(results) -> str:
    if not isinstance(results, dict):
        return ""
    for ch in results.get("choices") or []:
        if isinstance(ch, dict):
            msg = ch.get("message")
            if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                return msg["content"]
            if isinstance(ch.get("text"), str):
                return ch["text"]
    return ""


def _trim(text, n=4000):
    text = text or ""
    return text if len(text) <= n else text[:n] + "…"


# --- models ---------------------------------------------------------------------


def _auto_vision_model(user) -> str:
    """The first reachable chat model whose catalog entry says it reads
    images, own nodes first; '' if none."""
    from .models import ProviderModel
    from .openai_views import _model_accessible, _model_caps, _model_slug
    from .serializers import _user_real_github_login

    login = _user_real_github_login(user)
    rows = list(
        ProviderModel.objects.filter(
            is_active=True, provider__is_active=True, provider__accepting_requests=True,
            service__service_type="llm",
        ).exclude(provider__tailnet_hostname="")
        .select_related("provider", "service", "catalog_model")
    )
    rows.sort(key=lambda pm: pm.provider.user_id != user.id)
    for pm in rows:
        try:
            if ("image" in (_model_caps(pm).get("input_modalities") or [])
                    and pm.provider.is_online and _model_accessible(pm, user, login)):
                return _model_slug(pm)
        except Exception:  # noqa: BLE001 - a half-registered row must not stop the run
            continue
    return ""


_ROLE_TYPE = {"language": "", "vision": "", "image": "image", "video": "video"}


def model_for(run_or_user, cfg, role) -> str:
    """The model a role uses: the one named in settings when it is reachable,
    else the first reachable one for that kind of work (a vision-capable chat
    model for ``vision``). When nothing is reachable the named model is kept,
    so the job waits in the queue for it to come online."""
    from .jobs import auto_model_for
    from .openai_views import _find_provider_for_model

    user = getattr(run_or_user, "user", run_or_user)
    wanted = (cfg.get("models") or {}).get(role) or ""
    stype = _ROLE_TYPE[role]
    if wanted and _find_provider_for_model(user, wanted, service_type=stype or None):
        return wanted
    found = ""
    if role == "vision":
        found = _auto_vision_model(user)
    found = found or auto_model_for(user, stype)
    return found or wanted


# --- start / queue ------------------------------------------------------------


def _title_from(brief: str) -> str:
    words = brief.split()
    t = " ".join(words[:8])
    return (t + ("…" if len(words) > 8 else ""))[:200]


def _parse_seed(seed):
    if seed in (None, ""):
        return secrets.randbits(63)
    if isinstance(seed, bool):
        raise EndlessError("`seed` must be a whole number.")
    try:
        n = int(str(seed).strip())
    except ValueError:
        raise EndlessError("`seed` must be a whole number.") from None
    if not (0 <= n < 2**63):
        raise EndlessError("`seed` must be between 0 and 2^63-1.")
    return n


def _parse_scenes(scenes, label="scenes"):
    if isinstance(scenes, bool):
        raise EndlessError(f"`{label}` must be a whole number.")
    try:
        n = int(scenes)
    except (TypeError, ValueError):
        raise EndlessError(f"`{label}` must be a whole number.") from None
    if not (1 <= n <= MAX_SCENES_PER_REQUEST):
        raise EndlessError(f"`{label}` must be between 1 and {MAX_SCENES_PER_REQUEST}.")
    return n


def start(user, *, brief, title="", scenes=12, start_image="", seed=None, settings=None):
    """Make a run and put it in the member's queue. Returns the EndlessVideo."""
    from .models import DEFAULT_VISIBILITY, MediaAsset

    brief = (brief or "").strip() if isinstance(brief, str) else ""
    if not brief:
        raise EndlessError("`brief` is required.")
    if len(brief) > MAX_BRIEF:
        raise EndlessError(f"`brief` is longer than {MAX_BRIEF} characters.")
    if title is not None and not isinstance(title, str):
        raise EndlessError("`title` must be text.")
    n = _parse_scenes(12 if scenes in (None, "") else scenes)
    cfg = validate_settings(settings)
    seed = _parse_seed(seed)
    state = {"events": [], "failures_in_row": 0}
    if start_image:
        asset = _resolve_asset_ref(user, start_image, label="start_image",
                                   kinds=(MediaAsset.OUTPUT_IMAGE, MediaAsset.INPUT_IMAGE))
        state["start_image_id"] = asset.id
    visibility = getattr(user, "default_request_visibility", "") or DEFAULT_VISIBILITY
    run = EndlessVideo(
        user=user, title=((title or "").strip() or _title_from(brief))[:200], brief=brief,
        target_scenes=n, seed=seed, settings=cfg, prompt_version=P.PROMPT_VERSION,
        state=state, visibility=visibility, status=EndlessVideo.QUEUED,
    )
    _event(run, f"Made, {n} scenes asked for.")
    run.save()
    promote(user)
    run.refresh_from_db()
    return run


def promote(user):
    """Start the member's oldest queued run if none is running. One run per
    member runs at a time; the rest wait in the order they were made."""
    started = None
    with transaction.atomic():
        rows = list(
            EndlessVideo.objects.select_for_update()
            .filter(user=user, status__in=[EndlessVideo.RUNNING, EndlessVideo.QUEUED])
            .order_by("created_on", "id")
        )
        if any(r.status == EndlessVideo.RUNNING for r in rows):
            return None
        nxt = next((r for r in rows if r.status == EndlessVideo.QUEUED), None)
        if nxt is None:
            return None
        nxt.status = EndlessVideo.RUNNING
        if nxt.started_at is None:
            nxt.started_at = _now()
        nxt.finished_at = None
        _event(nxt, "Started.")
        nxt.save(update_fields=["status", "started_at", "finished_at", "state", "modified_on"])
        started = nxt
    kick(started.id)
    return started


def _set_status(run, status, *, from_statuses, message=None, error=None, finished=False):
    """Move ``run`` to ``status`` only if it is still in one of
    ``from_statuses`` (the API may have changed it meanwhile)."""
    run.refresh_from_db(fields=["status", "state"])
    if run.status not in from_statuses:
        return False
    if message:
        _event(run, message)
    if error is not None:
        run.state["error"] = error
    fields = {"status": status, "state": run.state, "modified_on": _now()}
    if finished:
        fields["finished_at"] = _now()
    n = EndlessVideo.objects.filter(id=run.id, status__in=from_statuses).update(**fields)
    if n:
        run.status = status
    return bool(n)


# --- kicking --------------------------------------------------------------------


def _eager() -> bool:
    from .jobs import async_enabled

    return not async_enabled() or bool(getattr(dj_settings, "CELERY_TASK_ALWAYS_EAGER", False))


def kick(run_id):
    """Advance ``run_id`` soon: on a worker after this transaction commits, or
    right here when there is no broker (tests, eager dev)."""
    if _eager():
        advance(run_id)
        return

    def _send():
        try:
            from .tasks import advance_endless
            advance_endless.delay(run_id)
        except Exception:
            logger.warning("endless: kick failed for run %s; the beat tick will pick it up",
                           run_id, exc_info=True)

    transaction.on_commit(_send)


def on_job_finished(job):
    """The job queue's hook: a job finished (or was re-queued); if it belongs
    to an Endless step, advance that run."""
    step = EndlessStep.objects.filter(job_id=job.id).select_related("scene").first()
    if step is not None:
        kick(step.scene.video_id)


def tick():
    """Beat safety net: start runs whose turn has come and re-advance runs that
    have gone quiet (a lost hook, a worker restart)."""
    from django.contrib.auth import get_user_model

    for uid in (EndlessVideo.objects.filter(status=EndlessVideo.QUEUED).order_by()
                .values_list("user_id", flat=True).distinct()):
        u = get_user_model().objects.filter(id=uid).first()
        if u is not None:
            promote(u)
    ids = set(EndlessVideo.objects.filter(status=EndlessVideo.RUNNING).values_list("id", flat=True))
    ids |= set(
        EndlessStep.objects.filter(
            status=EndlessStep.RUNNING,
            scene__video__status__in=[EndlessVideo.PAUSED, EndlessVideo.STOPPED],
        ).values_list("scene__video_id", flat=True)
    )
    for rid in ids:
        kick(rid)
    return len(ids)


# --- advance ------------------------------------------------------------------


def _lease_key(run_id):
    return f"endless:advance:{run_id}"


def _dirty_key(run_id):
    return f"endless:dirty:{run_id}"


def advance(run_id):
    """Do the next small things for a run, then return. Never raises.

    One advancer per run at a time (cache lease). A call that finds the lease
    taken marks the run dirty instead, and the holder goes round once more
    before letting go, so a job that finished mid-advance is never missed."""
    if not cache.add(_lease_key(run_id), 1, timeout=LEASE_SECONDS):
        cache.set(_dirty_key(run_id), 1, timeout=LEASE_SECONDS)
        return
    try:
        for _ in range(5):
            cache.delete(_dirty_key(run_id))
            try:
                _advance(run_id)
            except Exception as e:  # noqa: BLE001 - a bug must not strand the run silently
                logger.exception("endless: advancing run %s failed", run_id)
                _note_crash(run_id, e)
            if not cache.get(_dirty_key(run_id)):
                break
    finally:
        cache.delete(_lease_key(run_id))


def _note_crash(run_id, exc):
    run = EndlessVideo.objects.filter(id=run_id).first()
    if run is None:
        return
    st = run.state or {}
    st["crashes"] = int(st.get("crashes") or 0) + 1
    run.state = st
    _event(run, f"Internal error: {type(exc).__name__}: {str(exc)[:200]}")
    _save_state(run)
    if st["crashes"] >= 5:
        _set_status(run, EndlessVideo.ERROR, from_statuses=[EndlessVideo.RUNNING],
                    error="The run kept hitting an internal error.", finished=True,
                    message="Stopped after repeated internal errors.")
        promote(run.user)


def _advance(run_id):
    run = EndlessVideo.objects.select_related("user").filter(id=run_id).first()
    if run is None:
        return
    for _ in range(60):
        run.refresh_from_db()
        if not _step_once(run):
            break


def _step_once(run) -> bool:
    """Do one thing. True when there may be more to do right away."""
    scene = _active_scene(run)
    if scene is not None:
        step = scene.steps.order_by("-id").first()
        if step is not None and step.status == EndlessStep.RUNNING:
            if step.kind == "last_frame":
                if run.status not in (EndlessVideo.RUNNING, EndlessVideo.PAUSED,
                                      EndlessVideo.STOPPED):
                    return False
                _run_last_frame(run, scene, step)
                return True
            if step.job_id is None:
                _close_step(step, ok=False, error="The request behind this step was deleted.")
                return True
            job = step.job
            if job.status not in ("PROCESSED", "FAILED", "CANCELED"):
                return False  # its job is still queued or running
            _harvest(run, scene, step, job)
            return True
    if run.status != EndlessVideo.RUNNING:
        return False
    if scene is None:
        done = run.scenes.filter(status=EndlessScene.DONE).count()
        if done >= run.target_scenes:
            if _set_status(run, EndlessVideo.DONE, from_statuses=[EndlessVideo.RUNNING],
                           message=f"Done: {done} scenes.", finished=True):
                promote(run.user)
            return False
        _new_scene(run)
        return True
    return _next_action(run, scene)


def _new_scene(run):
    cfg = run.settings or default_settings()
    last = run.scenes.order_by("-index").first()
    index = (last.index + 1) if last else 0
    prev = _prev_frame(run, index)
    done = run.scenes.filter(status=EndlessScene.DONE).count()
    forced = None
    if prev is None:
        forced = ("opening", "cut")
    elif index == 0:
        forced = ("start_image", "continue")
    hand = roll_dice(cfg, run.seed, index, done_scenes=done,
                     previous_kind=last.kind if last else None, forced=forced)
    scene = EndlessScene(
        video=run, index=index, status=EndlessScene.PENDING, kind=hand["kind"],
        boldness=hand["boldness"], cards=hand["cards"], draw=hand["draw"],
    )
    if prev is None:
        scene.frame_source = "generated"
    elif hand["kind"] in CARRIED_KINDS:
        scene.start_frame = prev
        scene.frame_source = "carried"
    else:
        scene.frame_source = "cut"
    scene.save()
    if index == 0 and prev is not None and run.cover_id is None:
        EndlessVideo.objects.filter(id=run.id).update(cover=prev)
    return scene


def _steps(scene, kind):
    return [s for s in scene.steps.all() if s.kind == kind]


def _failed(steps):
    return sum(1 for s in steps if s.status == EndlessStep.FAILED)


def _soft(scene) -> dict:
    return (scene.draw or {}).get("soft") or {}


def _mark_soft(scene, phase, reason):
    draw = dict(scene.draw or {})
    soft = dict(draw.get("soft") or {})
    soft[phase] = reason
    draw["soft"] = soft
    scene.draw = draw
    scene.save(update_fields=["draw", "modified_on"])


def _next_action(run, scene) -> bool:
    """Start the scene's next step (or finish it). Phases in order: look,
    ideate (+ pick), write, frame / refresh, film, last frame."""
    cfg = run.settings or default_settings()
    if scene.status == EndlessScene.PENDING:
        scene.status = EndlessScene.RUNNING
        scene.started_at = _now()
        scene.save(update_fields=["status", "started_at", "modified_on"])

    opening = (scene.draw or {}).get("forced") == "opening"
    soft = _soft(scene)

    # 1. look at the last good frame
    if not opening and not scene.look and "look" not in soft:
        steps = _steps(scene, "look")
        if _failed(steps) >= STEP_ATTEMPTS:
            _mark_soft(scene, "look", "The frame could not be read; carrying on without a look.")
            _event(run, f"Scene {scene.index + 1}: carried on without a look.", scene=scene.index)
            return True
        _start_look(run, scene, cfg, attempt=len(steps) + 1)
        return True

    # 1b. a frame beyond a touch-up becomes a cut (decided once, recorded)
    if not opening and scene.picked is None:
        _decide_recut(run, scene, cfg)

    # 2. ideate, then the dice pick one
    if scene.picked is None:
        steps = _steps(scene, "ideate")
        if _failed(steps) >= STEP_ATTEMPTS:
            return _fail_scene(run, scene, "No usable ideas came back.")
        _start_ideate(run, scene, cfg, attempt=len(steps) + 1)
        return True

    needs_image = scene.frame_source in ("generated", "cut")

    # 3. write the prompt(s)
    if not scene.video_prompt:
        steps = _steps(scene, "write")
        if _failed(steps) >= STEP_ATTEMPTS:
            beat = scene.beat
            scene.video_prompt = P.with_style(beat, cfg.get("style"))
            if needs_image:
                scene.image_prompt = P.with_style(beat, cfg.get("style"))
            scene.save(update_fields=["video_prompt", "image_prompt", "modified_on"])
            _mark_soft(scene, "write", "The writer's reply was unusable; the beat is the prompt.")
            if scene.kind == "callback":
                _fallback_reference(run, scene)
            elif _is_recut(scene):
                _recut_reference(run, scene, cfg)
            return True
        _start_write(run, scene, cfg, attempt=len(steps) + 1)
        return True

    # 4. the first frame
    if needs_image and scene.start_frame_id is None:
        steps = _steps(scene, "frame")
        if _failed(steps) >= STEP_ATTEMPTS:
            return _fail_scene(run, scene, "The first frame could not be painted.")
        _start_frame(run, scene, cfg, attempt=len(steps) + 1)
        return True
    if not needs_image and _wants_refresh(run, scene, cfg) and scene.refreshed_from_id is None \
            and "refresh" not in _soft(scene):
        steps = _steps(scene, "refresh")
        if _failed(steps) >= STEP_ATTEMPTS:
            _mark_soft(scene, "refresh", "The refresh failed; the frame is used as it is.")
            return True
        _start_refresh(run, scene, cfg, attempt=len(steps) + 1)
        return True

    # 5. film
    if scene.clip_id is None:
        steps = _steps(scene, "film")
        if _failed(steps) >= STEP_ATTEMPTS:
            return _fail_scene(run, scene, "The clip could not be made.")
        _start_film(run, scene, cfg, attempt=len(steps) + 1)
        return True

    # 6. last frame (local, on this worker)
    if scene.last_frame_id is None:
        steps = _steps(scene, "last_frame")
        if _failed(steps) >= STEP_ATTEMPTS:
            return _fail_scene(run, scene, "The clip's last frame could not be read.")
        step = EndlessStep.objects.create(scene=scene, kind="last_frame",
                                          attempt=len(steps) + 1, started_at=_now())
        _run_last_frame(run, scene, step)
        return True

    _finish_scene(run, scene)
    return True


def _is_recut(scene) -> bool:
    return (scene.draw or {}).get("forced") == "unusable_frame"


def _decide_recut(run, scene, cfg):
    """Once, after the look: when the frame is beyond a touch-up (quality under
    ``refresh.recut_below``, or the look calls it unusable), a carried scene
    becomes a ``cut`` whatever the dice drew, so a fresh picture is painted instead of
    carrying a ruined one forward. This overrides "never two cuts in a row"."""
    draw = scene.draw or {}
    if "recut" in draw:
        return
    look = scene.look or {}
    quality = look.get("quality")
    usable = look.get("usable", True) is not False
    below = cfg["refresh"].get("recut_below", DEFAULT_SETTINGS["refresh"]["recut_below"])
    fire = bool(look) and (not usable or (quality is not None and quality < below))
    draw = dict(draw)
    # A cut or callback paints a fresh first frame anyway; only a carried
    # frame needs the override.
    applied = fire and scene.kind in CARRIED_KINDS
    draw["recut"] = {"quality": quality, "usable": usable, "below": below, "fire": fire,
                     "applied": applied, "kind": scene.kind}
    update = ["draw", "modified_on"]
    if applied:
        draw["forced"] = "unusable_frame"
        scene.kind = "cut"
        scene.frame_source = "cut"
        scene.start_frame = None
        update += ["kind", "frame_source", "start_frame"]
        reason = "unusable" if not usable else f"quality {quality}"
        _event(run, f"Scene {scene.index + 1}: the last frame is beyond a touch-up ({reason}); "
                    "painting a fresh one.", scene=scene.index)
        _save_state(run)
    scene.draw = draw
    scene.save(update_fields=update)


def _good_reference(scene, cfg) -> bool:
    """Whether a finished scene's frame is a good picture to paint from: a
    painted or restored first frame, or a carried one the look scored well."""
    if scene.frame_source in ("generated", "cut", "refreshed"):
        return True
    look = scene.look or {}
    if look.get("usable") is False:
        return False
    q = look.get("quality")
    return q is None or q >= cfg["refresh"]["threshold"]


def _recut_reference(run, scene, cfg):
    """A forced re-cut always paints from real earlier frames: when the writer
    named none, the most recent good scenes are used."""
    if scene.reference_scenes:
        return
    pool = [s.index for s in _reference_scenes(run, scene, good_only=cfg)]
    picked = pool[-RECUT_REFERENCES:]
    if not picked:
        return
    scene.reference_scenes = picked
    draw = dict(scene.draw or {})
    draw["reference"] = {"pool": pool, "picked": picked, "rule": "most_recent_good"}
    scene.draw = draw
    scene.save(update_fields=["reference_scenes", "draw", "modified_on"])


def _wants_refresh(run, scene, cfg) -> bool:
    """Decide once (after the look) whether a carried frame gets restored;
    the decision is stored with the draws."""
    draw = scene.draw or {}
    if "refresh" in draw:
        return bool(draw["refresh"].get("fire"))
    pol = cfg["refresh"]
    quality = (scene.look or {}).get("quality")
    policy = pol["policy"]
    if policy == "always":
        fire = True
    elif policy == "every_n":
        fire = scene.index > 0 and scene.index % pol["every"] == 0
    elif policy == "auto":
        fire = quality is not None and quality < pol["threshold"]
    else:
        fire = False
    draw = dict(draw)
    draw["refresh"] = {"policy": policy, "quality": quality, "threshold": pol["threshold"],
                       "every": pol["every"], "fire": fire}
    scene.draw = draw
    scene.save(update_fields=["draw", "modified_on"])
    return fire


def _fail_scene(run, scene, message) -> bool:
    scene.status = EndlessScene.FAILED
    scene.error = message
    scene.finished_at = _now()
    scene.save(update_fields=["status", "error", "finished_at", "modified_on"])
    run.refresh_from_db(fields=["state"])
    st = run.state or {}
    st["failures_in_row"] = int(st.get("failures_in_row") or 0) + 1
    run.state = st
    _event(run, f"Scene {scene.index + 1} failed: {message} Skipping forward.", scene=scene.index)
    _save_state(run)
    if st["failures_in_row"] >= FAILS_TO_STOP:
        if _set_status(run, EndlessVideo.ERROR,
                       from_statuses=[EndlessVideo.RUNNING, EndlessVideo.PAUSED],
                       error=f"{FAILS_TO_STOP} scenes in a row failed. Last: {message}",
                       message=f"Stopped: {FAILS_TO_STOP} scenes in a row failed.",
                       finished=True):
            promote(run.user)
        return False
    return True


def _finish_scene(run, scene):
    scene.status = EndlessScene.DONE
    scene.finished_at = _now()
    scene.save(update_fields=["status", "finished_at", "modified_on"])
    run.refresh_from_db(fields=["state", "cover"])
    st = run.state or {}
    st["failures_in_row"] = 0
    run.state = st
    _event(run, f"Scene {scene.index + 1} done.", scene=scene.index)
    _save_state(run)


# --- steps ----------------------------------------------------------------------


def _close_step(step, *, ok, error="", **detail):
    d = dict(step.detail or {})
    d.update(detail)
    if error:
        d["error"] = error[:1000]
    step.detail = d
    step.status = EndlessStep.DONE if ok else EndlessStep.FAILED
    step.finished_at = _now()
    step.save(update_fields=["detail", "status", "finished_at", "modified_on"])


def _enqueue_step(run, scene, kind, attempt, itype, payload, model, *, detail,
                  inputs=(), priority=0):
    """Create the step and its job together. The step id is the job's
    idempotency key, so a redelivered advance can never ask twice."""
    from . import jobs

    with transaction.atomic():
        step = EndlessStep.objects.create(
            scene=scene, kind=kind, attempt=attempt, started_at=_now(),
            detail={"model": model, **detail},
        )
        job = jobs.enqueue_job(
            run.user, itype, payload, model_name=model, visibility=run.visibility or "",
            idempotency_key=f"endless:{step.id}", priority=priority,
        )
        if inputs:
            _attach_inputs(job, inputs)
        step.job = job
        step.save(update_fields=["job", "modified_on"])
    jobs.kick_dispatch()
    return step


def _attach_inputs(job, assets):
    """Copy source pictures onto the job as INPUT_IMAGE assets, in order: the
    async image runner edits from a request's stored inputs (the same shape a
    synchronous /v1/images/edits call stores)."""
    from django.core.files.base import ContentFile

    from .models import MediaAsset

    if job.assets.filter(kind=MediaAsset.INPUT_IMAGE).exists():
        return
    for i, src in enumerate(assets):
        with src.file.open("rb") as fh:
            data = fh.read()
        ct = src.content_type or "image/png"
        a = MediaAsset(user=job.user, inference_request=job, kind=MediaAsset.INPUT_IMAGE,
                       content_type=ct, size_bytes=len(data),
                       metadata={"role": "reference", "index": i, "source": src.public_id})
        a.file.save(f"source-{i}.{ct.rsplit('/', 1)[-1] or 'png'}", ContentFile(data), save=False)
        a.save()


def _llm_payload(model, system, user_content, *, temperature, top_p=None, max_tokens=1200):
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user_content}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
        # Qwen-style models think out loud by default; JSON replies need it off.
        "chat_template_kwargs": {"enable_thinking": False},
    }
    if top_p is not None:
        body["top_p"] = top_p
    return body


def _image_part(asset):
    # The stored shape (see openai_views._slim_payload_for_storage); the job
    # runner inlines the picture when it sends the request.
    return {"type": "image_url",
            "image_url": {"url": f"/api/inference/assets/{asset.public_id}/"},
            "asset_id": asset.public_id}


def _start_look(run, scene, cfg, attempt):
    frame = _prev_frame(run, scene.index)
    model = model_for(run, cfg, "vision")
    text = P.look_text(run.brief)
    payload = _llm_payload(model, P.LOOK_SYSTEM,
                           [{"type": "text", "text": text}, _image_part(frame)],
                           temperature=0.2, max_tokens=700)
    _enqueue_step(run, scene, "look", attempt, "LLM", payload, model,
                  detail={"asked": {"frame": frame.public_id, "temperature": 0.2,
                                    "prompt": text}})


def _recent(run, scene):
    done = list(run.scenes.filter(index__lt=scene.index, status=EndlessScene.DONE)
                .order_by("index"))
    return done


def _notes_for(run, index):
    return [n.get("text", "") for n in (run.notes or [])
            if isinstance(n, dict) and int(n.get("from_scene", 0)) <= index and n.get("text")]


def _option_title(scene):
    try:
        return scene.options[scene.picked].get("title") or ""
    except (IndexError, TypeError, AttributeError):
        return ""


def _start_ideate(run, scene, cfg, attempt):
    done = _recent(run, scene)
    recent = [f"Scene {s.index + 1} ({s.kind}): {_option_title(s) or ''} - {s.beat}".replace(" :", ":")
              for s in done[-RECENT_BEATS:]]
    avoid = [t for t in (_option_title(s) for s in done[-MAX_AVOID:]) if t]
    callbacks = None
    if scene.kind == "callback":
        callbacks = [f"Scene {s.index + 1}: {_option_title(s)} - {s.beat}" for s in done[:-1]]
    count = cfg["ideas"]["count"]
    text = P.ideate_text(
        brief=run.brief, scene_index=scene.index, target=run.target_scenes,
        recent_beats=recent, look=scene.look, kind=scene.kind, boldness=scene.boldness,
        cards=scene.cards, notes=_notes_for(run, scene.index), avoid=avoid, count=count,
        opening=(scene.draw or {}).get("forced") == "opening", callbacks=callbacks,
        recut=_is_recut(scene),
    )
    model = model_for(run, cfg, "language")
    temp, top_p = cfg["ideas"]["temperature"], cfg["ideas"]["top_p"]
    payload = _llm_payload(model, P.IDEATE_SYSTEM, text, temperature=temp, top_p=top_p,
                           max_tokens=min(8000, 400 + 110 * count))
    _enqueue_step(run, scene, "ideate", attempt, "LLM", payload, model,
                  detail={"asked": {"count": count, "temperature": temp, "top_p": top_p,
                                    "prompt": text}})


def _reference_scenes(run, scene, good_only=None):
    """Earlier finished scenes a cut may borrow frames from. A forced re-cut
    (pass the settings as ``good_only``) offers only scenes with good frames."""
    out = [s for s in _recent(run, scene) if s.start_frame_id or s.last_frame_id]
    if good_only:
        out = [s for s in out if _good_reference(s, good_only)]
    return out


def _cut_references(run, scene):
    cfg = (run.settings or default_settings()) if _is_recut(scene) else None
    return _reference_scenes(run, scene, good_only=cfg)


def _start_write(run, scene, cfg, attempt):
    needs_image = scene.frame_source in ("generated", "cut")
    refs = [f"{s.index + 1}: {_option_title(s)} - {s.beat}" for s in _cut_references(run, scene)] \
        if needs_image and scene.frame_source == "cut" else []
    text = P.write_text(brief=run.brief, beat=scene.beat, title=_option_title(scene),
                        look=scene.look, kind=scene.kind, style=cfg.get("style"),
                        references=refs[-30:], recut=_is_recut(scene))
    system = P.write_system(needs_image=needs_image, seconds=cfg["clip"]["seconds"])
    model = model_for(run, cfg, "language")
    temp = cfg["writing"]["temperature"]
    payload = _llm_payload(model, system, text, temperature=temp, max_tokens=1200)
    _enqueue_step(run, scene, "write", attempt, "LLM", payload, model,
                  detail={"asked": {"temperature": temp, "needs_image": needs_image,
                                    "prompt": text}})


def _fallback_reference(run, scene):
    """A callback always reuses a real earlier frame: when the writer named
    none, the dice choose one (never the scene just before)."""
    if scene.reference_scenes:
        return
    pool = [s.index for s in _reference_scenes(run, scene)][:-1]
    if not pool:
        return
    rng, key = scene_rng(run.seed, scene.index, "reference")
    choice = rng.choice(pool)
    scene.reference_scenes = [choice]
    draw = dict(scene.draw or {})
    draw["reference"] = {"seed": key, "pool": pool, "picked": choice}
    scene.draw = draw
    scene.save(update_fields=["reference_scenes", "draw", "modified_on"])


def _image_common(cfg, run, scene, purpose):
    w, h = image_size(cfg)
    # The prompt was already written by the language model; the image server's
    # own prompt upsampler only adds drift (and a long wait when it is offline).
    payload = {"n": 1, "size": f"{w}x{h}", "response_format": "url", "upsample": False,
               "seed": clip_seed(run.seed, scene.index, purpose)}
    if cfg["image"]["steps"] is not None:
        payload["steps"] = cfg["image"]["steps"]
    if cfg["image"]["guidance"] is not None:
        payload["guidance"] = cfg["image"]["guidance"]
    return payload


def _start_frame(run, scene, cfg, attempt):
    """Paint a cut's first frame. With reference scenes it is a multi-image
    FLUX Klein edit (that is how a place or thing comes back); without, a
    plain generation. A reference is the earlier scene's first frame (the
    cleanest picture of it), else its last frame."""
    pairs = []
    for idx in (scene.reference_scenes or [])[:MAX_REFERENCES]:
        s = run.scenes.filter(index=idx).select_related("start_frame", "last_frame").first()
        a = (s.start_frame or s.last_frame) if s else None
        if a is not None and a.file:
            pairs.append((idx, a))
    refs = [a for _, a in pairs]
    model = model_for(run, cfg, "image")
    prompt = P.reference_prompt(scene.image_prompt, len(refs))
    payload = {"model": model, "prompt": prompt, **_image_common(cfg, run, scene, "frame")}
    if refs:
        payload.update({"edit": True, "image_count": len(refs)})
    _enqueue_step(run, scene, "frame", attempt, "IMAGE", payload, model, inputs=refs,
                  detail={"asked": {"prompt": prompt, "size": payload["size"],
                                    "seed": payload["seed"],
                                    "references": [{"scene": i, "asset": a.public_id}
                                                   for i, a in pairs]}})


def _start_refresh(run, scene, cfg, attempt):
    model = model_for(run, cfg, "image")
    payload = {"model": model, "prompt": P.REFRESH_PROMPT, "edit": True, "image_count": 1,
               **_image_common(cfg, run, scene, "refresh")}
    src = scene.start_frame
    _enqueue_step(run, scene, "refresh", attempt, "IMAGE", payload, model, inputs=[src],
                  detail={"asked": {"prompt": P.REFRESH_PROMPT, "frame": src.public_id,
                                    "size": payload["size"], "seed": payload["seed"],
                                    "quality": (scene.look or {}).get("quality")}})


def _start_film(run, scene, cfg, attempt):
    clip = cfg["clip"]
    model = model_for(run, cfg, "video")
    seed = clip_seed(run.seed, scene.index, "clip")
    prompt = P.with_style(scene.video_prompt, cfg.get("style"))
    payload = {
        "model": model, "prompt": prompt, "negative_prompt": clip["negative_prompt"],
        "has_image": True, "image_asset": scene.start_frame.public_id,
        "image_strength": clip["image_strength"], "duration": clip["seconds"],
        "fps": clip["fps"], "width": clip["width"], "height": clip["height"],
        "num_inference_steps": clip["steps"], "guidance_scale": clip["guidance"],
        "seed": seed, "quality": clip["quality"], "enhance_prompt": False,
    }
    payload = {k: v for k, v in payload.items() if v is not None and v != ""}
    payload["has_image"] = True
    _enqueue_step(run, scene, "film", attempt, "VIDEO", payload, model,
                  detail={"asked": {k: payload.get(k) for k in (
                      "prompt", "negative_prompt", "duration", "fps", "width", "height",
                      "num_inference_steps", "guidance_scale", "image_strength", "seed",
                      "quality", "image_asset") if payload.get(k) is not None}})


# --- harvest ------------------------------------------------------------------


def _job_error(job):
    err = job.error if isinstance(job.error, dict) else {}
    res = job.results if isinstance(job.results, dict) else {}
    return err.get("message") or res.get("error") or f"The request ended {job.status.lower()}."


def _harvest(run, scene, step, job):
    """Read a finished job into the scene. A failed job, or a reply that can't
    be used, fails the step; ``_next_action`` decides whether to try again."""
    from .models import MediaAsset

    info = {"request_status": job.status, "latency_ms": job.latency_ms}
    if job.status != "PROCESSED":
        _close_step(step, ok=False, error=_job_error(job), **info)
        _event(run, f"Scene {scene.index + 1}: {step.kind} failed (try {step.attempt}).",
               scene=scene.index)
        _save_state(run)
        return
    kind = step.kind
    if kind in ("look", "ideate", "write"):
        text = _llm_text(job.results)
        info["reply"] = _trim(text, 6000)
        if kind == "look":
            look = P.parse_look(text)
            if look is None:
                _close_step(step, ok=False, error="The reply wasn't a readable look.", **info)
                return
            scene.look = look
            scene.save(update_fields=["look", "modified_on"])
            _close_step(step, ok=True, **info)
            return
        if kind == "ideate":
            options = P.parse_options(text)
            count = (run.settings or DEFAULT_SETTINGS)["ideas"]["count"]
            need = max(3, (count + 1) // 2) if step.attempt < STEP_ATTEMPTS else 3
            info["parsed"] = len(options)
            if len(options) < need:
                _close_step(step, ok=False, error=f"Only {len(options)} usable ideas came back.",
                            **info)
                return
            options = options[:max(count, 3)]
            picked, key = pick_index(run.seed, scene.index, len(options))
            draw = dict(scene.draw or {})
            draw["pick"] = {"seed": key, "index": picked, "count": len(options)}
            scene.options = options
            scene.picked = picked
            scene.beat = options[picked]["beat"]
            scene.draw = draw
            scene.save(update_fields=["options", "picked", "beat", "draw", "modified_on"])
            _close_step(step, ok=True, **info)
            return
        # write
        needs_image = scene.frame_source in ("generated", "cut")
        allowed = [s.index for s in _cut_references(run, scene)] \
            if scene.frame_source == "cut" else []
        parsed = P.parse_write(text, needs_image=needs_image, allowed_refs=allowed)
        if parsed is None:
            _close_step(step, ok=False, error="The reply had no usable prompt.", **info)
            return
        style = (run.settings or {}).get("style") or ""
        scene.video_prompt = P.with_style(parsed["video_prompt"], style)
        scene.image_prompt = P.with_style(parsed["image_prompt"], style) if needs_image else ""
        scene.reference_scenes = parsed["reference_scenes"]
        scene.save(update_fields=["video_prompt", "image_prompt", "reference_scenes",
                                  "modified_on"])
        if scene.kind == "callback":
            _fallback_reference(run, scene)
        elif _is_recut(scene):
            _recut_reference(run, scene, run.settings or default_settings())
        _close_step(step, ok=True, **info)
        return
    if kind in ("frame", "refresh"):
        ids = (job.results or {}).get("image_asset_ids") or []
        asset = MediaAsset.objects.filter(id=ids[0]).first() if ids else None
        if asset is None:
            _close_step(step, ok=False, error="No picture came back.", **info)
            return
        info["image"] = asset.public_id
        if kind == "refresh":
            scene.refreshed_from = scene.start_frame
            scene.frame_source = "refreshed"
        scene.start_frame = asset
        scene.save(update_fields=["start_frame", "refreshed_from", "frame_source", "modified_on"])
        if scene.index == 0 or not run.cover_id:
            EndlessVideo.objects.filter(id=run.id, cover__isnull=True).update(cover=asset)
        _close_step(step, ok=True, **info)
        return
    if kind == "film":
        res = job.results or {}
        asset = MediaAsset.objects.filter(id=res.get("video_asset_id")).first() \
            if res.get("video_asset_id") else None
        if asset is None:
            _close_step(step, ok=False, error="No clip came back.", **info)
            return
        seconds = res.get("duration")
        if not isinstance(seconds, (int, float)):
            seconds = asset.duration_seconds or (run.settings or DEFAULT_SETTINGS)["clip"]["seconds"]
        scene.clip = asset
        scene.seconds = float(seconds)
        scene.save(update_fields=["clip", "seconds", "modified_on"])
        info.update({"clip": asset.public_id, "params": res.get("params")})
        _close_step(step, ok=True, **info)
        return
    _close_step(step, ok=False, error=f"Unknown step kind {kind}.")


# --- last frame (local) ---------------------------------------------------------


def _ffmpeg(args, timeout=FFMPEG_TIMEOUT):
    proc = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args],
                          capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {proc.stderr.strip()[:400]}")


def extract_last_frame(clip_asset) -> bytes:
    """The clip's final frame as PNG bytes. Decodes only the last half second
    and keeps overwriting one image, so what is left is the last frame."""
    from .render import _download

    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "clip.mp4")
        out = os.path.join(td, "last.png")
        _download(clip_asset, src)
        try:
            _ffmpeg(["-sseof", "-0.5", "-i", src, "-an", "-update", "1", out], timeout=300)
        except RuntimeError:
            _ffmpeg(["-i", src, "-an", "-update", "1", out], timeout=300)
        if not os.path.exists(out) or os.path.getsize(out) == 0:
            raise RuntimeError("ffmpeg wrote no frame")
        with open(out, "rb") as fh:
            return fh.read()


def _store_frame(run, scene, data, role, sources=()):
    """Keep a picture the run made itself (not by a request) as a standalone
    asset that follows the run's visibility."""
    from django.core.files.base import ContentFile

    from .models import MediaAsset

    a = MediaAsset(user=run.user, kind=MediaAsset.OUTPUT_IMAGE, content_type="image/png",
                   size_bytes=len(data), visibility=run.visibility or "SECRET",
                   metadata={"endless": run.public_id, "scene": scene.index, "role": role})
    a.file.save(f"endless-{scene.index}-{role}.png", ContentFile(data), save=False)
    a.save()
    if sources:
        a.record_derivation(sources)
    return a


def _run_last_frame(run, scene, step):
    started = time.monotonic()
    try:
        data = extract_last_frame(scene.clip)
        asset = _store_frame(run, scene, data, "last_frame", sources=[scene.clip])
    except Exception as e:  # noqa: BLE001
        logger.warning("endless: last frame of scene %s failed: %s", scene.id, e)
        _close_step(step, ok=False, error=str(e)[:500],
                    seconds=round(time.monotonic() - started, 2))
        return
    scene.last_frame = asset
    scene.save(update_fields=["last_frame", "modified_on"])
    _close_step(step, ok=True, image=asset.public_id, local=True,
                seconds=round(time.monotonic() - started, 2))


# --- controls -------------------------------------------------------------------


def pause(run):
    """Finish the step in flight, then wait."""
    if not _set_status(run, EndlessVideo.PAUSED,
                       from_statuses=[EndlessVideo.RUNNING, EndlessVideo.QUEUED],
                       message="Paused."):
        raise EndlessError(f"A {run.status} run can't be paused.")
    promote(run.user)
    return run


def resume(run):
    """Back into the queue (it runs straight away if nothing else is)."""
    run.refresh_from_db()
    if run.status not in (EndlessVideo.PAUSED, EndlessVideo.STOPPED, EndlessVideo.ERROR):
        raise EndlessError(f"A {run.status} run can't be resumed.")
    done = run.scenes.filter(status=EndlessScene.DONE).count()
    if done >= run.target_scenes:
        raise EndlessError("This run has made all its scenes; add scenes to go on.")
    st = run.state or {}
    st["failures_in_row"] = 0
    st["crashes"] = 0
    st.pop("error", None)
    run.state = st
    _save_state(run)
    _set_status(run, EndlessVideo.QUEUED,
                from_statuses=[EndlessVideo.PAUSED, EndlessVideo.STOPPED, EndlessVideo.ERROR],
                message="Resumed.")
    EndlessVideo.objects.filter(id=run.id).update(finished_at=None)
    promote(run.user)
    run.refresh_from_db()
    return run


def stop(run):
    """Finish the step in flight and stop; the run can be extended later."""
    if not _set_status(run, EndlessVideo.STOPPED,
                       from_statuses=[EndlessVideo.RUNNING, EndlessVideo.QUEUED,
                                      EndlessVideo.PAUSED],
                       message="Stopped.", finished=True):
        raise EndlessError(f"A {run.status} run can't be stopped.")
    promote(run.user)
    return run


def extend(run, scenes):
    """Raise the target. A done or stopped run goes back into the queue."""
    n = _parse_scenes(scenes)
    run.refresh_from_db()
    if run.target_scenes + n > MAX_TARGET_SCENES:
        raise EndlessError(f"A run can have at most {MAX_TARGET_SCENES} scenes.")
    EndlessVideo.objects.filter(id=run.id).update(target_scenes=run.target_scenes + n)
    run.refresh_from_db()
    _event(run, f"Extended by {n} scenes (target {run.target_scenes}).")
    _save_state(run)
    if run.status in (EndlessVideo.DONE, EndlessVideo.STOPPED):
        _set_status(run, EndlessVideo.QUEUED,
                    from_statuses=[EndlessVideo.DONE, EndlessVideo.STOPPED])
        EndlessVideo.objects.filter(id=run.id).update(finished_at=None)
        promote(run.user)
    run.refresh_from_db()
    return run


def steer(run, text):
    """A director's note, used from the next ideas step on."""
    text = (text or "").strip() if isinstance(text, str) else ""
    if not text:
        raise EndlessError("`text` is required.")
    if len(text) > MAX_NOTE:
        raise EndlessError(f"A note is at most {MAX_NOTE} characters.")
    run.refresh_from_db()
    notes = list(run.notes or [])
    if len(notes) >= MAX_NOTES:
        raise EndlessError(f"A run takes at most {MAX_NOTES} notes.")
    scene = _active_scene(run)
    if scene is None:
        last = run.scenes.order_by("-index").first()
        from_scene = (last.index + 1) if last else 0
    else:
        ideated = scene.picked is not None or any(
            s.status == EndlessStep.RUNNING for s in _steps(scene, "ideate"))
        from_scene = scene.index + 1 if ideated else scene.index
    notes.append({"text": text, "from_scene": from_scene, "at": _now().isoformat()})
    EndlessVideo.objects.filter(id=run.id).update(notes=notes, modified_on=_now())
    run.refresh_from_db()
    return run


def set_visibility(run, visibility):
    """The run's frames and films follow its visibility."""
    from .models import InferenceRequest, MediaAsset

    run.visibility = visibility
    run.save(update_fields=["visibility", "modified_on"])
    MediaAsset.objects.filter(user=run.user, inference_request__isnull=True,
                              metadata__endless=run.public_id).update(visibility=visibility)
    film_requests = (run.state or {}).get("film_requests") or []
    if film_requests:
        InferenceRequest.objects.filter(user=run.user, id__in=film_requests) \
            .update(visibility=visibility)


def delete(run):
    """Stop the run, drop the queued jobs it no longer needs, delete it. Its
    finished requests and media stay in the library."""
    from . import jobs
    from .models import InferenceRequest

    user = run.user
    # Stopped first, so the cancels below (which fire the job hook) can't make
    # the engine start a fresh step for a run that is about to go.
    EndlessVideo.objects.filter(id=run.id).update(status=EndlessVideo.STOPPED)
    queued = InferenceRequest.objects.filter(
        endless_steps__scene__video=run, status="QUEUED")
    for job in queued:
        jobs.cancel_job(job)
    run.delete()
    promote(user)


# --- assemble -------------------------------------------------------------------


def request_assemble(run, music=""):
    """Queue an assemble of the finished clips (optionally over a song)."""
    from .models import MediaAsset

    music_asset = None
    if music:
        music_asset = _resolve_asset_ref(run.user, music, label="music",
                                         kinds=(MediaAsset.OUTPUT_AUDIO, MediaAsset.INPUT_AUDIO))
    if not run.scenes.filter(status=EndlessScene.DONE, clip__isnull=False).exists():
        raise EndlessError("There are no finished clips to assemble yet.")
    run.refresh_from_db(fields=["state"])
    st = run.state or {}
    st["assembling"] = {"at": _now().isoformat(),
                        "music": music_asset.public_id if music_asset else None}
    st.pop("assemble_error", None)
    run.state = st
    _save_state(run)
    mid = music_asset.id if music_asset else None
    if _eager():
        assemble(run.id, mid)
        return
    run_id = run.id

    def _send():
        try:
            from .tasks import assemble_endless
            assemble_endless.delay(run_id, mid)
        except Exception:
            logger.exception("endless: could not queue the assemble of run %s", run_id)

    transaction.on_commit(_send)


def _probe(path):
    """(duration seconds, has audio) of a media file."""
    import json as _json

    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
         "-of", "json", path], capture_output=True, text=True, timeout=60)
    try:
        data = _json.loads(proc.stdout or "{}")
    except ValueError:
        data = {}
    try:
        dur = float((data.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        dur = 0.0
    has_audio = any(s.get("codec_type") == "audio" for s in data.get("streams") or [])
    return dur, has_audio


def build_film(clip_paths, out_path, *, width, height, fps, music_path=None, workdir):
    """Join clips into one MP4. Every clip after the first drops its first
    frame (it repeats the previous clip's last frame). Clips are normalised to
    one size, frame rate and audio format so they join without re-timing;
    a clip with no sound gets silence. With ``music_path`` the song is looped
    or trimmed to the film, faded out, and laid under the clips' own sound."""
    parts = []
    for i, src in enumerate(clip_paths):
        _, has_audio = _probe(src)
        skip = 1.0 / fps
        v = (f"[0:v]{'trim=start_frame=1,setpts=PTS-STARTPTS,' if i else ''}"
             f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
             f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p[v]")
        if has_audio:
            a = (f"[0:a]{f'atrim=start={skip:.5f},asetpts=PTS-STARTPTS,' if i else ''}"
                 "aresample=48000,aformat=channel_layouts=stereo[a]")
            inputs = ["-i", src]
        else:
            a = "[1:a]aresample=48000,aformat=channel_layouts=stereo[a]"
            inputs = ["-i", src, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        part = os.path.join(workdir, f"part{i:04d}.mp4")
        _ffmpeg([*inputs, "-filter_complex", f"{v};{a}", "-map", "[v]", "-map", "[a]",
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                 "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", part])
        parts.append(part)
    listing = os.path.join(workdir, "parts.txt")
    with open(listing, "w") as fh:
        for p in parts:
            fh.write(f"file '{p}'\n")
    joined = os.path.join(workdir, "joined.mp4") if music_path else out_path
    _ffmpeg(["-f", "concat", "-safe", "0", "-i", listing, "-c", "copy",
             "-movflags", "+faststart", joined])
    if music_path:
        dur, _ = _probe(joined)
        fade = min(3.0, max(0.5, dur / 4))
        _ffmpeg([
            "-i", joined, "-stream_loop", "-1", "-i", music_path,
            "-filter_complex",
            f"[1:a]atrim=0:{dur:.3f},asetpts=PTS-STARTPTS,"
            f"afade=t=out:st={max(0.0, dur - fade):.3f}:d={fade:.3f},volume=0.8[m];"
            "[0:a]volume=0.6[c];[c][m]amix=inputs=2:duration=first:normalize=0[a]",
            "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            "-t", f"{dur:.3f}", "-movflags", "+faststart", out_path,
        ])


def assemble(run_id, music_asset_id=None):
    """Build the film on this worker and store it as a normal video request
    (so it can be shared like any other). Repeatable; the newest is the
    run's ``film``. Never raises."""
    from django.core.files.base import ContentFile

    from .models import InferenceRequest, MediaAsset
    from .render import _download

    key = f"endless:assemble:{run_id}"
    if not cache.add(key, 1, timeout=ASSEMBLE_LEASE_SECONDS):
        return None
    run = EndlessVideo.objects.select_related("user").filter(id=run_id).first()
    try:
        if run is None:
            return None
        scenes = list(run.scenes.filter(status=EndlessScene.DONE, clip__isnull=False)
                      .select_related("clip").order_by("index"))
        if not scenes:
            raise RuntimeError("There are no finished clips to assemble.")
        music = MediaAsset.objects.filter(id=music_asset_id).first() if music_asset_id else None
        cfg = run.settings or default_settings()
        meta = scenes[0].clip.metadata or {}
        width = int(meta.get("width") or cfg["clip"]["width"]) // 2 * 2
        height = int(meta.get("height") or cfg["clip"]["height"]) // 2 * 2
        fps = int(meta.get("fps") or cfg["clip"]["fps"])
        started = time.monotonic()
        with tempfile.TemporaryDirectory() as td:
            paths = []
            for s in scenes:
                p = os.path.join(td, f"clip{s.index:04d}.mp4")
                _download(s.clip, p)
                paths.append(p)
            music_path = None
            if music is not None:
                music_path = os.path.join(td, "music" + os.path.splitext(music.file.name)[1])
                _download(music, music_path)
            out = os.path.join(td, "film.mp4")
            build_film(paths, out, width=width, height=height, fps=fps,
                       music_path=music_path, workdir=td)
            duration, _ = _probe(out)
            with open(out, "rb") as fh:
                data = fh.read()
        ir = InferenceRequest.objects.create(
            user=run.user, model_name="endless", inference_type="RENDER", status="PROCESSED",
            visibility=run.visibility or "", title=(run.title or "")[:160],
            payload={"endless": run.public_id, "clips": [s.clip.public_id for s in scenes],
                     "music": music.public_id if music else None},
            started_at=_now(), finished_at=_now(), audio_seconds=duration,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        asset = MediaAsset(user=run.user, inference_request=ir, kind=MediaAsset.OUTPUT_VIDEO,
                           content_type="video/mp4", size_bytes=len(data),
                           duration_seconds=duration,
                           metadata={"endless": run.public_id, "clips": len(scenes),
                                     "music": bool(music), "width": width, "height": height,
                                     "fps": fps})
        asset.file.save("endless.mp4", ContentFile(data), save=False)
        asset.save()
        asset.record_derivation([s.clip for s in scenes] + ([music] if music else []))
        ir.results = {"video_asset_id": asset.id, "content_type": "video/mp4",
                      "duration": duration, "clips": len(scenes), "music": bool(music)}
        ir.save(update_fields=["results", "modified_on"])
        run.refresh_from_db(fields=["state"])
        st = run.state or {}
        st.pop("assembling", None)
        st["film_requests"] = (list(st.get("film_requests") or []) + [ir.id])[-20:]
        st["assembled"] = {"at": _now().isoformat(), "clips": len(scenes),
                           "seconds": round(duration, 2), "request": ir.public_id}
        run.state = st
        _event(run, f"Film assembled from {len(scenes)} clips.")
        EndlessVideo.objects.filter(id=run.id).update(film=asset, state=st, modified_on=_now())
        return asset
    except Exception as e:  # noqa: BLE001
        logger.exception("endless: assemble of run %s failed", run_id)
        if run is not None:
            run.refresh_from_db(fields=["state"])
            st = run.state or {}
            st.pop("assembling", None)
            st["assemble_error"] = str(e)[:500]
            run.state = st
            _event(run, f"Assemble failed: {str(e)[:200]}")
            _save_state(run)
        return None
    finally:
        cache.delete(key)


# --- read model ---------------------------------------------------------------


def current(run):
    """``{scene, step}``: the scene being worked on and the step in flight
    (null when nothing is in flight)."""
    scene = _active_scene(run)
    if scene is None:
        return None
    step = scene.steps.filter(status=EndlessStep.RUNNING).order_by("-id").first()
    return {"scene": scene.index, "step": step.kind if step else None}


def defaults_for(user) -> dict:
    cfg = default_settings()
    return {
        "settings": cfg,
        "dice": cfg["dice"],
        "deck_size": len(P.DECK),
        "prompt_version": P.PROMPT_VERSION,
        "models": {role: model_for(user, cfg, role) for role in _ROLE_TYPE},
        "limits": {"scenes_per_request": MAX_SCENES_PER_REQUEST, "options": [3, 40],
                   "seconds": [2, 10], "temperature": [0, 2],
                   "image_max": [MAX_IMAGE_LONG, MAX_IMAGE_SHORT]},
    }
