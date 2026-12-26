"""Small previews of stored media.

Generated images average more than a megabyte, and a grid tile shows them a few
hundred pixels wide. ``thumb_response`` serves a WebP no wider than the caller
asked for: images are scaled, videos give one frame. The first request makes
the preview and stores it beside the media, so later ones only read it back.

Access is the asset's own: a preview is never easier to see than its original.
"""
import io
import logging
import os
import subprocess
import tempfile
import threading

from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.http import Http404, HttpResponse
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

# A fixed ladder, so a caller can't fill the bucket with one-pixel variations.
WIDTHS = (160, 320, 640, 1080)
IMAGE_KINDS = {"INPUT_IMAGE", "OUTPUT_IMAGE"}
VIDEO_KINDS = {"INPUT_VIDEO", "OUTPUT_VIDEO"}
QUALITY = 78
# Where the poster frame is taken: past the fade-in many clips start with.
POSTER_SECONDS = 0.5
_image_turn = threading.Lock()
_video_turn = threading.Lock()


def pick_width(raw) -> int | None:
    """The smallest step that covers ``raw`` pixels, or None if it isn't one."""
    try:
        wanted = int(raw)
    except (TypeError, ValueError):
        return None
    if wanted <= 0:
        return None
    return next((w for w in WIDTHS if w >= wanted), WIDTHS[-1])


def can_thumb(asset) -> bool:
    return asset.kind in IMAGE_KINDS or asset.kind in VIDEO_KINDS


def thumb_key(asset, width: int) -> str:
    # ``thumbs/`` is not a public prefix, so on split-bucket storage previews
    # land in the private bucket and always pass through the app's check.
    return f"thumbs/{asset.public_id or asset.pk}/{width}.webp"


def _poster_frame(asset) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "in")
        with asset.file.open("rb") as fh, open(src, "wb") as out:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                out.write(chunk)
        for seek in (str(POSTER_SECONDS), "0"):
            done = subprocess.run(
                ["ffmpeg", "-v", "error", "-threads", "2", "-ss", seek, "-i", src, "-frames:v", "1",
                 "-f", "image2pipe", "-c:v", "png", "-"],
                capture_output=True, timeout=30, check=False,
            )
            if done.stdout:
                return done.stdout
    raise ValueError("no frame could be read")


def _render(asset, width: int) -> bytes:
    if asset.kind in VIDEO_KINDS:
        raw = _poster_frame(asset)
    else:
        with asset.file.open("rb") as fh:
            raw = fh.read()
    with Image.open(io.BytesIO(raw)) as im:
        # JPEGs decode straight to a smaller size: a phone photo takes a few MB
        # instead of well over 100. No effect on other formats. Sized on the
        # short side, as a portrait photo may be stored lying down.
        short = max(1, min(im.size))
        scale = min(1, width * 2 / short)
        im.draft("RGB", (max(1, round(im.width * scale)), max(1, round(im.height * scale))))
        im = ImageOps.exif_transpose(im)
        im = im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB")
        if im.width > width:
            im = im.resize(
                (width, max(1, round(im.height * width / im.width))), Image.Resampling.LANCZOS
            )
        out = io.BytesIO()
        im.save(out, "WEBP", quality=QUALITY, method=4)
        return out.getvalue()


def get_thumb(asset, width: int) -> bytes:
    """The stored preview, made on first use."""
    key = thumb_key(asset, width)
    try:
        with default_storage.open(key, "rb") as fh:
            return fh.read()
    except Exception:  # noqa: BLE001 — each storage backend has its own "missing"
        pass
    # A library page asks for dozens at once. Decoding full-size originals side
    # by side can use up the server's memory, so they take turns.
    with _video_turn if asset.kind in VIDEO_KINDS else _image_turn:
        data = _render(asset, width)
    try:
        default_storage.save(key, ContentFile(data))
    except Exception:  # noqa: BLE001 — still serve it; the next request retries
        logger.warning("could not store preview %s", key, exc_info=True)
    return data


def delete_thumbs(asset) -> None:
    for w in WIDTHS:
        try:
            default_storage.delete(thumb_key(asset, w))
        except Exception:  # noqa: BLE001
            pass


def thumb_response(request, asset, width: int):
    if not asset.is_visible_to(request.user):
        raise PermissionDenied("Not your asset.")
    if not can_thumb(asset):
        raise Http404("no preview for this kind of file")
    try:
        data = get_thumb(asset, width)
    except Exception:  # noqa: BLE001 — a broken original has no preview
        logger.info("no preview for asset %s", asset.pk, exc_info=True)
        raise Http404("preview unavailable")
    resp = HttpResponse(data, content_type="image/webp")
    # Kept by the viewer's own browser even for private media: the bytes behind
    # an asset id never change, and only that browser may reuse them.
    resp["Cache-Control"] = (
        "public, max-age=31536000, immutable" if asset.is_world_public
        else "private, max-age=604800"
    )
    resp["Vary"] = "Cookie, Authorization"
    return resp
