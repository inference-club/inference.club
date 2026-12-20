"""Endless (PRD 26): the self-continuing video loop.

Covers settings validation, the dice (seeded, recorded, no model involved),
whole runs driven through the real async job queue with mocked upstreams
(``jobs.process_jobs_inline``), the refresh policy, reference-guided cuts,
skip-forward on failure and the three-strikes stop, pause / stop / extend /
steer, one running run per member, the API's permissions and assemble.

Upstream is one ``requests.post`` side effect that routes by URL (patching
``requests.post`` is global, so every modality goes through the same fake).
"""
import base64
import json
import random
import shutil
import subprocess
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.utils import timezone
from rest_framework.test import APIClient

from apps.inference import endless, jobs
from apps.inference import endless_prompts as P
from apps.inference.models import (
    EndlessScene, EndlessStep, EndlessVideo, InferenceRequest, MediaAsset, Provider,
    ProviderModel, ProviderService, link_catalog_model,
)

User = get_user_model()
pytestmark = pytest.mark.django_db

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@pytest.fixture(autouse=True)
def _inline(settings):
    # Async on, and no broker: kicks run inline so a test can drive a whole run.
    settings.ASYNC_ENABLED = True
    settings.CELERY_TASK_ALWAYS_EAGER = True


@pytest.fixture
def user(db):
    return User.objects.create_user(email="endless@example.com", password="x")


@pytest.fixture
def other(db):
    return User.objects.create_user(email="other@example.com", password="x")


def _service_model(u, service_type, model_name):
    p = Provider.objects.create(
        user=u, name=f"node-{model_name}", tailnet_hostname=f"n-{model_name}",
        is_active=True, accepting_requests=True, last_seen_at=timezone.now(),
    )
    svc = ProviderService.objects.create(
        provider=p, name=f"{service_type}-{model_name}", engine="other",
        service_type=service_type, access_policy=ProviderService.ACCESS_AUTHENTICATED,
        max_concurrent=4,
    )
    pm = ProviderModel(provider=p, name=model_name, service=svc)
    link_catalog_model(pm)
    pm.save()
    return pm


@pytest.fixture
def models(user):
    return {
        "llm": _service_model(user, "llm", "qwen"),
        "image": _service_model(user, "image", "flux"),
        "video": _service_model(user, "video", "ltx"),
    }


def _client(u):
    c = APIClient()
    c.force_authenticate(user=u)
    return c


class _Resp:
    def __init__(self, content=b"", status=200, content_type="application/json", headers=None):
        self.content = content if isinstance(content, bytes) else json.dumps(content).encode()
        self.status_code = status
        self.ok = 200 <= status < 300
        self.headers = {"content-type": content_type, **(headers or {})}
        self.text = self.content.decode(errors="replace")

    def json(self):
        return json.loads(self.content)


