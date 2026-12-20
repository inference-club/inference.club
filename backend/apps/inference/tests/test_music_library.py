"""Music library metadata: song tags + titles at generation time, owner
edits, tag filters on request lists, the per-facet tag counts endpoint, and
the album/playlist ``kind`` on collections."""
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.inference import jobs
from apps.inference.models import Batch, Collection, InferenceRequest
from apps.inference.music_tags import TagError, facet_counts, normalize_tag, normalize_tags

from apps.inference.models import (
    Provider, ProviderModel, ProviderService, link_catalog_model,
)

User = get_user_model()


def _tiny_wav(seconds=1.0, rate=8000) -> bytes:
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return buf.getvalue()


def _music_model(u, name="acestep-v15-turbo"):
    from django.utils import timezone

    p = Provider.objects.create(
        user=u, name="node", tailnet_hostname="n1",
        is_active=True, accepting_requests=True, last_seen_at=timezone.now(),
    )
    svc = ProviderService.objects.create(
        provider=p, name="ace-step", engine="other", service_type="music",
        access_policy=ProviderService.ACCESS_AUTHENTICATED,
    )
    pm = ProviderModel(provider=p, name=name, service=svc)
    link_catalog_model(pm)
    pm.save()
    return pm


class _FakeAudioResp:
    def __init__(self, content, status=200, content_type="audio/wav"):
        self.content = content
        self.status_code = status
        self.ok = 200 <= status < 300
        self.headers = {"content-type": content_type}
        self.text = ""

pytestmark = pytest.mark.django_db

TAGS = [
    "kind:rhythm", "family:afro-cuban", "style:rumba-guaguanco", "region:cuba",
    "instrument:congas", "instrument:claves", "meter:4-4", "mood:earthy",
]


@pytest.fixture
def user(db):
    return User.objects.create_user(email="lib@example.com", password="x")


@pytest.fixture
def other(db):
    return User.objects.create_user(email="other@example.com", password="x")


def _client(u=None):
    c = APIClient()
    if u is not None:
        c.force_authenticate(user=u)
    return c


def _song(u, title="", tags=(), visibility="PUBLIC", status="PROCESSED", seconds=40.0):
    return InferenceRequest.objects.create(
        user=u, inference_type="MUSIC", payload={"prompt": f"{title} groove", "bpm": 96},
        status=status, visibility=visibility, title=title, tags=list(tags),
        audio_seconds=seconds,
    )


# --- validation ----------------------------------------------------------------


class TestNormalize:
    def test_meter_slash_folds_to_dash(self):
        assert normalize_tag("meter:6/8") == "meter:6-8"

    def test_lowercases_folds_spaces_and_dedupes(self):
        assert normalize_tags(["Family:Afro Cuban", "family:afro-cuban", " MOOD:Earthy "]) == [
            "family:afro-cuban", "mood:earthy",
        ]

    def test_none_is_empty(self):
        assert normalize_tags(None) == []

    @pytest.mark.parametrize("bad", [
        "family:afro-cuban",  # not a list
        [1],
        ["no-colon"],
        [":value"],
        ["facet:"],
        ["9facet:x"],
        ["style:" + "x" * 80],
        [f"instrument:i{n}" for n in range(33)],
    ])
    def test_rejects(self, bad):
        with pytest.raises(TagError):
            normalize_tags(bad)

    def test_facet_counts_orders_known_facets_first(self):
        out = facet_counts([["zeta:a", "family:x", "style:b"], ["family:x", "style:c"]])
        assert list(out) == ["family", "style", "zeta"]
        assert out["family"] == [{"value": "x", "tag": "family:x", "count": 2}]
        assert [e["value"] for e in out["style"]] == ["b", "c"]


# --- generation: sync, async, batch ---------------------------------------------


