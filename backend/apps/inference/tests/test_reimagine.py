"""Lost in Description rounds: owner-only CRUD, telephone chains, validation."""
import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.inference.models import Reimagining

User = get_user_model()
pytestmark = pytest.mark.django_db

LIST = "/api/inference/reimaginings/"


def detail(pid):
    return f"/api/inference/reimaginings/{pid}/"


@pytest.fixture
def owner(db):
    return User.objects.create_user(email="owner@ex.com", password="x")


@pytest.fixture
def other(db):
    return User.objects.create_user(email="other@ex.com", password="x")


def client_for(user=None):
    c = APIClient()
    if user is not None:
        c.force_authenticate(user)
    return c


def start(c, **extra):
    body = {
        "source_url": "/api/inference/assets/abc123/",
        "source_asset_id": "abc123",
        "source_width": 1280,
        "source_height": 960,
        "describer": "qwen/qwen4-35b-a3b-fp8",
        **extra,
    }
    r = c.post(LIST, body, format="json")
    assert r.status_code == 201, r.data
    return r.data


def test_full_round_is_saved_stage_by_stage(owner):
    c = client_for(owner)
    d = start(c)
    assert d["status"] == "describing"
    assert d["round"] == 1 and d["parent"] is None
    pid = d["public_id"]

    r = c.patch(detail(pid), {
        "status": "painting",
        "title": "Red Fox in Winter",
        "description": "# Red Fox\n\n## Prompt\nA fox.",
        "prompt": "A fox.",
        "painter": "flux-3-image-klein-fp8",
        "width": 1184,
        "height": 880,
    }, format="json")
    assert r.status_code == 200, r.data

    r = c.patch(detail(pid), {
        "status": "done",
        "output_url": "/api/inference/assets/out999/",
        "output_asset_id": "out999",
        "score": 72,
        "judge": {"kept": ["fox", "snow"], "lost": ["faces the other way"], "verdict": "Close!", "junk": 1},
        "timings": {"describe": 21.44, "paint": "17.1", "other": 3},
    }, format="json")
    assert r.status_code == 200, r.data
    assert r.data["judge"] == {"kept": ["fox", "snow"], "lost": ["faces the other way"], "verdict": "Close!"}
    assert r.data["timings"] == {"describe": 21.4, "paint": 17.1}

    listed = c.get(LIST).data
    assert [x["public_id"] for x in listed] == [pid]
    assert listed[0]["score"] == 72


def test_list_is_newest_first_even_with_children(owner):
    c = client_for(owner)
    a = start(c)
    b = start(c, parent=a["public_id"])
    d = start(c)
    assert [x["public_id"] for x in c.get(LIST).data] == [d["public_id"], b["public_id"], a["public_id"]]


def test_owner_only(owner, other):
    pid = start(client_for(owner))["public_id"]
    o = client_for(other)
    assert o.get(detail(pid)).status_code == 404
    assert o.patch(detail(pid), {"title": "mine"}, format="json").status_code == 404
    assert o.delete(detail(pid)).status_code == 404
    assert o.get(LIST).data == []
    anon = client_for()
    assert anon.get(LIST).status_code in (401, 403)
    assert anon.get(detail(pid)).status_code in (401, 403)


def test_passing_it_on_chains_rounds(owner, other):
    c = client_for(owner)
    first = start(c)
    second = start(c, parent=first["public_id"], source_url="/api/inference/assets/out1/")
    third = start(c, parent=second["public_id"], source_url="/api/inference/assets/out2/")
    assert (second["round"], third["round"]) == (2, 3)
    assert c.get(detail(first["public_id"])).data["children"] == 1

    # Someone else's round can't be a parent, and a parent can't be swapped later.
    r = client_for(other).post(LIST, {"source_url": "/x.png", "parent": first["public_id"]}, format="json")
    assert r.status_code == 400
    r = c.patch(detail(third["public_id"]), {"parent": first["public_id"]}, format="json")
    assert r.status_code == 400

    # Deleting a round keeps its descendants.
    assert c.delete(detail(second["public_id"])).status_code == 204
    orphan = Reimagining.objects.get(public_id=third["public_id"])
    assert orphan.parent is None and orphan.round == 3


@pytest.mark.parametrize("body", [
    {"source_url": "javascript:alert(1)"},
    {"source_url": ""},
    {"source_url": "/ok.png", "output_url": "data:image/png;base64,AAAA"},
    {"source_url": "/ok.png", "score": 101},
    {"source_url": "/ok.png", "judge": ["not", "a", "dict"]},
    {"source_url": "/ok.png", "timings": {"paint": "fast"}},
    {"source_url": "/ok.png", "status": "exploded"},
])
def test_rejects_bad_input(owner, body):
    assert client_for(owner).post(LIST, body, format="json").status_code == 400


def test_server_owned_fields_are_ignored(owner, other):
    c = client_for(owner)
    d = start(c, round=9, public_id="chosen", user=other.id)
    assert d["round"] == 1 and d["public_id"] != "chosen"
    assert Reimagining.objects.get(public_id=d["public_id"]).user_id == owner.id