class Upstream:
    """Fake model servers. Replies are chosen by URL and, for chat, by which
    system prompt asked. Every call is recorded for assertions."""

    def __init__(self, *, quality=90, n_options=20, refs=None, video_fail=None,
                 ideate_text=None, usable=True):
        self.calls = []
        self.quality = quality  # int, or callable(call_number) -> int
        self.usable = usable  # bool, or callable(call_number) -> bool
        self.n_options = n_options
        self.refs = refs or []
        self.video_fail = video_fail  # callable(video_call_number) -> bool
        self.ideate_text = ideate_text  # callable(call_number) -> str | None
        self.counts = {}

    def _count(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    def __call__(self, url, **kw):
        self.calls.append((url, kw))
        if url.endswith("/chat/completions"):
            body = kw["json"]
            system = body["messages"][0]["content"]
            if system == P.LOOK_SYSTEM:
                n = self._count("look")
                q = self.quality(n) if callable(self.quality) else self.quality
                text = json.dumps({"subject": "a lighthouse", "setting": "a rocky coast",
                                   "camera": "wide", "light": "dusk", "mood": "calm",
                                   "motion_hint": "waves", "quality": q,
                                   "usable": self.usable(n) if callable(self.usable) else self.usable,
                                   "problems": []})
            elif system == P.IDEATE_SYSTEM:
                n = self._count("ideate")
                text = self.ideate_text(n) if self.ideate_text else None
                if text is None:
                    text = json.dumps({"options": [
                        {"title": f"Idea {n}-{i}", "beat": f"Beat {n}-{i}: gulls wheel.",
                         "why": "motion"} for i in range(self.n_options)]})
            else:
                n = self._count("write")
                text = json.dumps({"video_prompt": f"Waves roll in, take {n}.",
                                   "image_prompt": f"A lighthouse at dusk {n}.",
                                   "reference_scenes": self.refs})
            return _Resp({"choices": [{"message": {"role": "assistant", "content": text}}],
                          "usage": {"prompt_tokens": 10, "completion_tokens": 10,
                                    "total_tokens": 20}})
        if url.endswith("/images/generations") or url.endswith("/images/edits"):
            self._count("image")
            return _Resp({"created": 1, "data": [{"b64_json": base64.b64encode(PNG).decode()}]})
        if url.endswith("/videos/generations"):
            n = self._count("video")
            if self.video_fail and self.video_fail(n):
                return _Resp({"error": "bad"}, status=400)
            return _Resp(b"mp4bytes", content_type="video/mp4",
                         headers={"X-LTX-Params": json.dumps({"duration": 5.0, "fps": 24})})
        raise AssertionError(f"unexpected upstream call {url}")

    def urls(self, suffix):
        return [kw for url, kw in self.calls if url.endswith(suffix)]


def _drive(up):
    """Run queued jobs (and, through the job hook, the engine) until idle."""
    with patch("apps.inference.openai_views.requests.post", side_effect=up), \
            patch("apps.inference.endless.extract_last_frame", return_value=PNG):
        for _ in range(20):
            if not jobs.process_jobs_inline(max_rounds=200):
                break


def _start(user, up=None, **kw):
    kw.setdefault("brief", "a lighthouse keeper's long night")
    kw.setdefault("scenes", 3)
    with patch("apps.inference.openai_views.requests.post", side_effect=up or Upstream()), \
            patch("apps.inference.endless.extract_last_frame", return_value=PNG):
        return endless.start(user, **kw)


def _scenes(run):
    return list(EndlessScene.objects.filter(video=run).order_by("index"))


# --- settings ------------------------------------------------------------------


class TestSettings:
    def test_defaults_when_empty(self):
        cfg = endless.validate_settings(None)
        assert cfg == endless.DEFAULT_SETTINGS
        assert cfg is not endless.DEFAULT_SETTINGS

    def test_merge_and_coerce(self):
        cfg = endless.validate_settings({"ideas": {"count": "8"}, "clip": {"seconds": 4},
                                         "refresh": {"policy": "never"}, "style": " 35mm "})
        assert cfg["ideas"]["count"] == 8 and cfg["ideas"]["temperature"] == 1.15
        assert cfg["clip"]["seconds"] == 4.0 and cfg["clip"]["width"] == 1024
        assert cfg["refresh"]["policy"] == "never" and cfg["style"] == "35mm"

    @pytest.mark.parametrize("raw", [
        {"bogus": 1},
        {"clip": {"nope": 1}},
        {"clip": 5},
        {"ideas": {"count": 2}},
        {"ideas": {"count": 41}},
        {"ideas": {"count": 3.5}},
        {"clip": {"seconds": 11}},
        {"clip": {"seconds": 1}},
        {"ideas": {"temperature": 2.5}},
        {"writing": {"temperature": -0.1}},
        {"clip": {"quality": "ultra"}},
        {"refresh": {"policy": "sometimes"}},
        {"dice": {"continue": 0, "camera": 0, "cut": 0, "callback": 0}},
        {"dice": {"subtle": 0, "clear": 0, "bold": 0}},
        {"clip": {"fps": True}},
        {"ideas": {"count": None}},
        "not an object",
    ])
    def test_rejects(self, raw):
        with pytest.raises(endless.EndlessError):
            endless.validate_settings(raw)

    def test_refresh_defaults_and_recut_below(self):
        cfg = endless.validate_settings(None)
        assert cfg["refresh"]["threshold"] == 70 and cfg["refresh"]["recut_below"] == 45
        cfg = endless.validate_settings({"refresh": {"recut_below": "30"}})
        assert cfg["refresh"]["recut_below"] == 30 and cfg["refresh"]["threshold"] == 70
        for bad in (-1, 101, 12.5, None, True, "x"):
            with pytest.raises(endless.EndlessError):
                endless.validate_settings({"refresh": {"recut_below": bad}})

    def test_nullable_model_defaults(self):
        cfg = endless.validate_settings({"clip": {"steps": 30, "guidance": None},
                                         "image": {"steps": ""}})
        assert cfg["clip"]["steps"] == 30 and cfg["clip"]["guidance"] is None
        assert cfg["image"]["steps"] is None

    def test_image_size_capped(self):
        cfg = endless.validate_settings({"clip": {"width": 1920, "height": 1080}})
        w, h = endless.image_size(cfg)
        assert w <= 1344 and h <= 768 and w % 16 == 0 and h % 16 == 0
        assert endless.image_size(endless.default_settings()) == (1024, 576)
        cfg = endless.validate_settings({"clip": {"width": 576, "height": 1024}})
        assert endless.image_size(cfg) == (576, 1024)

    def test_deck_size(self):
        assert 110 <= len(P.DECK) <= 140
        assert len(set(P.DECK)) == len(P.DECK)


# --- dice ----------------------------------------------------------------------


class TestDice:
    def test_same_seed_same_draws(self):
        cfg = endless.default_settings()
        a = [endless.roll_dice(cfg, 123, i, done_scenes=i, previous_kind="continue")
             for i in range(30)]
        b = [endless.roll_dice(cfg, 123, i, done_scenes=i, previous_kind="continue")
             for i in range(30)]
        assert a == b
        c = [endless.roll_dice(cfg, 124, i, done_scenes=i, previous_kind="continue")
             for i in range(30)]
        assert a != c

    def test_draws_are_recorded_and_reproducible(self):
        cfg = endless.default_settings()
        hand = endless.roll_dice(cfg, 77, 5, done_scenes=5, previous_kind="camera")
        d = hand["draw"]
        assert d["seed"] == "77:5"
        rng = random.Random("77:5")
        assert rng.random() == d["draws"]["kind"]
        assert rng.random() == d["draws"]["boldness"]
        assert rng.sample(range(len(P.DECK)), 3) == d["draws"]["cards"]
        assert hand["cards"] == [P.DECK[i] for i in d["draws"]["cards"]]

    def test_rules(self):
        cfg = endless.default_settings()
        for i in range(40):
            early = endless.roll_dice(cfg, i, 2, done_scenes=3, previous_kind="continue")
            assert early["kind"] != "callback"
            assert "callback" not in early["draw"]["weights"]["kind"]
            after_cut = endless.roll_dice(cfg, i, 2, done_scenes=9, previous_kind="cut")
            assert after_cut["kind"] != "cut"

    def test_pick_uses_python_random_only(self):
        idx, key = endless.pick_index(99, 4, 20)
        assert key == "99:4:pick"
        assert idx == random.Random("99:4:pick").randrange(20)


# --- prompts / parsing ------------------------------------------------------------


class TestParsing:
    def test_json_with_noise(self):
        text = "<think>hmm</think>Sure!\n```json\n{\"options\": [{\"title\": \"A\", \"beat\": \"b\",},]}\n```"
        assert P.parse_options(text) == [{"title": "A", "beat": "b", "why": ""}]

    def test_truncated_options_salvaged(self):
        text = '{"options": [{"title": "A", "beat": "one"}, {"title": "B", "beat": "two"}, {"title": "C", "be'
        assert [o["beat"] for o in P.parse_options(text)] == ["one", "two"]

    def test_look(self):
        look = P.parse_look('Here: {"subject": "x", "quality": "71.6", "problems": "blur"}')
        assert look["quality"] == 72 and look["problems"] == ["blur"]
        assert look["usable"] is True  # missing → usable
        assert P.parse_look('{"subject": "x", "quality": 20, "usable": false}')["usable"] is False
        assert P.parse_look('{"subject": "x", "usable": "no"}')["usable"] is False
        assert P.parse_look('{"subject": "x", "usable": "true"}')["usable"] is True
        assert P.parse_look('{"subject": "x", "usable": null}')["usable"] is True
        assert P.parse_look("no json at all") is None

    def test_prompts_guard_the_last_frame(self):
        assert "first frame of a new video clip" in P.LOOK_SYSTEM and '"usable"' in P.LOOK_SYSTEM
        assert "obscuring the frame" in P.IDEATE_SYSTEM
        for needs_image in (False, True):
            assert "first frame of the next clip" in P.write_system(needs_image=needs_image, seconds=5)
        opening = P.ideate_text(brief="b", scene_index=0, target=4, recent_beats=[], look=None,
                                kind="cut", boldness="clear", cards=[], notes=[], avoid=[],
                                count=5, opening=True)
        assert "main subject clearly in frame" in opening
        later = P.ideate_text(brief="b", scene_index=2, target=4, recent_beats=[], look=None,
                              kind="continue", boldness="clear", cards=[], notes=[], avoid=[],
                              count=5)
        assert "The brief is the spine" in later

    def test_write_refs_are_checked(self):
        w = P.parse_write('{"video_prompt": "v", "image_prompt": "i", "reference_scenes": [1, "#3", 9]}',
                          needs_image=True, allowed_refs=[0, 2])
        assert w["reference_scenes"] == [0, 2]
        assert P.parse_write('{"video_prompt": "v"}', needs_image=True, allowed_refs=[]) is None


# --- a whole run -----------------------------------------------------------------


class TestRun:
    def test_three_scene_run(self, user, models):
        up = Upstream()
        run = _start(user, up, scenes=3, seed=42)
        assert run.status == EndlessVideo.RUNNING
        _drive(up)
        run.refresh_from_db()
        assert run.status == EndlessVideo.DONE, run.state
        scenes = _scenes(run)
        assert [s.status for s in scenes] == ["done"] * 3
        s0, s1, s2 = scenes
        # Opening: no look, a generated frame.
        assert s0.kind == "cut" and s0.frame_source == "generated" and not s0.look
        assert s0.draw["forced"] == "opening"
        # Later scenes looked at the last frame first.
        assert s1.look["quality"] == 90
        for s in scenes:
            assert s.clip_id and s.last_frame_id and s.start_frame_id and s.seconds == 5.0
            assert len(s.options) == 20 and s.beat == s.options[s.picked]["beat"]
            # The pick is the dice's, reproducible from the run seed.
            assert s.picked == random.Random(f"42:{s.index}:pick").randrange(20)
            assert s.draw["pick"] == {"seed": f"42:{s.index}:pick", "index": s.picked, "count": 20}
        # A carried scene starts from the previous scene's last frame.
        if s1.frame_source == "carried":
            assert s1.start_frame_id == s0.last_frame_id
        assert run.cover_id == s0.start_frame_id
        # Every model call was an async job on the queue, with a step for it.
        steps = EndlessStep.objects.filter(scene__video=run)
        assert steps.filter(job__isnull=False).count() == InferenceRequest.objects.filter(
            user=user, is_async=True).count()
        assert set(steps.values_list("kind", flat=True)) >= {"look", "ideate", "write", "frame",
                                                           "film", "last_frame"}
        assert all(s.status == "done" for s in steps)
        assert run.prompt_version == P.PROMPT_VERSION

    def test_vision_and_i2v_wiring(self, user, models):
        up = Upstream()
        run = _start(user, up, scenes=2, seed=1,
                     settings={"clip": {"image_strength": 0.8}, "refresh": {"policy": "never"}})
        _drive(up)
        run.refresh_from_db()
        assert run.status == "done"
        looks = [kw["json"] for kw in up.urls("/chat/completions")
                 if kw["json"]["messages"][0]["content"] == P.LOOK_SYSTEM]
        assert looks
        part = looks[0]["messages"][1]["content"][1]
        assert part["type"] == "image_url" and part["image_url"]["url"].startswith("data:image/png;base64,")
        assert "asset_id" not in part
        assert looks[0]["chat_template_kwargs"] == {"enable_thinking": False}
        videos = up.urls("/videos/generations")
        assert len(videos) == 2
        for v in videos:
            assert v["json"]["image"].startswith("data:image/png;base64,")
            assert v["json"]["image_strength"] == 0.8
            assert v["json"]["fps"] == 24 and v["json"]["width"] == 1024
        # Seeds recorded and per scene.
        s0, s1 = _scenes(run)
        assert videos[0]["json"]["seed"] == endless.clip_seed(1, 0)
        assert videos[1]["json"]["seed"] == endless.clip_seed(1, 1)

    def test_same_seed_same_story(self, user, models):
        a = _start(user, Upstream(), scenes=1, seed=5)
        _drive(Upstream())
        b_user = User.objects.create_user(email="b@example.com", password="x")
        b = _start(b_user, Upstream(), scenes=1, seed=5)
        _drive(Upstream())
        sa, sb = _scenes(a)[0], _scenes(b)[0]
        assert (sa.kind, sa.boldness, sa.cards, sa.picked) == (sb.kind, sb.boldness, sb.cards, sb.picked)


class TestRefresh:
    def test_refresh_fires_below_threshold(self, user, models):
        up = Upstream(quality=55)  # under the threshold (70), over recut_below (45)
        run = _start(user, up, scenes=2, seed=3,
                     settings={"dice": {"continue": 100, "camera": 0, "cut": 0, "callback": 0}})
        _drive(up)
        s0, s1 = _scenes(run)
        assert s1.kind == "continue"
        assert s1.draw["refresh"]["fire"] is True and s1.draw["refresh"]["quality"] == 55
        assert s1.draw["refresh"]["threshold"] == 70
        assert s1.draw["recut"]["fire"] is False and s1.draw["forced"] is None
        assert s1.frame_source == "refreshed"
        assert s1.refreshed_from_id == s0.last_frame_id
        assert s1.start_frame_id != s0.last_frame_id
        edits = up.urls("/images/edits")
        assert len(edits) == 1
        assert [f[0] for f in edits[0]["files"]] == ["image"]
        assert dict(edits[0]["data"])["prompt"] == P.REFRESH_PROMPT
        ref_step = EndlessStep.objects.get(scene=s1, kind="refresh")
        assert ref_step.job.payload["edit"] is True
        assert ref_step.job.assets.filter(kind=MediaAsset.INPUT_IMAGE).count() == 1

    def test_no_refresh_above_threshold(self, user, models):
        up = Upstream(quality=80)
        run = _start(user, up, scenes=2, seed=3,
                     settings={"dice": {"continue": 100, "camera": 0, "cut": 0, "callback": 0}})
        _drive(up)
        s1 = _scenes(run)[1]
        assert s1.draw["refresh"]["fire"] is False and s1.frame_source == "carried"
        assert not up.urls("/images/edits")

    def test_every_n_policy(self, user, models):
        up = Upstream(quality=99)
        run = _start(user, up, scenes=3, seed=3, settings={
            "dice": {"continue": 100, "camera": 0, "cut": 0, "callback": 0},
            "refresh": {"policy": "every_n", "every": 2}})
        _drive(up)
        fired = [s.index for s in _scenes(run) if (s.draw.get("refresh") or {}).get("fire")]
        assert fired == [2]


class TestRecut:
    def _run(self, user, up, **dice):
        return _start(user, up, scenes=3, seed=3, settings={
            "dice": {"continue": 100, "camera": 0, "cut": 0, "callback": 0, **dice}})

    def test_low_quality_forces_a_cut(self, user, models):
        # Scene 1 looks at a ruined frame (30 < 45); scene 2 at a good one.
        up = Upstream(quality=lambda n: 30 if n == 1 else 90)
        run = self._run(user, up)
        _drive(up)
        s0, s1, s2 = _scenes(run)
        assert s1.status == "done" and s1.kind == "cut" and s1.frame_source == "cut"
        assert s1.draw["forced"] == "unusable_frame"
        assert s1.draw["recut"] == {"quality": 30, "usable": True, "below": 45, "fire": True,
                                    "applied": True, "kind": "continue"}
        assert "refresh" not in s1.draw  # painted, not touched up
        assert s1.start_frame_id and s1.start_frame_id != s0.last_frame_id
        # The writer named no references; the most recent good frame is used.
        assert s1.reference_scenes == [0]
        assert s1.draw["reference"]["rule"] == "most_recent_good"
        frame = EndlessStep.objects.get(scene=s1, kind="frame")
        assert frame.job.payload["edit"] is True
        assert frame.detail["asked"]["references"] == [{"scene": 0, "asset": s0.start_frame.public_id}]
        # The ideas and writer prompts know the frame was unusable.
        ideate = EndlessStep.objects.get(scene=s1, kind="ideate")
        assert "unusable frame" in ideate.detail["asked"]["prompt"]
        assert s2.kind == "continue" and s2.draw["recut"]["fire"] is False

    def test_unusable_forces_a_cut_even_after_a_cut(self, user, models):
        # Scene 1 recuts (quality); scene 2 follows a cut but its frame is
        # flagged unusable, so it is cut again despite the no-two-cuts rule.
        up = Upstream(quality=lambda n: 20 if n == 1 else 88,
                      usable=lambda n: n != 2)
        run = self._run(user, up)
        _drive(up)
        s0, s1, s2 = _scenes(run)
        assert s1.kind == "cut" and s1.draw["forced"] == "unusable_frame"
        assert s2.draw["weights"]["kind"].get("cut") is None  # the dice could not cut
        assert s2.kind == "cut" and s2.frame_source == "cut"
        assert s2.draw["forced"] == "unusable_frame"
        assert s2.draw["recut"]["usable"] is False and s2.draw["recut"]["quality"] == 88
        assert s2.reference_scenes == [0, 1]

    def test_recut_is_deterministic(self, user, models):
        a = self._run(user, Upstream(quality=30))
        _drive(Upstream(quality=30))
        b_user = User.objects.create_user(email="r@example.com", password="x")
        b = self._run(b_user, Upstream(quality=30))
        _drive(Upstream(quality=30))
        ka = [(s.kind, s.draw.get("forced"), s.reference_scenes) for s in _scenes(a)]
        kb = [(s.kind, s.draw.get("forced"), s.reference_scenes) for s in _scenes(b)]
        assert ka == kb and [k for k, *_ in ka] == ["cut", "cut", "cut"]

    def test_recut_below_zero_never_recuts(self, user, models):
        up = Upstream(quality=10)
        run = _start(user, up, scenes=2, seed=3, settings={
            "dice": {"continue": 100, "camera": 0, "cut": 0, "callback": 0},
            "refresh": {"recut_below": 0}})
        _drive(up)
        s1 = _scenes(run)[1]
        assert s1.kind == "continue" and s1.frame_source == "refreshed"
        assert s1.draw["recut"]["fire"] is False


class TestCuts:
    def test_cut_paints_with_reference_frames(self, user, models):
        # Scene 0 opens (a cut), scene 1 can't cut again so continues, scene 2 cuts.
        up = Upstream(refs=[1])
        run = _start(user, up, scenes=3, seed=9, settings={
            "dice": {"continue": 0, "camera": 0, "cut": 100, "callback": 0},
            "refresh": {"policy": "never"}})
        _drive(up)
        s0, s1, s2 = _scenes(run)
        assert s1.kind == "continue" and s2.kind == "cut"
        assert s2.frame_source == "cut" and s2.reference_scenes == [0]
        frame = EndlessStep.objects.get(scene=s2, kind="frame")
        assert frame.job.payload["edit"] is True and frame.job.payload["image_count"] == 1
        assert frame.detail["asked"]["references"] == [{"scene": 0, "asset": s0.start_frame.public_id}]
        edits = up.urls("/images/edits")
        assert len(edits) == 1 and [f[0] for f in edits[0]["files"]] == ["image"]
        # The opening had no references: a plain generation.
        assert EndlessStep.objects.get(scene=s0, kind="frame").job.payload.get("edit") is None

    def test_callback_always_reuses_a_frame(self, user, models):
        up = Upstream(refs=[])  # the writer names none; the dice choose
        run = _start(user, up, scenes=5, seed=11, settings={
            "dice": {"continue": 0, "camera": 0, "cut": 0, "callback": 100},
            "refresh": {"policy": "never"}})
        _drive(up)
        scenes = _scenes(run)
        # No callback until four scenes are finished.
        assert [s.kind for s in scenes[1:4]] == ["continue"] * 3
        cb = scenes[4]
        assert cb.kind == "callback" and cb.frame_source == "cut"
        assert len(cb.reference_scenes) == 1
        assert cb.reference_scenes[0] in range(0, 3)  # never the scene just before
        assert cb.draw["reference"]["picked"] == cb.reference_scenes[0]


class TestFailures:
    def test_ideate_retry_then_skip_forward(self, user, models):
        # Scene 1's ideas are garbage twice: the scene fails, scene 2 starts
        # from scene 0's last frame.
        def ideate(n):
            return "not json" if n in (2, 3) else None
        up = Upstream(ideate_text=ideate)
        run = _start(user, up, scenes=2, seed=4, settings={
            "dice": {"continue": 100, "camera": 0, "cut": 0, "callback": 0},
            "refresh": {"policy": "never"}})
        _drive(up)
        run.refresh_from_db()
        scenes = _scenes(run)
        assert [s.status for s in scenes] == ["done", "failed", "done"]
        assert scenes[1].error
        assert EndlessStep.objects.filter(scene=scenes[1], kind="ideate").count() == 2
        assert scenes[2].start_frame_id == scenes[0].last_frame_id
        assert run.status == "done" and run.state["failures_in_row"] == 0

    def test_too_few_options_accepted_on_second_try(self, user, models):
        up = Upstream(n_options=4)  # asked for 20, need 10 first time, 3 second
        run = _start(user, up, scenes=1, seed=4)
        _drive(up)
        s0 = _scenes(run)[0]
        assert s0.status == "done" and len(s0.options) == 4
        attempts = list(EndlessStep.objects.filter(scene=s0, kind="ideate")
                        .values_list("attempt", "status"))
        assert attempts == [(1, "failed"), (2, "done")]

    def test_three_failed_scenes_stop_the_run(self, user, models):
        up = Upstream(video_fail=lambda n: n > 1)  # only the first clip works
        run = _start(user, up, scenes=6, seed=4, settings={
            "dice": {"continue": 100, "camera": 0, "cut": 0, "callback": 0},
            "refresh": {"policy": "never"}})
        _drive(up)
        run.refresh_from_db()
        scenes = _scenes(run)
        assert run.status == "error"
        assert [s.status for s in scenes] == ["done", "failed", "failed", "failed"]
        assert "3 scenes in a row" in run.state["error"]
        # Each failed scene filmed twice (a fresh step after the job failed).
        assert EndlessStep.objects.filter(scene=scenes[1], kind="film").count() == 2
        # Every failed scene started from the last good frame.
        assert all(s.start_frame_id == scenes[0].last_frame_id for s in scenes[1:])


class TestControls:
    def test_pause_finishes_step_then_waits(self, user, models):
        up = Upstream()
        run = _start(user, up, scenes=2, seed=2)
        endless.pause(run)
        _drive(up)
        run.refresh_from_db()
        s0 = _scenes(run)[0]
        assert run.status == "paused"
        assert s0.picked is not None  # the ideas in flight landed
        assert not EndlessStep.objects.filter(scene=s0, kind="write").exists()
        assert endless.current(run) == {"scene": 0, "step": None}
        endless.resume(run)
        _drive(up)
        run.refresh_from_db()
        assert run.status == "done" and len(_scenes(run)) == 2

    def test_stop_then_extend(self, user, models):
        up = Upstream()
        run = _start(user, up, scenes=1, seed=2)
        endless.stop(run)
        _drive(up)
        run.refresh_from_db()
        assert run.status == "stopped" and run.finished_at
        endless.extend(run, 1)
        run.refresh_from_db()
        assert run.target_scenes == 2 and run.status == "running"
        _drive(up)
        run.refresh_from_db()
        assert run.status == "done"
        assert [s.status for s in _scenes(run)] == ["done", "done"]

    def test_extend_a_done_run(self, user, models):
        up = Upstream()
        run = _start(user, up, scenes=1, seed=2)
        _drive(up)
        run.refresh_from_db()
        assert run.status == "done"
        endless.extend(run, 2)
        _drive(up)
        run.refresh_from_db()
        assert run.status == "done" and len(_scenes(run)) == 3

    def test_steer_applies_from_next_ideate(self, user, models):
        up = Upstream()
        run = _start(user, up, scenes=2, seed=2)
        endless.steer(run, "bring the city closer")
        run.refresh_from_db()
        assert run.notes[0]["from_scene"] == 1  # scene 0's ideas are already asked for
        _drive(up)
        ideates = [kw["json"]["messages"][1]["content"] for kw in up.urls("/chat/completions")
                   if kw["json"]["messages"][0]["content"] == P.IDEATE_SYSTEM]
        assert len(ideates) == 2
        assert "bring the city closer" not in ideates[0]
        assert "bring the city closer" in ideates[1]

    def test_second_run_queues(self, user, models):
        up = Upstream()
        a = _start(user, up, scenes=1, seed=1)
        b = _start(user, up, scenes=1, seed=2)
        a.refresh_from_db()
        b.refresh_from_db()
        assert (a.status, b.status) == ("running", "queued")
        assert not EndlessScene.objects.filter(video=b).exists()
        _drive(up)
        a.refresh_from_db()
        b.refresh_from_db()
        assert (a.status, b.status) == ("done", "done")
        assert b.started_at >= a.finished_at

    def test_tick_restarts_quiet_runs(self, user, models):
        up = Upstream()
        run = _start(user, up, scenes=1, seed=1)
        with patch("apps.inference.endless.on_job_finished"):  # the hook is lost
            with patch("apps.inference.openai_views.requests.post", side_effect=up):
                jobs.process_jobs_inline()
        run.refresh_from_db()
        assert run.status == "running"
        assert endless.tick() == 1
        _drive(up)
        run.refresh_from_db()
        assert run.status == "done"

    def test_redelivered_advance_never_asks_twice(self, user, models):
        run = _start(user, Upstream(), scenes=1, seed=1)
        n = InferenceRequest.objects.filter(user=user).count()
        endless.advance(run.id)
        endless.advance(run.id)
        assert InferenceRequest.objects.filter(user=user).count() == n == 1

    def test_lease_marks_dirty(self, user, models):
        from django.core.cache import cache

        run = _start(user, Upstream(), scenes=1, seed=1)
        cache.add(endless._lease_key(run.id), 1)
        endless.advance(run.id)
        assert cache.get(endless._dirty_key(run.id))
        cache.delete(endless._lease_key(run.id))


# --- API -------------------------------------------------------------------------


class TestAPI:
    def test_create_get_list(self, user, models):
        c = _client(user)
        with patch("apps.inference.openai_views.requests.post", side_effect=Upstream()):
            r = c.post("/v1/endless", {"brief": "rain over a harbour", "scenes": 2, "seed": 7,
                                       "settings": {"ideas": {"count": 5}}}, format="json")
        assert r.status_code == 201, r.content
        body = r.json()
        assert body["status"] == "running" and body["seed"] == "7"
        assert body["settings"]["ideas"]["count"] == 5
        assert body["current"] == {"scene": 0, "step": "ideate"}
        for key in ("id", "title", "brief", "status", "target_scenes", "scenes_done", "seconds",
                    "cover_url", "film_url", "created", "started_at", "finished_at", "error",
                    "current", "seed", "settings", "notes", "events", "scenes"):
            assert key in body
        scene = body["scenes"][0]
        step = scene["steps"][0]
        assert step["kind"] == "ideate" and step["request"]["inference_type"] == "LLM"
        assert step["request"]["id"] == InferenceRequest.objects.get().public_id
        _drive(Upstream(n_options=5))
        r = c.get(f"/v1/endless/{body['id']}/")
        full = r.json()
        assert full["status"] == "done" and full["scenes_done"] == 2 and full["seconds"] == 10.0
        sc = full["scenes"][1]
        for key in ("start_frame", "clip", "last_frame"):
            assert set(sc[key]) == {"id", "url"}
        assert full["cover_url"]
        lst = c.get("/v1/endless?limit=10").json()
        assert lst["count"] == 1 and lst["data"][0]["id"] == body["id"]
        assert lst["data"][0]["scenes_done"] == 2 and "scenes" not in lst["data"][0]

    def test_validation_errors(self, user, models):
        c = _client(user)
        assert c.post("/v1/endless", {"scenes": 2}, format="json").status_code == 400
        assert c.post("/v1/endless", {"brief": "x", "scenes": 501}, format="json").status_code == 400
        r = c.post("/v1/endless", {"brief": "x", "settings": {"nope": 1}}, format="json")
        assert r.status_code == 400 and "nope" in r.json()["error"]["message"]
        r = c.post("/v1/endless", {"brief": "x", "start_image": "asset:missing"}, format="json")
        assert r.status_code == 400

    def test_start_image(self, user, models):
        a = MediaAsset(user=user, kind=MediaAsset.OUTPUT_IMAGE, content_type="image/png")
        a.file.save("start.png", ContentFile(PNG), save=False)
        a.save()
        up = Upstream()
        run = _start(user, up, scenes=1, seed=1, start_image=f"asset:{a.public_id}",
                     settings={"refresh": {"policy": "never"}})
        _drive(up)
        s0 = _scenes(run)[0]
        assert s0.kind == "continue" and s0.frame_source == "carried"
        assert s0.start_frame_id == a.id and s0.look and s0.status == "done"
        run.refresh_from_db()
        assert run.cover_id == a.id

    def test_owner_only(self, user, other, models):
        run = _start(user, Upstream(), scenes=1, seed=1)
        c = _client(other)
        assert c.get(f"/v1/endless/{run.public_id}").status_code == 404
        assert c.post(f"/v1/endless/{run.public_id}/pause").status_code == 404
        assert c.patch(f"/v1/endless/{run.public_id}", {"title": "x"}, format="json").status_code == 404
        assert c.delete(f"/v1/endless/{run.public_id}").status_code == 404
        assert c.get("/v1/endless").json()["count"] == 0
        assert APIClient().get("/v1/endless").status_code in (401, 403)

    def test_guests_are_refused(self, models):
        guest = User.objects.create_user(email="guest@example.com", password="x")
        guest.account_type = guest.AccountType.GUEST
        guest.save()
        assert _client(guest).get("/v1/endless").status_code == 403

    def test_async_disabled(self, user, models, settings):
        settings.ASYNC_ENABLED = False
        settings.CELERY_TASK_ALWAYS_EAGER = False
        r = _client(user).post("/v1/endless", {"brief": "x"}, format="json")
        assert r.status_code == 503

    def test_actions(self, user, models):
        c = _client(user)
        run = _start(user, Upstream(), scenes=1, seed=1)
        base = f"/v1/endless/{run.public_id}"
        r = c.post(f"{base}/steer", {"text": "more fog"}, format="json")
        assert r.status_code == 200 and r.json()["notes"][0]["text"] == "more fog"
        assert c.post(f"{base}/steer", {}, format="json").status_code == 400
        assert c.post(f"{base}/pause").json()["status"] == "paused"
        assert c.post(f"{base}/pause").status_code == 409
        assert c.post(f"{base}/resume").json()["status"] == "running"
        assert c.post(f"{base}/stop").json()["status"] == "stopped"
        r = c.post(f"{base}/extend", {"scenes": 3}, format="json")
        assert r.status_code == 200 and r.json()["target_scenes"] == 4
        assert c.post(f"{base}/extend", {"scenes": 0}, format="json").status_code == 400
        r = c.patch(base, {"title": "Harbour", "visibility": "SECRET"}, format="json")
        assert r.json()["title"] == "Harbour" and r.json()["visibility"] == "SECRET"
        assert c.patch(base, {"visibility": "WORLD"}, format="json").status_code == 400
        assert c.patch(base, {"seed": 1}, format="json").status_code == 400
        assert c.post(f"{base}/assemble", {}, format="json").status_code == 409  # no clips yet
        assert c.get("/v1/endless/defaults").json()["deck_size"] == len(P.DECK)

    def test_defaults(self, user, models):
        d = _client(user).get("/v1/endless/defaults/").json()
        assert d["settings"] == endless.DEFAULT_SETTINGS
        assert d["dice"]["continue"] == 55
        assert d["models"] == {"language": "qwen", "vision": "qwen", "image": "flux",
                               "video": "ltx"}

    def test_delete_keeps_requests(self, user, models):
        up = Upstream()
        run = _start(user, up, scenes=1, seed=1)
        queued = InferenceRequest.objects.get(user=user)
        assert queued.status == "QUEUED"
        r = _client(user).delete(f"/v1/endless/{run.public_id}")
        assert r.status_code == 204
        assert not EndlessVideo.objects.filter(id=run.id).exists()
        queued.refresh_from_db()
        assert queued.status == "CANCELED"  # no longer needed, so it gives the GPU back


# --- assemble --------------------------------------------------------------------


def _finished_run(user, scenes=2):
    up = Upstream()
    run = _start(user, up, scenes=scenes, seed=1)
    _drive(up)
    run.refresh_from_db()
    assert run.status == "done"
    return run


class TestAssemble:
    def test_assemble_stores_a_film_request(self, user, models):
        run = _finished_run(user)
        song = MediaAsset(user=user, kind=MediaAsset.OUTPUT_AUDIO, content_type="audio/mpeg")
        song.file.save("song.mp3", ContentFile(b"ID3song"), save=False)
        song.save()
        seen = {}

        def fake_build(paths, out, **kw):
            seen.update(kw, paths=len(paths))
            with open(out, "wb") as fh:
                fh.write(b"film")

        with patch("apps.inference.endless.build_film", side_effect=fake_build), \
                patch("apps.inference.endless._probe", return_value=(9.9, True)):
            r = _client(user).post(f"/v1/endless/{run.public_id}/assemble",
                                   {"music": f"asset:{song.public_id}"}, format="json")
        assert r.status_code == 202
        run.refresh_from_db()
        assert seen["paths"] == 2 and seen["music_path"] and seen["fps"] == 24
        film = run.film
        assert film.kind == MediaAsset.OUTPUT_VIDEO and film.duration_seconds == 9.9
        ir = film.inference_request
        assert ir.inference_type == "RENDER" and ir.status == "PROCESSED"
        assert ir.visibility == run.visibility
        assert set(film.derived_from.values_list("id", flat=True)) == {
            *[s.clip_id for s in _scenes(run)], song.id}
        assert run.state["assembled"]["clips"] == 2 and "assembling" not in run.state
        assert r.json()["film_url"]

    def test_assemble_rejects_someone_elses_song(self, user, other, models):
        run = _finished_run(user, scenes=1)
        song = MediaAsset(user=other, kind=MediaAsset.OUTPUT_AUDIO, content_type="audio/mpeg",
                          visibility="SECRET")
        song.file.save("song.mp3", ContentFile(b"ID3"), save=False)
        song.save()
        r = _client(user).post(f"/v1/endless/{run.public_id}/assemble",
                               {"music": song.public_id}, format="json")
        assert r.status_code == 400

    def test_failure_is_recorded(self, user, models):
        run = _finished_run(user, scenes=1)
        with patch("apps.inference.endless.build_film", side_effect=RuntimeError("boom")):
            endless.request_assemble(run)
        run.refresh_from_db()
        assert run.film_id is None and "boom" in run.state["assemble_error"]


def _lavfi_clip(path, color, seconds=1, audio=True):
    args = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
            "-i", f"color=c={color}:s=128x72:r=24:d={seconds}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    args += ["-pix_fmt", "yuv420p", "-shortest", path]
    subprocess.run(args, check=True, capture_output=True)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
class TestRealFFmpeg:
    def test_last_frame_and_join(self, user, tmp_path):
        a, b = str(tmp_path / "a.mp4"), str(tmp_path / "b.mp4")
        _lavfi_clip(a, "red")
        _lavfi_clip(b, "blue", audio=False)
        clip = MediaAsset(user=user, kind=MediaAsset.OUTPUT_VIDEO, content_type="video/mp4")
        with open(b, "rb") as fh:
            clip.file.save("b.mp4", ContentFile(fh.read()), save=False)
        clip.save()
        png = endless.extract_last_frame(clip)
        assert png.startswith(b"\x89PNG")
        out = str(tmp_path / "film.mp4")
        endless.build_film([a, b], out, width=128, height=72, fps=24, workdir=str(tmp_path))
        dur, has_audio = endless._probe(out)
        assert has_audio and 1.8 < dur < 2.1  # two 1 s clips, minus one duplicated frame
        song = str(tmp_path / "song.wav")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                        "-i", "sine=frequency=220:duration=0.7", song], check=True)
        out2 = str(tmp_path / "film2.mp4")
        endless.build_film([a, b], out2, width=128, height=72, fps=24, music_path=song,
                           workdir=str(tmp_path))
        dur2, _ = endless._probe(out2)
        assert abs(dur2 - dur) < 0.15