class TestGenerationStoresTagsAndTitle:
    def test_sync_sets_title_and_tags_on_the_row(self, user):
        _music_model(user)
        with patch(
            "apps.inference.openai_views.requests.post",
            return_value=_FakeAudioResp(_tiny_wav(1.0)),
        ) as post:
            resp = _client(user).post("/v1/music/generations", {
                "model": "acestep-v15-turbo", "prompt": "congas and claves",
                "title": "Rumba  guaguancó", "bpm": 100,
                "tags": ["KIND:rhythm", "family:Afro-Cuban", "instrument:congas"],
            }, format="json")
        assert resp.status_code == 200, resp.content
        ir = InferenceRequest.objects.get(inference_type="MUSIC")
        assert ir.title == "Rumba guaguancó"
        assert ir.tags == ["kind:rhythm", "family:afro-cuban", "instrument:congas"]
        assert ir.payload["tags"] == ir.tags
        # Library metadata never reaches the model server.
        forwarded = post.call_args.kwargs["json"]
        assert "tags" not in forwarded and "title" not in forwarded
        assert forwarded["bpm"] == 100

    def test_bad_tags_are_a_400_before_any_work(self, user):
        _music_model(user)
        with patch("apps.inference.openai_views.requests.post") as post:
            resp = _client(user).post("/v1/music/generations", {
                "model": "acestep-v15-turbo", "prompt": "x", "tags": ["congas"],
            }, format="json")
        assert resp.status_code == 400
        assert resp.json()["error"]["type"] == "invalid_tags"
        post.assert_not_called()
        assert not InferenceRequest.objects.exists()

    def test_async_job_is_named_and_tagged_while_queued(self, user, settings):
        settings.ASYNC_ENABLED = True
        _music_model(user)
        resp = _client(user).post("/v1/music/generations", {
            "model": "acestep-v15-turbo", "prompt": "taiko", "async": True,
            "title": "Taiko", "tags": ["family:japanese", "instrument:taiko"],
            "collection": "Rhythms of Japan",
        }, format="json")
        assert resp.status_code == 202, resp.content
        job = InferenceRequest.objects.get(id=resp.json()["id"])
        assert job.status == "QUEUED"
        assert job.title == "Taiko"
        assert job.tags == ["family:japanese", "instrument:taiko"]
        assert Collection.objects.get(user=user, name="Rhythms of Japan").items.count() == 1
        # The job envelope (GET /v1/jobs/<id>) carries them too.
        data = _client(user).get(f"/v1/jobs/{job.id}").json()
        assert data["title"] == "Taiko" and data["tags"] == job.tags
        # And they survive the render.
        with patch(
            "apps.inference.openai_views.requests.post",
            return_value=_FakeAudioResp(_tiny_wav(1.0)),
        ):
            jobs.process_jobs_inline()
        job.refresh_from_db()
        assert job.status == "PROCESSED"
        assert job.title == "Taiko" and job.tags == ["family:japanese", "instrument:taiko"]

    def test_batch_items_are_validated_and_tagged(self, user, settings):
        settings.ASYNC_ENABLED = True
        _music_model(user)
        bad = _client(user).post("/v1/batches", {"requests": [
            {"endpoint": "/v1/music/generations",
             "body": {"model": "acestep-v15-turbo", "prompt": "a", "tags": "nope"}},
        ]}, format="json")
        assert bad.status_code == 400
        assert not Batch.objects.exists()
        ok = _client(user).post("/v1/batches", {"requests": [
            {"endpoint": "/v1/music/generations",
             "body": {"model": "acestep-v15-turbo", "prompt": "a", "title": "Bomba",
                      "tags": ["Family:Puerto Rican"]}},
        ]}, format="json")
        assert ok.status_code == 202, ok.content
        job = InferenceRequest.objects.get(inference_type="MUSIC")
        assert job.title == "Bomba" and job.tags == ["family:puerto-rican"]


# --- owner edits -------------------------------------------------------------------


class TestEditTags:
    def test_owner_patches_tags(self, user):
        s = _song(user, "Son clave", ["family:afro-cuban"])
        resp = _client(user).patch(
            f"/api/inference/requests/{s.id}/",
            {"tags": ["family:afro-cuban", "Instrument:Claves"]}, format="json",
        )
        assert resp.status_code == 200, resp.content
        s.refresh_from_db()
        assert s.tags == ["family:afro-cuban", "instrument:claves"]

    def test_invalid_tags_400(self, user):
        s = _song(user, "Son clave")
        resp = _client(user).patch(
            f"/api/inference/requests/{s.id}/", {"tags": ["claves"]}, format="json",
        )
        assert resp.status_code == 400
        assert "tags" in resp.json()

    def test_not_owner_403(self, user, other):
        s = _song(user, "Son clave")
        resp = _client(other).patch(
            f"/api/inference/requests/{s.id}/", {"tags": ["mood:x"]}, format="json",
        )
        assert resp.status_code == 403
        s.refresh_from_db()
        assert s.tags == []


# --- list filters ------------------------------------------------------------------


class TestTagFilters:
    def test_single_and_multi_tag_filters_are_and(self, user):
        a = _song(user, "Rumba", ["family:afro-cuban", "instrument:congas"])
        b = _song(user, "Bembe", ["family:afro-cuban", "instrument:bells", "meter:6-8"])
        _song(user, "Kpanlogo", ["family:west-african", "instrument:congas"])
        c = _client(user)
        ids = lambda r: {x["id"] for x in r.json()["results"]}  # noqa: E731
        assert ids(c.get("/api/inference/requests/?type=MUSIC&tag=family:afro-cuban")) == {a.id, b.id}
        assert ids(c.get(
            "/api/inference/requests/?tag=family:afro-cuban&tag=instrument:congas"
        )) == {a.id}
        assert ids(c.get("/api/inference/requests/?tags=family:afro-cuban,meter:6-8")) == {b.id}
        # Tags are matched case-insensitively (normalized like on write).
        assert ids(c.get("/api/inference/requests/?tag=Family:Afro-Cuban")) == {a.id, b.id}

    def test_serialized_tags_title_bpm(self, user):
        _song(user, "Rumba", ["family:afro-cuban"])
        row = _client(user).get("/api/inference/requests/?type=MUSIC").json()["results"][0]
        assert row["title"] == "Rumba"
        assert row["tags"] == ["family:afro-cuban"]
        assert row["bpm"] == 96

    def test_search_matches_tags_and_sort_title(self, user):
        _song(user, "Zapateado", ["instrument:cajon"])
        _song(user, "Alcatraz", ["instrument:cajon"])
        _song(user, "", ["instrument:cajon"])
        res = _client(user).get(
            "/api/inference/requests/?search=cajon&sort=title"
        ).json()["results"]
        assert [r["title"] for r in res] == ["Alcatraz", "Zapateado", ""]

    def test_network_feed_filter_respects_visibility(self, user, other):
        pub = _song(user, "Pub", ["family:taiko"])
        _song(user, "Secret", ["family:taiko"], visibility="SECRET")
        res = _client(other).get("/api/inference/requests/all/?tag=family:taiko").json()
        assert [r["id"] for r in res["results"]] == [pub.id]

    def test_status_filter(self, user):
        done = _song(user, "Done")
        _song(user, "Queued", status="QUEUED")
        res = _client(user).get("/api/inference/requests/?type=MUSIC&status=processed").json()
        assert [r["id"] for r in res["results"]] == [done.id]


