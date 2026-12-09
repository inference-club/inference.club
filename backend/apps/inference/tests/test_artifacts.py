"""Artifacts API (docs/prd/24-artifacts.md): CRUD, the visibility matrix,
block validation, and media warnings."""
import pytest
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from rest_framework.test import APIClient

from apps.inference.models import Artifact, InferenceRequest, MediaAsset

User = get_user_model()
pytestmark = pytest.mark.django_db

LIST = "/api/inference/artifacts/"


def detail(pid):
    return f"/api/inference/artifacts/{pid}/"


@pytest.fixture
def people(db):
    owner = User.objects.create_user(email="owner@ex.com", password="x")
    other = User.objects.create_user(email="member@ex.com", password="x")
    guest = User.objects.create_user(email="guest@ex.com", password="x")
    guest.account_type = "GUEST"
    guest.save(update_fields=["account_type"])
    return {"owner": owner, "other": other, "guest": guest}


def client_for(user=None):
    c = APIClient()
    if user is not None:
        c.force_authenticate(user)
    return c


def test_create_list_update_delete(people):
    c = client_for(people["owner"])
    r = c.post(LIST, {
        "title": "  Black holes  ",
        "blocks": [
            {"id": "a1", "type": "text", "markdown": "# Hello"},
            {"type": "html", "html": "<canvas></canvas>", "prompt": "a lens", "aspect": "bogus"},
            {"id": "i1", "type": "image", "url": "https://cdn.example/x.png", "junk": 1},
        ],
    }, format="json")
    assert r.status_code == 201, r.content
    a = r.json()
    assert a["title"] == "Black holes"
    assert a["visibility"] == "SECRET"  # private by default
    assert a["can_edit"] is True
    kinds = [b["type"] for b in a["blocks"]]
    assert kinds == ["text", "html", "image"]
    assert a["blocks"][1]["aspect"] == "16/9"  # unknown aspect → default
    assert a["blocks"][1]["id"]  # id assigned
    assert "junk" not in a["blocks"][2]

    r = c.get(LIST)
    assert r.status_code == 200
    card = r.json()["results"][0]
    assert card["public_id"] == a["public_id"]
    assert card["block_count"] == 3
    assert card["cover_url"] == "https://cdn.example/x.png"
    assert "blocks" not in card

    r = c.patch(detail(a["public_id"]), {"title": "New", "visibility": "UNLISTED"}, format="json")
    assert r.status_code == 200
    assert r.json()["title"] == "New"

    assert c.delete(detail(a["public_id"])).status_code == 204
    assert not Artifact.objects.exists()


ALLOWED = {
    "PUBLIC": {"owner", "other", "guest", "anon"},
    "UNLISTED": {"owner", "other", "guest", "anon"},
    "PRIVATE": {"owner", "other"},
    "SECRET": {"owner"},
}


@pytest.mark.parametrize("visibility", list(ALLOWED))
@pytest.mark.parametrize("viewer", ["owner", "other", "guest", "anon"])
def test_read_visibility(people, visibility, viewer):
    art = Artifact.objects.create(user=people["owner"], title="t", visibility=visibility)
    r = client_for(people.get(viewer)).get(detail(art.public_id))
    if viewer in ALLOWED[visibility]:
        assert r.status_code == 200
        assert r.json()["can_edit"] is (viewer == "owner")
    else:
        assert r.status_code == 404


@pytest.mark.parametrize("method", ["patch", "delete"])
def test_only_owner_can_change(people, method):
    art = Artifact.objects.create(user=people["owner"], title="t", visibility="PUBLIC")
    c = client_for(people["other"])
    r = getattr(c, method)(detail(art.public_id), {"title": "mine now"}, format="json")
    assert r.status_code == 404
    art.refresh_from_db()
    assert art.title == "t"
    assert client_for().patch(detail(art.public_id), {"title": "x"}, format="json").status_code in (401, 403)


def test_list_is_only_mine(people):
    Artifact.objects.create(user=people["other"], title="theirs", visibility="PUBLIC")
    Artifact.objects.create(user=people["owner"], title="mine")
    r = client_for(people["owner"]).get(LIST)
    assert [x["title"] for x in r.json()["results"]] == ["mine"]
    assert client_for().get(LIST).status_code in (401, 403)


@pytest.mark.parametrize("blocks, message", [
    ("nope", "list"),
    ([{"type": "script"}], "unknown type"),
    ([{"type": "image", "url": "javascript:alert(1)"}], "http"),
    ([{"type": "html", "html": "x" * 600_001}], "too long"),
    ([{"type": "text", "markdown": {"a": 1}}], "text"),
    ([{"type": "text"}] * 201, "at most"),
])
def test_block_validation(people, blocks, message):
    r = client_for(people["owner"]).post(LIST, {"title": "t", "blocks": blocks}, format="json")
    assert r.status_code == 400
    assert message in str(r.json())


def test_duplicate_block_ids_are_replaced(people):
    r = client_for(people["owner"]).post(LIST, {"blocks": [
        {"id": "same", "type": "text", "markdown": "a"},
        {"id": "same", "type": "text", "markdown": "b"},
    ]}, format="json")
    ids = [b["id"] for b in r.json()["blocks"]]
    assert ids[0] == "same" and ids[1] != "same"


def _asset(user, request_visibility):
    ir = InferenceRequest.objects.create(
        user=user, inference_type="IMAGE", payload={}, visibility=request_visibility,
    )
    a = MediaAsset(user=user, inference_request=ir, kind=MediaAsset.OUTPUT_IMAGE,
                   content_type="image/png")
    a.file.save("x.png", ContentFile(b"png"), save=True)
    return a


def test_media_warnings_flag_narrower_media(people):
    owner = people["owner"]
    secret = _asset(owner, "SECRET")
    shared = _asset(owner, "UNLISTED")
    art = Artifact.objects.create(user=owner, visibility="UNLISTED", blocks=[
        {"id": "a", "type": "image", "url": f"/api/inference/assets/{secret.public_id}/"},
        {"id": "b", "type": "image", "url": "https://x/y.png", "asset_id": shared.public_id},
    ])
    r = client_for(owner).get(detail(art.public_id))
    warnings = r.json()["media_warnings"]
    assert [w["asset_id"] for w in warnings] == [secret.public_id]
    # Viewers never see the owner's warnings.
    assert client_for().get(detail(art.public_id)).json()["media_warnings"] == []
    # An only-me artifact can't have a narrower audience problem.
    art.visibility = "SECRET"
    art.save()
    assert client_for(owner).get(detail(art.public_id)).json()["media_warnings"] == []