def test_design_seed_has_endless_runs(db):
    """The design seed makes one finished run and one paused part-way, and
    can be run again."""
    from django.core.management import call_command

    from apps.inference.management.commands.seed_design_data import Command

    call_command("seed_design_data", force=True)
    # Again, just the Endless part (the whole seed takes minutes): it must
    # replace, not duplicate.
    reqs = {k: InferenceRequest.objects.get(share_token=f"design-{t}") for k, t in
            (("llm", "llm"), ("image", "image"), ("video", "video"), ("video_2", "video-2"))}
    owner = reqs["video"].user
    Command()._seed_endless(owner, reqs["video"].provider, reqs)
    assert MediaAsset.objects.filter(user=owner, metadata__endless="design-endless").count() == 8
    done = EndlessVideo.objects.get(public_id="design-endless")
    live = EndlessVideo.objects.get(public_id="design-endless-live")
    assert done.status == "done" and done.scenes.filter(status="done").count() == 4
    assert done.film_id and done.cover_id
    assert live.status == "paused" and endless.current(live)["step"] == "film"
    c = _client(done.user)
    body = c.get("/v1/endless/design-endless").json()
    assert body["scenes_done"] == 4 and body["scenes"][2]["frame_source"] == "refreshed"
    assert c.get("/v1/endless").json()["count"] == 2


