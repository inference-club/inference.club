"""``/v1/audio/effects`` — pedalboard effects over any audio.

``GET`` returns the effect catalog (every effect type with its knobs, and the
preset library). ``POST`` runs a chain over a source and either streams the
result back without storing anything (``preview: true``, what the knobs on
the Audio Effects page call on every change) or saves an ``EFFECT`` request
holding the original (``INPUT_AUDIO``) and the result (``OUTPUT_AUDIO``) side
by side, so the request page, cards and collections can A/B them.

The source is one of: ``source`` (a request's public id: its output audio),
``source_asset`` (a media asset's public id) or ``file`` (an upload). The chain
is ``preset`` (a slug), ``chain`` (a list of stages), or both, where ``chain``
is the preset after the user turned its knobs.
"""
from __future__ import annotations

import json
import logging

from django.conf import settings
from django.core.files.base import ContentFile
from django.http import HttpResponse
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import audio_effects as fx
from .models import InferenceRequest, MediaAsset
from .sharing import file_into_collection, pop_sharing_params
from .throttling import AccountTypeScopedRateThrottle

logger = logging.getLogger(__name__)

ENGINE_NAME = "pedalboard"


def _err(message, code, http=status.HTTP_400_BAD_REQUEST):
    return Response({"error": {"message": message, "type": code}}, status=http)


def _truthy(v) -> bool:
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _by_ref(qs, ref):
    ref = str(ref).strip()
    if ref.isdigit():
        return qs.filter(pk=int(ref)).first()
    return qs.filter(public_id=ref).first()


def _read(asset) -> bytes:
    f = asset.file
    f.open("rb")
    try:
        return f.read()
    finally:
        try:
            f.close()
        except Exception:
            pass


class _Source:
    def __init__(self, data: bytes, name: str, content_type: str, request=None, asset=None):
        self.data, self.name, self.content_type = data, name, content_type
        self.request, self.asset = request, asset