# --- facet counts ------------------------------------------------------------------


class TestFacets:
    def test_mine_counts_by_facet(self, user, other):
        _song(user, "A", ["family:afro-cuban", "instrument:congas", "instrument:claves"])
        _song(user, "B", ["family:afro-cuban", "instrument:congas"])
        _song(user, "C", ["family:west-african", "instrument:djembe"])
        _song(user, "Queued", ["family:afro-cuban"], status="QUEUED")  # not counted
        _song(other, "Theirs", ["family:afro-cuban"])  # not mine
        data = _client(user).get("/api/inference/music/tags/").json()
        assert data["scope"] == "mine"
        assert data["total"] == 3
        assert data["total_seconds"] == 120.0
        assert data["facets"]["family"] == [
            {"value": "afro-cuban", "tag": "family:afro-cuban", "count": 2},
            {"value": "west-african", "tag": "family:west-african", "count": 1},
        ]
        assert data["facets"]["instrument"][0] == {
            "value": "congas", "tag": "instrument:congas", "count": 2,
        }

    def test_tag_narrows_to_co_occurring_values(self, user):
        _song(user, "A", ["family:afro-cuban", "instrument:congas"])
        _song(user, "C", ["family:west-african", "instrument:djembe"])
        data = _client(user).get("/v1/music/tags?tag=family:afro-cuban").json()
        assert data["selected"] == ["family:afro-cuban"]
        assert data["total"] == 1
        assert [e["value"] for e in data["facets"]["instrument"]] == ["congas"]

    def test_all_scope_respects_visibility(self, user, other):
        _song(user, "Pub", ["family:taiko"])
        _song(user, "Members", ["family:taiko"], visibility="PRIVATE")
        _song(user, "Secret", ["family:secret"], visibility="SECRET")
        anon = _client().get("/api/inference/music/tags/?scope=mine").json()
        assert anon["scope"] == "all"  # anonymous callers have no "mine"
        assert anon["facets"] == {"family": [{"value": "taiko", "tag": "family:taiko", "count": 1}]}
        member = _client(other).get("/api/inference/music/tags/?scope=all").json()
        assert member["facets"]["family"] == [
            {"value": "taiko", "tag": "family:taiko", "count": 2},
        ]


# --- collection kind -----------------------------------------------------------------


class TestCollectionKind:
    def test_default_kind_and_patch_to_album(self, user):
        c = _client(user)
        created = c.post("/api/inference/collections/", {"name": "Afro-Cuban"}, format="json").json()
        assert created["kind"] == "collection"
        resp = c.patch(
            f"/api/inference/collections/{created['slug']}/",
            {"kind": "album", "description": "Rhythms of Cuba"}, format="json",
        )
        assert resp.status_code == 200, resp.content
        assert resp.json()["kind"] == "album"
        assert Collection.objects.get(slug=created["slug"]).kind == "album"

    def test_create_with_kind_and_reject_unknown(self, user):
        c = _client(user)
        made = c.post(
            "/api/inference/collections/", {"name": "Late night", "kind": "playlist"},
            format="json",
        )
        assert made.status_code == 201 and made.json()["kind"] == "playlist"
        bad = c.post("/api/inference/collections/", {"name": "X", "kind": "box"}, format="json")
        assert bad.status_code == 400

    def test_list_filter_by_kind(self, user):
        Collection.objects.create(user=user, name="A", slug="a", kind="album")
        Collection.objects.create(user=user, name="P", slug="p", kind="playlist")
        Collection.objects.create(user=user, name="C", slug="c")
        c = _client(user)
        names = lambda q: [x["name"] for x in c.get(f"/api/inference/collections/{q}").json()]  # noqa: E731
        assert names("?kind=album") == ["A"]
        assert sorted(names("?kind=album,playlist")) == ["A", "P"]
        assert sorted(names("")) == ["A", "C", "P"]