def test_mcp_tools(user, models):
    """endless_start / status / steer / extend / assemble through /mcp."""
    from rest_framework.authtoken.models import Token

    tok, _ = Token.objects.get_or_create(user=user)
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {tok.key}")

    def call(name, **args):
        r = c.post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": name, "arguments": args}}, format="json")
        return r.json()["result"]

    names = {t["name"] for t in c.post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                                       format="json").json()["result"]["tools"]}
    assert {"endless_start", "endless_status", "endless_steer", "endless_extend",
            "endless_assemble"} <= names
    with patch("apps.inference.openai_views.requests.post", side_effect=Upstream()):
        r = call("endless_start", brief="tides", scenes=1, seed=3)
    assert r["isError"] is False, r
    rid = r["structuredContent"]["id"]
    assert r["structuredContent"]["status"] == "running"
    r = call("endless_steer", run_id=rid, text="more wind")
    assert r["isError"] is False and r["structuredContent"]["notes"] == ["more wind"]
    r = call("endless_extend", run_id=rid, scenes=1)
    assert r["structuredContent"]["target_scenes"] == 2
    assert call("endless_status")["structuredContent"]["runs"][0]["id"] == rid
    assert call("endless_status", run_id=rid)["structuredContent"]["scenes"][0]["index"] == 0
    assert call("endless_assemble", run_id=rid)["isError"] is True  # no clips yet
    assert call("endless_status", run_id="nope")["isError"] is True