def resolve_source(request):
    """The audio to process, or a ``Response`` explaining why there is none."""
    user = request.user
    data = request.data
    upload = request.FILES.get("file")
    if upload is not None:
        if upload.size and upload.size > settings.STT_MAX_UPLOAD_BYTES:
            return _err(f"Audio file too large (max {settings.STT_MAX_UPLOAD_BYTES} bytes).",
                        "file_too_large", status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
        return _Source(upload.read(), getattr(upload, "name", "") or "audio",
                       (upload.content_type or "").split(";")[0])

    ref = data.get("source")
    if ref:
        ir = _by_ref(InferenceRequest.objects.all(), ref)
        if ir is None or not ir.is_visible_to(user):
            return _err("Source request not found.", "not_found", status.HTTP_404_NOT_FOUND)
        assets = list(ir.assets.filter(kind=MediaAsset.OUTPUT_AUDIO).order_by("id")) or list(
            ir.assets.filter(kind=MediaAsset.INPUT_AUDIO).order_by("id"))
        if not assets:
            return _err("That request has no audio.", "no_audio")
        a = assets[0]
        return _Source(_read(a), a.file.name.rsplit("/", 1)[-1], a.content_type or "", request=ir, asset=a)

    ref = data.get("source_asset")
    if ref:
        a = _by_ref(MediaAsset.objects.select_related("inference_request"), ref)
        if a is None or not a.is_visible_to(user):
            return _err("Source asset not found.", "not_found", status.HTTP_404_NOT_FOUND)
        if not (a.content_type or "").startswith(("audio/", "video/")) and a.kind not in (
                MediaAsset.INPUT_AUDIO, MediaAsset.OUTPUT_AUDIO):
            return _err("That asset is not audio.", "no_audio")
        return _Source(_read(a), a.file.name.rsplit("/", 1)[-1], a.content_type or "",
                       request=a.inference_request, asset=a)

    return _err("Give a `file`, a `source` request id or a `source_asset` id.", "missing_source")


def _source_text(ir) -> str:
    if ir is None or not isinstance(ir.payload, dict):
        return ""
    for key in ("input", "prompt", "text"):
        v = ir.payload.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()[:2000]
    return ""


SAMPLE_COLLECTION_SLUG = "audio-effect-samples"


def sample_clips(request) -> list[dict]:
    """Ready-made source clips for the effects page: the items of a public
    ``audio-effect-samples`` collection kept by a staff account. Each
    deployment seeds its own (scripts/audio-effects/showcase.py)."""
    from .models import Collection
    from .serializers import asset_url

    col = (Collection.objects.filter(slug=SAMPLE_COLLECTION_SLUG, user__is_staff=True,
                                     visibility__in=("PUBLIC", "UNLISTED"))
           .order_by("created_on").first())
    if col is None:
        return []
    out = []
    items = (col.items.select_related("request").prefetch_related("request__assets")
             .order_by("position", "id"))
    for item in items:
        ir = item.request
        if ir.visibility not in ("PUBLIC", "UNLISTED"):
            continue
        a = next((x for x in ir.assets.all() if x.kind == MediaAsset.OUTPUT_AUDIO), None)
        if a is None:
            continue
        out.append({
            "public_id": ir.public_id, "title": ir.title or _source_text(ir)[:60],
            "text": _source_text(ir), "model": ir.model_name, "type": ir.inference_type,
            "seconds": a.duration_seconds or ir.audio_seconds,
            "voice": (ir.payload or {}).get("voice") or "",
            "language": (ir.payload or {}).get("language") or "",
            "audio_url": asset_url(a, request),
        })
    return out


def _chain_from(data):
    raw = data.get("chain")
    if isinstance(raw, str) and raw.strip():
        try:
            raw = json.loads(raw)
        except ValueError:
            raise fx.EffectError("`chain` is not valid JSON.")
    preset = (data.get("preset") or "").strip() or None
    chain = fx.resolve_chain(preset, raw or None)
    if preset and preset not in fx.PRESETS_BY_SLUG:
        raise fx.EffectError(f"Unknown preset {preset!r}.")
    return preset, chain


class AudioEffectsView(APIView):
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "effects"

    def get_permissions(self):
        if self.request.method == "GET":
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_throttles(self):
        return [] if self.request.method == "GET" else super().get_throttles()

    def get(self, request):
        return Response({**fx.catalog(), "samples": sample_clips(request)})

    def post(self, request):
        data = request.data
        try:
            preset, chain = _chain_from(data)
        except fx.EffectError as e:
            return _err(str(e), "invalid_chain")
        fmt = (data.get("response_format") or "mp3").lower()
        if fmt not in ("mp3", "wav", "flac"):
            return _err("`response_format` must be mp3, wav or flac.", "invalid_format")
        preview = _truthy(data.get("preview", False))
        default_match = fx.PRESETS_BY_SLUG[preset]["match_loudness"] if preset else True
        match = _truthy(data.get("match_loudness", default_match))

        src = resolve_source(request)
        if isinstance(src, Response):
            return src
        try:
            out, ct, r, src_audio = fx.render(src.data, chain, fmt=fmt, match_loudness=match)
        except fx.EffectError as e:
            return _err(str(e), "invalid_audio")
        except Exception as e:  # a plugin blowing up on odd input
            logger.exception("audio effect render failed")
            return _err(f"Render failed: {e}", "render_failed", status.HTTP_500_INTERNAL_SERVER_ERROR)

        if preview:
            resp = HttpResponse(out, content_type=ct)
            resp["Content-Disposition"] = f'inline; filename="preview.{fmt}"'
            resp["X-Render-Ms"] = str(r.render_ms)
            resp["X-Gain-Match-Db"] = str(r.gain_match_db)
            resp["X-Duration-Seconds"] = f"{r.seconds:.3f}"
            return resp
        return self._save(request, src, preset, chain, match, out, ct, fmt, r, src_audio)

    def _save(self, request, src, preset, chain, match, out, ct, fmt, r, src_audio):
        from .openai_views import media_response

        visibility, collection_name = pop_sharing_params(request)
        title = (request.data.get("title") or "").strip()[:160]
        if not title and preset:
            title = fx.PRESETS_BY_SLUG[preset]["name"]
            if src.request is not None and src.request.title:
                title = f"{title} · {src.request.title}"[:160]
        ir = InferenceRequest.objects.create(
            user=request.user, inference_type="EFFECT", status="PROCESSING",
            model_name=ENGINE_NAME, visibility=visibility or "", title=title,
            payload={
                "preset": preset, "chain": chain, "match_loudness": match,
                "source_request": str(src.request.public_id) if src.request is not None else None,
                "source_asset": str(src.asset.public_id) if src.asset is not None else None,
                "filename": src.name, "response_format": fmt,
                # What the source said, so cards and pickers have a line to show.
                "input": _source_text(src.request),
            },
        )
        file_into_collection(request.user, ir, collection_name)
        in_asset = out_asset = None
        try:
            in_asset = MediaAsset(user=request.user, inference_request=ir, kind=MediaAsset.INPUT_AUDIO,
                                  content_type=src.content_type or "audio/wav", size_bytes=len(src.data),
                                  duration_seconds=r.source_seconds)
            in_asset.file.save(src.name or "original", ContentFile(src.data), save=False)
            in_asset.save()
            out_asset = MediaAsset(user=request.user, inference_request=ir, kind=MediaAsset.OUTPUT_AUDIO,
                                   content_type=ct, size_bytes=len(out), duration_seconds=r.seconds)
            out_asset.file.save(f"{preset or 'effect'}.{fmt}", ContentFile(out), save=False)
            out_asset.save()
        except Exception as e:
            logger.warning("audio-effect store failed: %s", e)
            ir.status = "FAILED"
            ir.error = {"message": "Could not store the audio.", "type": "storage"}
            ir.save(update_fields=["status", "error", "modified_on"])
            return _err("Could not store the audio.", "storage", status.HTTP_500_INTERNAL_SERVER_ERROR)

        # Lets "open in the effects board" reload exactly this original later.
        ir.payload["original_asset"] = in_asset.public_id
        ir.status = "PROCESSED"
        ir.audio_seconds = r.seconds
        ir.latency_ms = r.render_ms
        ir.results = {
            "audio_asset_id": out_asset.id, "input_asset_id": in_asset.id, "content_type": ct,
            "effect": {
                "preset": preset, "stages": len([s for s in chain if not s["bypass"]]),
                "render_ms": r.render_ms, "gain_match_db": r.gain_match_db,
                "source_seconds": round(r.source_seconds, 3), "seconds": round(r.seconds, 3),
                "peaks_in": fx.peaks(src_audio), "peaks_out": fx.peaks(r.audio),
            },
        }
        ir.save(update_fields=["status", "audio_seconds", "latency_ms", "results", "payload", "modified_on"])
        return media_response(request, ir, out_asset, out, ct, f"{preset or 'effect'}.{fmt}")
