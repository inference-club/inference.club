"""Previews: small, cached, and never easier to see than the original."""
import io
import shutil
import subprocess

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from PIL import Image
from rest_framework.test import APIClient

from apps.inference.models import MediaAsset
from apps.inference.thumbs import pick_width, thumb_key

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage",
                    "OPTIONS": {"location": str(tmp_path)}},
    }


@pytest.fixture
def owner(django_user_model):
    return django_user_model.objects.create_user(email="t@example.com", password="x")


def make(owner, kind="OUTPUT_IMAGE", size=(1200, 600), visibility="SECRET", data=None, name="a.png"):
    if data is None:
        buf = io.BytesIO()
        Image.effect_noise(size, 60).convert("RGB").save(buf, "PNG")
        data = buf.getvalue()
    a = MediaAsset(user=owner, kind=kind, visibility=visibility, content_type="image/png",
                   size_bytes=len(data))
    a.file.save(name, ContentFile(data))
    return a


def get(user, url):
    c = APIClient()
    if user:
        c.force_authenticate(user)
    return c.get(url)


def test_width_ladder():
    assert [pick_width(v) for v in ("1", "300", "99999", "0", "x", None)] == [
        160, 320, 1080, None, None, None]


def test_scales_down_and_caches(owner):
    a = make(owner)
    r = get(owner, f"/api/inference/assets/{a.public_id}/?w=300")
    assert r.status_code == 200 and r["Content-Type"] == "image/webp"
    assert Image.open(io.BytesIO(r.content)).size == (320, 160)
    assert len(r.content) < a.size_bytes / 4
    assert r["Cache-Control"].startswith("private")
    assert default_storage.exists(thumb_key(a, 320))


def test_never_scales_up(owner):
    a = make(owner, size=(100, 50))
    r = get(owner, f"/api/inference/assets/{a.public_id}/?w=640")
    assert Image.open(io.BytesIO(r.content)).size == (100, 50)


def test_private_media_stays_private(owner):
    a = make(owner)
    assert get(None, f"/api/inference/assets/{a.public_id}/?w=320").status_code in (401, 403)
    assert get(None, f"/api/inference/thumb/?key={a.file.name}&w=320").status_code in (401, 403)


def test_by_storage_key(owner):
    a = make(owner, visibility="PUBLIC")
    r = get(None, f"/api/inference/thumb/?key={a.file.name}&w=320")
    assert r.status_code == 200 and r["Cache-Control"].startswith("public")
    assert get(None, "/api/inference/thumb/?key=../../etc/passwd&w=320").status_code == 404


def test_original_unchanged_without_w(owner):
    a = make(owner)
    r = get(owner, f"/api/inference/assets/{a.public_id}/")
    assert r["Content-Type"] == "image/png"


def test_broken_image_is_404(owner):
    a = make(owner, data=b"not an image")
    assert get(owner, f"/api/inference/assets/{a.public_id}/?w=320").status_code == 404


def test_deleting_the_asset_drops_previews(owner):
    a = make(owner)
    get(owner, f"/api/inference/assets/{a.public_id}/?w=320")
    key = thumb_key(a, 320)
    a.delete()
    assert not default_storage.exists(key)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_video_gives_a_frame(owner, tmp_path):
    clip = tmp_path / "c.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=640x360:d=1",
                    "-pix_fmt", "yuv420p", str(clip)], check=True)
    a = make(owner, kind="OUTPUT_VIDEO", data=clip.read_bytes(), name="c.mp4")
    r = get(owner, f"/api/inference/assets/{a.public_id}/?w=320")
    assert Image.open(io.BytesIO(r.content)).size == (320, 180)


def test_big_photos_decode_small_and_keep_their_orientation():
    from types import SimpleNamespace

    from apps.inference import thumbs

    exif = Image.Exif()
    exif[0x0112] = 6  # stored lying down, shown upright
    buf = io.BytesIO()
    Image.new("RGB", (4000, 3000), "teal").save(buf, "JPEG", exif=exif)
    seen = []
    real = thumbs.ImageOps.exif_transpose
    asset = SimpleNamespace(kind="INPUT_IMAGE", file=SimpleNamespace(open=lambda mode: io.BytesIO(buf.getvalue())))
    thumbs.ImageOps.exif_transpose = lambda im: (seen.append(im.size), real(im))[1]
    try:
        out = Image.open(io.BytesIO(thumbs._render(asset, 320)))
    finally:
        thumbs.ImageOps.exif_transpose = real
    assert out.size == (320, 427)
    assert max(seen[0]) <= 1000
