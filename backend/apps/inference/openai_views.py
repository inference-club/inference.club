"""OpenAI-compatible endpoints under /v1/.

These views authenticate the user by Bearer API key, find a matching online
provider, and proxy the request to that provider's agent. Streaming responses
are passed through unchanged so OpenAI SDK clients can stream as usual.
"""
import json
import logging
import re
import time

import requests
from django.conf import settings
from django.db.models import Q
from django.http import StreamingHttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import BaseRenderer, JSONRenderer
from rest_framework.response import Response
from .throttling import AccountTypeScopedRateThrottle, anon_scope_rate, is_anon_account
from rest_framework.views import APIView

from apps.accounts.models import CustomUser

from .models import (
    PROVIDER_LAST_SEEN_WINDOW,
    InferenceRequest,
    Provider,
    ProviderModel,
    slugify_model_id,
)
from .serializers import _user_real_github_login
from .sharing import SHARING_KEYS, file_into_collection, pop_sharing_params
from .views import _tailnet_proxies, refresh_provider_models, scope_usage

logger = logging.getLogger("django")

# Per-request budget for the upstream call. LLM responses can be slow; this is
# generous but bounded so a hung agent doesn't pin a worker forever.
UPSTREAM_TIMEOUT_SECONDS = 300


def _pop_async(request) -> bool:
    """Detect the inference.club ``async`` extension and strip it from the body
    so it never reaches the upstream server. Returns whether the caller wants
    the queued path. Only meaningful for JSON bodies (the async-submittable
    modalities are all JSON); multipart uploads stay synchronous."""
    from .capacity import MODE_ASYNC, parse_mode

    body = request.data
    if not isinstance(body, dict):
        return False
    mode = parse_mode(body.pop("async", None))
    # ``"auto"`` (run now if a GPU slot is free, else queue) is resolved later by
    # capacity.admit / capacity.offline_placeholder, which read the mode here.
    request._ic_async_mode = mode
    # ``delivery`` ("bytes" | "url") is an inference.club extension too — never
    # forwarded upstream.
    request._ic_delivery = str(body.pop("delivery", "") or "").strip().lower()
    return mode == MODE_ASYNC


def _delivery(request) -> str:
    """``bytes`` (default: raw media body) or ``url`` (JSON with asset URLs)."""
    d = getattr(request, "_ic_delivery", None)
    if d is None:
        try:
            d = str(request.data.get("delivery") or "").strip().lower()
        except Exception:
            d = ""
    return "url" if d == "url" else "bytes"


_ASSET_KIND = {
    "OUTPUT_IMAGE": "image", "OUTPUT_AUDIO": "audio", "OUTPUT_VIDEO": "video",
    "OUTPUT_MODEL": "model", "OUTPUT_DOC": "document",
}


def media_items(ir, request) -> list:
    """The request's output assets as agent-friendly ``MediaItem`` dicts."""
    from .serializers import asset_url

    out = []
    for a in ir.assets.all().order_by("id"):
        kind = _ASSET_KIND.get(a.kind)
        if not kind:
            continue
        out.append({
            "id": a.id,
            "kind": kind,
            "url": asset_url(a, request),
            "content_type": a.content_type or None,
            "duration_seconds": a.duration_seconds,
        })
    return out


def media_response(request, ir, asset, payload_bytes, content_type, filename):
    """Finish a binary-output endpoint. ``delivery: "url"`` → JSON
    ``inference.result`` with asset URLs (what agents want: no bytes to pipe
    anywhere); default → the raw bytes, plus headers naming the stored asset
    and request so byte-mode callers can link to it too."""
    from django.http import HttpResponse

    if _delivery(request) == "url":
        return Response({
            "object": "inference.result",
            "id": str(ir.id),
            "public_id": str(getattr(ir, "public_id", "") or "") or None,
            "inference_type": ir.inference_type,
            "model": ir.model_name,
            "status": ir.status,
            "created": int(ir.created_on.timestamp()),
            "data": media_items(ir, request),
        }, status=status.HTTP_200_OK)
    resp = HttpResponse(payload_bytes, content_type=content_type)
    resp["Content-Disposition"] = f'inline; filename="{filename}"'
    resp["X-Inference-Request-Id"] = str(ir.id)
    if asset is not None:
        resp["X-Asset-Id"] = str(asset.id)
        resp["X-Asset-Url"] = _asset_url(request, asset)
    return resp


def _admit_sync(request, provider_model, stored_payload=None, collection_name=None,
                on_queued=None, **create):
    """Create a synchronous request's InferenceRequest *through the capacity
    gate* (see capacity.admit): returns ``(ir, None)`` or ``(None, response)``
    when the device is full (429 at_capacity, or a 202 job for async:"auto")."""
    from .capacity import admit

    return admit(request, provider_model, create=create, stored_payload=stored_payload,
                 collection_name=collection_name, on_queued=on_queued)


def _enqueue_async(request, inference_type, payload, visibility, collection_name, model_name=""):
    """Create a queued job from a validated payload and return the 202 (or a
    503 if async is disabled). Imported lazily to avoid an import cycle."""
    from .job_views import submit_async

    return submit_async(
        request, inference_type, payload,
        visibility=visibility, collection_name=collection_name, model_name=model_name,
    )


def _assemble_streamed_results(chunks, fallback_model):
    """Reconstruct an OpenAI-style result object from raw SSE stream bytes.

    A streamed response only passes through as opaque bytes, so to display it
    later we parse the ``data:`` SSE lines here: concatenate the per-token
    deltas into the full message and capture usage / model / finish_reason
    when present. The shape deliberately mirrors a buffered (non-streamed)
    response — ``choices[0].message.content`` (+ ``usage``) — so the dashboard
    renders both identically. ``usage`` is only available when the client
    requested ``stream_options.include_usage``.
    """
    text_parts = []
    reasoning_parts = []
    usage = None
    model = fallback_model or ""
    finish_reason = None
    role = "assistant"
    is_completions = False

    raw = b"".join(chunks).decode("utf-8", errors="replace")
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[len("data:"):].strip()
        if not data or data == "[DONE]":
            continue
        try:
            obj = json.loads(data)
        except ValueError:
            continue
        if isinstance(obj.get("model"), str):
            model = obj["model"]
        if isinstance(obj.get("usage"), dict):
            usage = obj["usage"]
        for ch in obj.get("choices") or []:
            if not isinstance(ch, dict):
                continue
            delta = ch.get("delta")
            if isinstance(delta, dict):
                if isinstance(delta.get("content"), str):
                    text_parts.append(delta["content"])
                # Reasoning models stream their thinking trace in a separate
                # field (vLLM/SGLang: reasoning_content; OpenRouter/Nemotron:
                # reasoning) alongside the answer in content.
                for rk in ("reasoning", "reasoning_content"):
                    if isinstance(delta.get(rk), str):
                        reasoning_parts.append(delta[rk])
                if isinstance(delta.get("role"), str):
                    role = delta["role"]
            elif isinstance(ch.get("text"), str):  # legacy completions stream
                is_completions = True
                text_parts.append(ch["text"])
            if ch.get("finish_reason"):
                finish_reason = ch["finish_reason"]

    content = "".join(text_parts)
    reasoning = "".join(reasoning_parts)
    if is_completions:
        choice = {"index": 0, "text": content, "finish_reason": finish_reason}
        obj_type = "text_completion"
    else:
        message = {"role": role, "content": content}
        if reasoning:
            message["reasoning"] = reasoning
        choice = {
            "index": 0,
            "message": message,
            "finish_reason": finish_reason,
        }
        obj_type = "chat.completion"

    results = {
        "streamed": True,
        "object": obj_type,
        "model": model,
        "choices": [choice],
        "_bytes": sum(len(c) for c in chunks),
    }
    if usage:
        results["usage"] = usage
    return results


def _usage_tokens(results):
    """(prompt, completion, total) token counts from a result's ``usage``,
    or (None, None, None) when the provider didn't report them."""
    usage = results.get("usage") if isinstance(results, dict) else None
    if not isinstance(usage, dict):
        return None, None, None

    def _i(v):
        return v if isinstance(v, int) and v >= 0 else None

    prompt, completion, total = (
        _i(usage.get("prompt_tokens")),
        _i(usage.get("completion_tokens")),
        _i(usage.get("total_tokens")),
    )
    if total is None and (prompt is not None or completion is not None):
        total = (prompt or 0) + (completion or 0)
    return prompt, completion, total


def _content_len(content) -> int:
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(
            len(p["text"])
            for p in content
            if isinstance(p, dict) and isinstance(p.get("text"), str)
        )
    return 0


def _request_too_large(body) -> str | None:
    """Guardrail against oversized jobs that could pin or OOM a provider's
    hardware. Returns an error message, or None if the request is within
    bounds."""
    msgs = body.get("messages")
    total_chars = 0
    if isinstance(msgs, list):
        if len(msgs) > settings.INFERENCE_MAX_MESSAGES:
            return (
                f"Too many messages: {len(msgs)} (max "
                f"{settings.INFERENCE_MAX_MESSAGES})."
            )
        for m in msgs:
            if isinstance(m, dict):
                total_chars += _content_len(m.get("content"))
    prompt = body.get("prompt")
    if isinstance(prompt, str):
        total_chars += len(prompt)
    elif isinstance(prompt, list):
        total_chars += sum(len(p) for p in prompt if isinstance(p, str))
    if total_chars > settings.INFERENCE_MAX_INPUT_CHARS:
        return (
            f"Input too large: {total_chars} characters (max "
            f"{settings.INFERENCE_MAX_INPUT_CHARS})."
        )
    return None


def _clamp_max_tokens(body) -> None:
    """Clamp an explicit, excessive max_tokens down to the configured ceiling.
    Absent max_tokens is left alone (the upstream timeout bounds runaway)."""
    cap = settings.INFERENCE_MAX_OUTPUT_TOKENS
    mt = body.get("max_tokens")
    if isinstance(mt, int) and mt > cap:
        body["max_tokens"] = cap


def _ensure_stream_usage(body) -> None:
    """Make the upstream emit token usage on a streamed response.

    Per the OpenAI streaming spec, servers only include a final `usage` chunk
    when the client sets `stream_options.include_usage`. Most clients (Open
    WebUI, the default SDK stream) don't, so streamed requests would otherwise
    report no tokens. We set it for the upstream call (without overriding an
    explicit client choice) so token accounting works for streams too. The
    extra usage chunk is standard OpenAI behavior and is passed through to the
    client unchanged."""
    so = body.get("stream_options")
    if not isinstance(so, dict):
        body["stream_options"] = {"include_usage": True}
    elif "include_usage" not in so:
        so["include_usage"] = True


class BinaryPassthroughRenderer(BaseRenderer):
    """Permissive renderer so the OpenAI-compatible binary endpoints (TTS audio,
    voice cloning, image/video/glb bytes) don't return ``406 Not Acceptable``
    when a client sends a concrete ``Accept`` header. The official OpenAI SDK,
    for example, sends ``Accept: application/octet-stream`` on
    ``audio.speech.create``; DRF's default JSON-only content negotiation
    rejected it even though the view returns valid audio.

    Successful binary responses are plain Django ``HttpResponse`` objects and
    bypass DRF rendering entirely, so this renderer only needs to (a) let
    content negotiation succeed for any ``Accept`` and (b) still emit a sane
    body if a JSON error ``Response`` happens to be negotiated under a binary
    ``Accept`` header.
    """

    media_type = "*/*"
    format = "bin"
    charset = None

    def render(self, data, accepted_media_type=None, renderer_context=None):
        if isinstance(data, (bytes, bytearray)):
            return bytes(data)
        if data is None:
            return b""
        if isinstance(data, str):
            return data.encode("utf-8")
        # DRF error Response (a dict) negotiated under a binary Accept header:
        # emit valid JSON so OpenAI-style clients can still parse the error.
        return json.dumps(data).encode("utf-8")


class _RateLimitHeadersMixin:
    """Adds ``X-RateLimit-{Limit,Remaining,Reset}`` headers to responses, so
    OpenAI-style clients and scripts can see their headroom on every call.
    Reflects state *after* this request was counted."""

    # JSONRenderer stays first so normal ``application/json`` / ``*/*`` requests
    # keep rendering JSON exactly as before; the passthrough only kicks in for
    # concrete binary ``Accept`` headers that would otherwise 406.
    renderer_classes = [JSONRenderer, BinaryPassthroughRenderer]

    def dispatch(self, request, *args, **kwargs):
        try:
            return super().dispatch(request, *args, **kwargs)
        finally:
            # A capacity slot taken by capacity.admit must never outlive the
            # view — even if it raised (DRF re-raises before finalize_response).
            drf_req = getattr(self, "request", None)
            claimed = getattr(drf_req, "_ic_capacity_ir_id", None)
            if claimed:
                try:
                    from .capacity import end_lease, release_if_abandoned

                    end_lease(drf_req)
                    release_if_abandoned(claimed)
                except Exception:
                    logger.warning("capacity: release check failed", exc_info=True)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        scope = getattr(self, "throttle_scope", None)
        user = getattr(request, "user", None)
        if scope and user is not None and user.is_authenticated:
            try:
                if is_anon_account(user):
                    u = scope_usage(
                        f"{scope}_anon", user.pk, rate=anon_scope_rate(scope)
                    )
                else:
                    u = scope_usage(scope, user.pk)
                if u:
                    response["X-RateLimit-Limit"] = str(u["limit"])
                    response["X-RateLimit-Remaining"] = str(u["remaining"])
                    response["X-RateLimit-Reset"] = str(u["reset_in_seconds"])
            except Exception:  # headers are best-effort; never break the response
                pass
        return response


def _online_providers(user):
    return [
        p
        for p in user.providers.filter(
            is_active=True, accepting_requests=True
        ).exclude(tailnet_hostname="")
        if p.is_online
    ]


def _model_slug(pm) -> str:
    """The public, poolable id for a deployment: its CatalogModel slug, or a
    slug derived from the served name for rows not yet linked."""
    if pm.catalog_model_id is not None:
        return pm.catalog_model.slug
    return slugify_model_id(pm.name)


def _dispatch_meta(pm) -> dict:
    """What served a synchronous request, recorded on the request so the host /
    GPU it ran on can be shown later. Mirrors the async path
    (``jobs.py`` sets ``provider_model_id``) but ALSO snapshots the resolved
    ``host_id`` so the GPU lookup stays correct even after the deployment or
    its manifest is gone. Without this, the serializer can't tell which host a
    request used and falls back to listing every GPU on the provider."""
    host_id = ""
    if getattr(pm, "service_id", None):
        host_id = pm.service.manifest_host_id or ""
    return {"provider_model_id": pm.id, "host_id": host_id}


def _model_caps(pm) -> dict:
    """Capability fields for a deployment's catalog model, surfaced on
    /v1/models so clients (the playground) can adapt the UI. Extra fields are
    ignored by standard OpenAI clients."""
    cat = pm.catalog_model if pm.catalog_model_id else None
    # Prefer the live-probed served window over the catalog's declared ceiling.
    context = pm.served_context_len or (cat.native_context_length if cat else None)
    # The modality/endpoint kind ("llm" | "stt" | "tts") lets the playground
    # route a model to the right surface (chat vs. transcription). Unlinked
    # (live-discovered) models default to "llm".
    service_type = pm.service.service_type if pm.service_id else "llm"
    # Capabilities are the catalog's (model-identity) features UNION the
    # operator's per-deployment declarations (e.g. an STT service launched with
    # a ForcedAligner declares "timestamps"). Per-deployment because the same
    # model id may or may not expose a feature depending on how it was served.
    features = list((cat.supported_features or []) if cat else [])
    if pm.service_id:
        for f in pm.service.declared_features or []:
            if f not in features:
                features.append(f)
    return {
        "input_modalities": (cat.input_modalities or ["text"]) if cat else ["text"],
        "output_modalities": (cat.output_modalities or ["text"]) if cat else ["text"],
        "supported_features": features,
        "context_length": context,
        "service_type": service_type,
    }


def _model_accessible(pm, user, github_login) -> bool:
    """Whether the requesting user may route to this ProviderModel.

    Own models are always usable. Otherwise the model must be mapped to a
    service whose access policy grants this user. Models with no service (e.g.
    discovered only via live /v1/models) stay owner-only.
    """
    if pm.provider.user_id == user.id:
        return True
    if pm.service_id is None:
        return False
    return pm.service.grants_access_to(user, github_login)


def _model_match_q(model_name):
    """A deployment matches the requested model id if it's pooled under the
    same catalog slug (the public, lowercased id) or its raw served name
    matches (exact, or case-insensitively for not-yet-linked rows)."""
    return (
        Q(catalog_model__slug=slugify_model_id(model_name))
        | Q(name=model_name)
        | Q(name__iexact=model_name)
    )


def _service_type_q(service_type):
    """Restrict a ProviderModel query to a service type (e.g. only STT
    services for a transcription request). ``None`` means no restriction — the
    LLM path stays unchanged, including live-discovered models with no linked
    service."""
    if not service_type:
        return Q()
    return Q(service__service_type=service_type)


def _own_provider_match(user, model_name, service_type=None):
    """An online deployment of ``model_name`` on one of ``user``'s OWN nodes,
    with self-healing: if a node just registered and hasn't reported models
    yet, discover them now. Returns a ProviderModel or None."""
    for provider in _online_providers(user):
        if not provider.models.filter(is_active=True).exists():
            try:
                refresh_provider_models(provider)
            except Exception:
                continue
        pm = (
            provider.models.filter(is_active=True)
            .filter(_model_match_q(model_name))
            .filter(_service_type_q(service_type))
            .select_related("provider", "service", "catalog_model")
            .first()
        )
        if pm is not None:
            return pm
    return None


def _any_provider_match(user, model_name, github_login, service_type=None):
    """The first online deployment of ``model_name`` the user may route to —
    own node or someone else's shared service. Returns a ProviderModel or
    None."""
    candidates = (
        ProviderModel.objects.filter(
            is_active=True,
            provider__is_active=True,
            provider__accepting_requests=True,
        )
        .exclude(provider__tailnet_hostname="")
        .filter(_model_match_q(model_name))
        .filter(_service_type_q(service_type))
        .select_related("provider", "service", "catalog_model")
    )
    for pm in candidates:
        if _model_accessible(pm, user, github_login) and pm.provider.is_online:
            return pm
    return None


def _find_provider_for_model(user, model_name, service_type=None):
    """Pick an online deployment of ``model_name`` that ``user`` is allowed to
    use, honoring their global routing preference:

    - ``ONLY_OWN``   — only the user's own nodes; no fallback to the network.
    - ``PREFER_OWN`` — the user's own nodes first, else any accessible node.
    - ``ANY`` (default) — any accessible node; own nodes get a self-healing
      discovery pass as a fallback.

    ``service_type`` (e.g. ``"stt"``) restricts routing to services of that
    kind, so a transcription request can only land on an STT service. ``None``
    (the LLM default) imposes no restriction and preserves prior behavior.

    Returns the matching ``ProviderModel`` (so the caller knows the real
    *served* name to forward upstream), or None. MVP routing: no load
    balancing within a tier.
    """
    if not model_name:
        return None

    pref = getattr(user, "routing_preference", None) or CustomUser.ROUTING_ANY
    github_login = _user_real_github_login(user)

    if pref == CustomUser.ROUTING_ONLY_OWN:
        return _own_provider_match(user, model_name, service_type)

    if pref == CustomUser.ROUTING_PREFER_OWN:
        return _own_provider_match(user, model_name, service_type) or _any_provider_match(
            user, model_name, github_login, service_type
        )

    # ANY (default): any accessible node, with own-node self-healing fallback.
    return _any_provider_match(
        user, model_name, github_login, service_type
    ) or _own_provider_match(user, model_name, service_type)


class ModelsView(_RateLimitHeadersMixin, APIView):
    """``GET /v1/models`` — OpenAI-format list of every model the requesting
    user may use: their own providers' models, plus shared services elsewhere
    on the network they have access to.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "models"

    def get(self, request):
        seen = {}

        # 1) The user's own providers (with self-healing model discovery so a
        # freshly-registered or idle node still populates the dropdown).
        own = list(
            request.user.providers.filter(
                is_active=True, accepting_requests=True
            ).exclude(tailnet_hostname="")
        )
        for provider in own:
            if not provider.is_online or not provider.models.filter(is_active=True).exists():
                try:
                    refresh_provider_models(provider)
                    provider.refresh_from_db(fields=["last_seen_at"])
                except Exception:
                    continue
            if not provider.is_online:
                continue
            created = int(provider.created_on.timestamp())
            for m in provider.models.filter(is_active=True).select_related("catalog_model", "service"):
                slug = _model_slug(m)
                seen.setdefault(
                    slug,
                    {
                        "id": slug,
                        "object": "model",
                        "created": created,
                        "owned_by": provider.name,
                        **_model_caps(m),
                    },
                )

        # 2) Shared models from other members' services the user can access.
        # Bound to recently-seen providers so we don't probe; access is checked
        # per service in Python.
        github_login = _user_real_github_login(request.user)
        cutoff = timezone.now() - PROVIDER_LAST_SEEN_WINDOW
        shared = (
            ProviderModel.objects.filter(
                is_active=True,
                provider__is_active=True,
                provider__accepting_requests=True,
                provider__last_seen_at__gte=cutoff,
                service__isnull=False,
            )
            .exclude(provider__tailnet_hostname="")
            .exclude(provider__user=request.user)
            .select_related("provider", "service", "catalog_model")
        )
        for pm in shared:
            slug = _model_slug(pm)
            if slug in seen:
                continue
            if pm.service.grants_access_to(request.user, github_login):
                seen[slug] = {
                    "id": slug,
                    "object": "model",
                    "created": int(pm.provider.created_on.timestamp()),
                    "owned_by": pm.provider.name,
                    **_model_caps(pm),
                }

        # 3) The user's pinned external-provider models (PRD 19) — routed over
        # HTTPS with the user's own key. Only models they've pinned appear, and
        # only for providers whose key is set (else the model couldn't run).
        from .external_keys import get_service, get_user_api_key

        keyed = {}
        for pin in request.user.pinned_models.all():
            if pin.provider not in keyed:
                keyed[pin.provider] = bool(get_user_api_key(request.user, pin.provider))
            if not keyed[pin.provider]:
                continue
            svc = get_service(pin.provider)
            label = svc.name if svc else pin.provider
            seen[pin.public_id] = {
                "id": pin.public_id,
                "object": "model",
                "created": int(pin.created_on.timestamp()),
                "owned_by": label,
                "service_type": "llm",
                "input_modalities": pin.input_modalities or ["text"],
                "output_modalities": ["text"],
                "supported_features": pin.supported_features or [],
                "context_length": pin.context_length,
                "external": True,
                "provider": pin.provider,
                "provider_label": label,
                "display_name": pin.display_name or pin.model_id,
            }
        return Response({"object": "list", "data": list(seen.values())})


# --- inline-media slimming for the stored payload (PRD 17 §6) ----------------
# A chat turn with an attached image arrives with the bytes inlined as a base64
# ``data:`` URL. We must still forward those bytes to the model, but storing
# them in InferenceRequest.payload is what made old requests render the literal
# "[image_url]" placeholder (and bloated the row). So: forward the base64 to the
# provider unchanged, but store a slimmed copy that references the uploaded
# MediaAsset (by the client-supplied ``asset_id``) instead — small + renderable.

_STRIPPED_MEDIA = "[stored as asset]"


def _slim_media_part(part):
    """Return ``(slim_part, asset_id)`` for one content part. If the part has
    inline base64, the copy points at the asset's gated URL (when an asset_id
    was supplied) and drops the bytes. Non-media / already-slim parts pass
    through unchanged (``slim_part is part``)."""
    if not isinstance(part, dict):
        return part, None
    aid = part.get("asset_id")
    ptype = part.get("type")
    if ptype in ("image_url", "video_url"):
        holder = part.get(ptype)
        url = holder.get("url") if isinstance(holder, dict) else None
        if isinstance(url, str) and url.startswith("data:"):
            ref = f"/api/inference/assets/{aid}/" if aid else _STRIPPED_MEDIA
            slim = {"type": ptype, ptype: {"url": ref}}
            if aid:
                slim["asset_id"] = aid
            return slim, aid
    elif ptype == "input_audio":
        holder = part.get("input_audio")
        if isinstance(holder, dict) and isinstance(holder.get("data"), str) and holder["data"]:
            slim = {"type": "input_audio", "input_audio": {"format": holder.get("format", "")}}
            if aid:
                slim["asset_id"] = aid
            return slim, aid
    return part, aid


def _slim_payload_for_storage(body):
    """A storage copy of a chat body with inline base64 media replaced by asset
    refs; the forwarded ``body`` is left untouched. Returns
    ``(payload, asset_ids)``. A no-op (returns ``body`` itself) for text-only
    requests, so the common path costs nothing."""
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
        return body, []
    asset_ids = []
    new_msgs = []
    any_change = False
    for m in body["messages"]:
        content = m.get("content") if isinstance(m, dict) else None
        if not isinstance(content, list):
            new_msgs.append(m)
            continue
        slim_parts = []
        msg_changed = False
        for p in content:
            slim, aid = _slim_media_part(p)
            if aid:
                asset_ids.append(aid)
            if slim is not p:
                msg_changed = True
            slim_parts.append(slim)
        if msg_changed:
            nm = dict(m)
            nm["content"] = slim_parts
            new_msgs.append(nm)
            any_change = True
        else:
            new_msgs.append(m)
    if not any_change and not asset_ids:
        return body, []
    slim_body = dict(body)
    slim_body["messages"] = new_msgs
    return slim_body, asset_ids


def _strip_asset_ids(body):
    """Remove the inference.club ``asset_id`` sibling from every content part in
    place, so the upstream model server never sees a key outside the OpenAI
    content schema (vLLM rejects unknown keys). Called on the forwarded body."""
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
        return
    for m in body["messages"]:
        content = m.get("content") if isinstance(m, dict) else None
        if isinstance(content, list):
            for p in content:
                if isinstance(p, dict):
                    p.pop("asset_id", None)


def _bind_assets_to_request(user, ir, asset_ids):
    """Bind the referenced uploads to this request so their audience follows it
    (and they carry provenance). First use wins — an asset stays homed to the
    request it first appeared in. Best-effort; never breaks the inference."""
    ids = [a for a in dict.fromkeys(asset_ids) if a]
    if not ids:
        return
    try:
        from .models import MediaAsset

        MediaAsset.objects.filter(
            public_id__in=ids, user=user, inference_request__isnull=True
        ).update(inference_request=ir)
    except Exception as e:  # storage/db hiccup must not fail the request
        logger.warning("asset bind failed: %s", e)


class _ChatOrCompletionsProxy(_RateLimitHeadersMixin, APIView):
    """Shared proxy logic for /v1/chat/completions and /v1/completions."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "inference"
    upstream_path = ""  # set by subclass
    inference_type = ""  # set by subclass

    def post(self, request):
        """Run the request once; if it failed because no node serves the model or
        the call errored/timed out, retry once on the user's fallback model
        (PRD 19 §7). Provider 4xx (bad request, rate limit, no credits) pass
        through unchanged — we only rescue 'no node' / transport failures, so a
        flaky-but-billed call never silently double-bills."""
        body = request.data
        model_name = body.get("model") if isinstance(body, dict) else None
        resp = self._post_once(request)
        fb = (getattr(request.user, "fallback_model", "") or "").strip()
        if (
            fb
            and fb != model_name
            and getattr(resp, "status_code", 200) in (404, 502)
            and isinstance(getattr(resp, "data", None), dict)
            and (resp.data.get("error") or {}).get("type") in ("no_provider", "upstream_error")
        ):
            logger.info("Falling back to '%s' (primary '%s' unavailable)", fb, model_name)
            if isinstance(body, dict):
                body["model"] = fb
            resp = self._post_once(request)
        return resp

    def _post_once(self, request):
        body = request.data
        # Popped here so the verbatim body forward (and stored payload) never
        # includes the inference.club sharing extensions.
        visibility, collection_name = pop_sharing_params(request)
        go_async = _pop_async(request)
        model_name = body.get("model")

        # Guardrails: reject oversized inputs and clamp runaway output budgets
        # before we tie up a provider's GPU.
        too_large = _request_too_large(body) if isinstance(body, dict) else None
        if too_large:
            return Response(
                {"error": {"message": too_large, "type": "request_too_large"}},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
        if isinstance(body, dict):
            _clamp_max_tokens(body)

        # --- external cloud provider (PRD 19): a pinned OpenRouter/NVIDIA/Groq
        # model the user holds a key for, forwarded over real HTTPS with the
        # user's Bearer key (no tailnet, no SOCKS). Runs inline even if async was
        # requested (the async dispatcher is tailnet-only for now). ---
        from .external_keys import get_service
        from .external_providers import (
            external_model_missing_key,
            resolve_external_target,
        )

        ext = resolve_external_target(request.user, model_name)
        if ext is not None:
            if isinstance(body, dict):
                body["model"] = ext.upstream_model  # send the upstream id
            return self._create_and_forward(
                request,
                body=body,
                visibility=visibility,
                collection_name=collection_name,
                endpoint=ext.base_url + self.upstream_path,
                headers=ext.headers,
                verify=True,
                proxies=None,
                provider=None,
                dispatch_meta={
                    "external_provider": ext.slug,
                    "external_label": ext.label,
                    "model": ext.upstream_model,
                },
                canonical_model=ext.public_id,
            )
        if external_model_missing_key(request.user, model_name):
            slug = model_name.split(":", 1)[0]
            svc = get_service(slug)
            return Response(
                {
                    "error": {
                        "message": (
                            f"Add your {svc.name if svc else slug} API key in "
                            "Settings → API keys to use this model."
                        ),
                        "type": "missing_api_key",
                    }
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        provider_model = _find_provider_for_model(request.user, model_name)
        if provider_model is None and go_async is False:
            # async:"auto" + known model whose provider is offline → queue it.
            from .capacity import offline_placeholder

            provider_model = offline_placeholder(request, model_name, None)
            go_async = provider_model is not None
        if provider_model is None:
            message = (
                f"No online provider serving model '{model_name}' for this user."
            )
            if getattr(request.user, "routing_preference", None) == CustomUser.ROUTING_ONLY_OWN:
                message += (
                    " Your routing preference is set to use only your own nodes; "
                    "no online node of yours serves this model."
                )
            return Response(
                {
                    "error": {
                        "message": message,
                        "type": "no_provider",
                    }
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        provider = provider_model.provider
        served_name = provider_model.name
        canonical = _model_slug(provider_model)
        # Async opt-in: queue the request (buffered, late-bound to whatever
        # provider is free at run time) instead of proxying inline. Stored with
        # the canonical model id, not the served name, so the dispatcher can
        # re-route. Done before the served-name rewrite below.
        if go_async:
            job_body = dict(body)
            job_body["model"] = canonical or model_name or ""
            # Async keeps the inline base64 (the dispatcher forwards it later),
            # but the asset_id sibling still must not reach the model server.
            _strip_asset_ids(job_body)
            return _enqueue_async(
                request, self.inference_type, job_body,
                visibility, collection_name, model_name=canonical or model_name or "",
            )
        # The caller addresses the model by its public slug, but the upstream
        # backend (vLLM et al.) matches model ids case-sensitively against the
        # exact served name. Rewrite so pooling many providers under one slug
        # doesn't break the actual forward.
        if isinstance(body, dict) and served_name:
            body["model"] = served_name

        return self._create_and_forward(
            request,
            body=body,
            visibility=visibility,
            collection_name=collection_name,
            endpoint=provider.tailnet_base_url.rstrip("/") + self.upstream_path,
            headers=None,
            # verify=False because tailnet HTTPS uses a Tailscale-issued cert
            # bound to the device's full *.ts.net hostname, and we may proxy by
            # the short MagicDNS name. The wire is encrypted by WireGuard.
            verify=False,
            proxies=_tailnet_proxies(),
            provider=provider,
            dispatch_meta=_dispatch_meta(provider_model),
            # Record the canonical (pooled) id so dashboards/leaderboards
            # aggregate one model across providers, not per served-name variant.
            canonical_model=canonical or model_name or "",
        )

    def _create_and_forward(self, request, *, body, visibility, collection_name,
                            endpoint, headers, verify, proxies, provider,
                            dispatch_meta, canonical_model):
        """Shared forward tail for tailnet and external targets: create the
        InferenceRequest, POST to ``endpoint``, and return the streamed/buffered
        response. Slims inline base64 into asset refs for storage (PRD 17 §6)
        while forwarding the real bytes."""
        stream = bool(body.get("stream")) if isinstance(body, dict) else False
        if stream and isinstance(body, dict):
            # Opt into streamed token usage so streams report tokens too.
            _ensure_stream_usage(body)
        stored_payload, asset_ids = _slim_payload_for_storage(body)
        _strip_asset_ids(body)
        ir = InferenceRequest.objects.create(
            user=request.user,
            provider=provider,
            dispatch_meta=dispatch_meta,
            model_name=canonical_model,
            inference_type=self.inference_type,
            payload=stored_payload,
            status="PROCESSING",
            visibility=visibility or "",
        )
        file_into_collection(request.user, ir, collection_name)
        _bind_assets_to_request(request.user, ir, asset_ids)
        started = time.monotonic()

        try:
            upstream = requests.post(
                endpoint,
                json=body,
                stream=stream,
                timeout=UPSTREAM_TIMEOUT_SECONDS,
                verify=verify,
                proxies=proxies,
                headers=headers or None,
            )
        except requests.RequestException as e:
            ir.status = "REQUESTED"
            ir.results = {"error": str(e)}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            logger.error("Upstream request failed: %s", e)
            return Response(
                {"error": {"message": str(e), "type": "upstream_error"}},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if not upstream.ok:
            # Pass through the upstream error body so the OpenAI client sees
            # a useful message (provider 429/402 etc. surface verbatim).
            ir.status = "REQUESTED"
            ir.results = {"upstream_status": upstream.status_code}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            return Response(
                upstream.json() if upstream.headers.get("content-type", "").startswith("application/json") else {"error": upstream.text},
                status=upstream.status_code,
            )

        if stream:
            return self._stream_response(upstream, ir, started)
        return self._buffered_response(upstream, ir, started)

    def _buffered_response(self, upstream, ir, started):
        try:
            data = upstream.json()
        except ValueError:
            data = {"raw": upstream.text}
        ir.status = "PROCESSED"
        ir.results = data
        ir.prompt_tokens, ir.completion_tokens, ir.total_tokens = _usage_tokens(data)
        ir.latency_ms = int((time.monotonic() - started) * 1000)
        ir.save(
            update_fields=[
                "status",
                "results",
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "latency_ms",
                "modified_on",
            ]
        )
        Provider.objects.filter(id=ir.provider_id).update(last_seen_at=timezone.now())
        return Response(data, status=upstream.status_code)

    def _stream_response(self, upstream, ir, started):
        chunks = []
        first_token_at = None

        def gen():
            nonlocal first_token_at
            try:
                for chunk in upstream.iter_content(chunk_size=8192):
                    if chunk:
                        if first_token_at is None:
                            first_token_at = time.monotonic()
                        chunks.append(chunk)
                        yield chunk
            finally:
                results = _assemble_streamed_results(chunks, ir.model_name)
                ir.status = "PROCESSED"
                ir.results = results
                ir.prompt_tokens, ir.completion_tokens, ir.total_tokens = _usage_tokens(results)
                ir.latency_ms = int((time.monotonic() - started) * 1000)
                if first_token_at is not None:
                    ir.ttft_ms = int((first_token_at - started) * 1000)
                ir.save(
                    update_fields=[
                        "status",
                        "results",
                        "prompt_tokens",
                        "completion_tokens",
                        "total_tokens",
                        "latency_ms",
                        "ttft_ms",
                        "modified_on",
                    ]
                )
                Provider.objects.filter(id=ir.provider_id).update(
                    last_seen_at=timezone.now()
                )

        resp = StreamingHttpResponse(
            gen(),
            content_type=upstream.headers.get("content-type", "text/event-stream"),
            status=upstream.status_code,
        )
        resp["Cache-Control"] = "no-cache"
        # Tell intermediaries (nginx, etc.) not to buffer the SSE stream.
        resp["X-Accel-Buffering"] = "no"
        return resp


class ChatCompletionsView(_ChatOrCompletionsProxy):
    upstream_path = "/chat/completions"
    inference_type = "LLM"


class CompletionsView(_ChatOrCompletionsProxy):
    upstream_path = "/completions"
    inference_type = "LLM"


def _store_input_audio(user, ir, upload, data: bytes):
    """Persist the uploaded audio as an INPUT_AUDIO MediaAsset linked to the
    request, so the playground/profile can replay it. Best-effort: a storage
    hiccup must not fail the transcription. Returns the asset or None."""
    from django.core.files.base import ContentFile

    from .models import MediaAsset

    try:
        asset = MediaAsset(
            user=user,
            inference_request=ir,
            kind=MediaAsset.INPUT_AUDIO,
            content_type=getattr(upload, "content_type", "") or "",
            size_bytes=len(data),
        )
        asset.file.save(
            getattr(upload, "name", "audio") or "audio",
            ContentFile(data),
            save=False,
        )
        asset.save()
        return asset
    except Exception as e:  # storage misconfig shouldn't break inference
        logger.warning("input-audio store failed: %s", e)
        return None


class AudioTranscriptionsView(_RateLimitHeadersMixin, APIView):
    """``POST /v1/audio/transcriptions`` — OpenAI-compatible speech-to-text.

    Deliberately separate from the JSON LLM proxy: the request is
    ``multipart/form-data`` (an audio file + form fields), the response is a
    single buffered JSON body (no streaming), and routing is restricted to
    STT services. Shares provider routing, request logging, and rate-limit
    headers with the LLM path; nothing else.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "inference"
    inference_type = "STT"
    upstream_path = "/audio/transcriptions"

    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            return Response(
                {"error": {"message": "`file` is required.", "type": "missing_file"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if upload.size and upload.size > settings.STT_MAX_UPLOAD_BYTES:
            return Response(
                {
                    "error": {
                        "message": (
                            f"Audio file too large: {upload.size} bytes (max "
                            f"{settings.STT_MAX_UPLOAD_BYTES})."
                        ),
                        "type": "file_too_large",
                    }
                },
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
        ctype = (upload.content_type or "").split(";", 1)[0].strip().lower()
        if ctype and ctype not in settings.STT_ALLOWED_CONTENT_TYPES:
            return Response(
                {
                    "error": {
                        "message": f"Unsupported audio content-type: {ctype!r}.",
                        "type": "unsupported_media_type",
                    }
                },
                status=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            )

        visibility, collection_name = pop_sharing_params(request)
        model_name = request.data.get("model")
        provider_model = _find_provider_for_model(
            request.user, model_name, service_type="stt"
        )
        if provider_model is None:
            return Response(
                {
                    "error": {
                        "message": (
                            f"No online speech-to-text provider serving model "
                            f"'{model_name}' for this user."
                        ),
                        "type": "no_provider",
                    }
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        provider = provider_model.provider
        served_name = provider_model.name
        canonical = _model_slug(provider_model)
        caps = _model_caps(provider_model)
        supports_ts = "timestamps" in (caps.get("supported_features") or [])

        # Build the upstream form, rewriting the model id to the served name and
        # downgrading verbose_json/timestamp requests the model can't satisfy
        # (some ASR servers, e.g. Qwen3-ASR, 400 on verbose_json).
        data_fields, granularities = [], []
        for key in request.data.keys():
            # The multipart QueryDict is immutable, so sharing extensions are
            # skipped here instead of popped.
            if key == "file" or key in SHARING_KEYS:
                continue
            values = (
                request.data.getlist(key)
                if hasattr(request.data, "getlist")
                else [request.data.get(key)]
            )
            for v in values:
                if key in ("timestamp_granularities", "timestamp_granularities[]"):
                    granularities.append((key, v))
                    continue
                if key == "model":
                    v = served_name or v
                if key == "response_format" and v == "verbose_json" and not supports_ts:
                    v = "json"
                data_fields.append((key, v))
        if "model" not in request.data and served_name:
            data_fields.append(("model", served_name))
        requested_format = request.data.get("response_format") or "json"
        if supports_ts:
            data_fields.extend(granularities)

        # Read the upload once: forward the same bytes upstream and (optionally)
        # persist them. Bounded by STT_MAX_UPLOAD_BYTES checked above.
        audio_bytes = upload.read()

        ir, _overflow = _admit_sync(
            request, provider_model,
            user=request.user,
            provider=provider,
            dispatch_meta=_dispatch_meta(provider_model),
            model_name=canonical or model_name or "",
            inference_type="STT",
            payload={
                "model": canonical or model_name or "",
                "filename": getattr(upload, "name", "") or "",
                "content_type": ctype,
                "size_bytes": len(audio_bytes),
                "response_format": requested_format,
                "language": request.data.get("language") or None,
                "prompt": request.data.get("prompt") or None,
            },
            status="PROCESSING",
            visibility=visibility or "",
        )
        if _overflow is not None:
            return _overflow
        file_into_collection(request.user, ir, collection_name)

        asset = None
        if settings.STT_STORE_INPUT_AUDIO:
            asset = _store_input_audio(request.user, ir, upload, audio_bytes)
            if asset is not None:
                ir.payload["asset_id"] = asset.id
                ir.save(update_fields=["payload", "modified_on"])

        endpoint = provider.tailnet_base_url.rstrip("/") + self.upstream_path
        started = time.monotonic()
        try:
            upstream = requests.post(
                endpoint,
                files={"file": (getattr(upload, "name", "audio"), audio_bytes, ctype or "application/octet-stream")},
                data=data_fields,
                timeout=UPSTREAM_TIMEOUT_SECONDS,
                verify=False,
                proxies=_tailnet_proxies(),
            )
        except requests.RequestException as e:
            ir.status = "REQUESTED"
            ir.results = {"error": str(e)}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            logger.error("Upstream transcription failed: %s", e)
            return Response(
                {"error": {"message": str(e), "type": "upstream_error"}},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if not upstream.ok:
            ir.status = "REQUESTED"
            ir.results = {"upstream_status": upstream.status_code}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            return Response(
                upstream.json()
                if upstream.headers.get("content-type", "").startswith("application/json")
                else {"error": upstream.text},
                status=upstream.status_code,
            )

        try:
            payload = upstream.json()
        except ValueError:
            payload = {"text": upstream.text}

        seconds = _audio_seconds(payload)
        ir.status = "PROCESSED"
        ir.results = payload
        ir.audio_seconds = seconds
        ir.latency_ms = int((time.monotonic() - started) * 1000)
        ir.save(
            update_fields=["status", "results", "audio_seconds", "latency_ms", "modified_on"]
        )
        if asset is not None and seconds is not None and asset.duration_seconds is None:
            asset.duration_seconds = seconds
            asset.save(update_fields=["duration_seconds", "modified_on"])
        # Surface the stored INPUT_AUDIO handle so callers (e.g. the Voice Agent)
        # can persist + replay the user's recording. Only when the response is a
        # JSON object (response_format=text returns a bare string upstream).
        if asset is not None and isinstance(payload, dict):
            payload["audio_asset_id"] = asset.id
            payload["audio_url"] = _asset_url(request, asset)
        Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())
        return Response(payload, status=upstream.status_code)


def _audio_seconds(payload):
    """Audio duration (seconds) from a transcription response — the metering
    signal. OpenAI-compatible servers report it as ``usage.seconds`` (Qwen3-
    ASR) or a top-level ``duration`` (verbose_json). Returns a float or None."""
    if not isinstance(payload, dict):
        return None
    usage = payload.get("usage")
    if isinstance(usage, dict):
        for key in ("seconds", "duration", "input_seconds"):
            v = usage.get(key)
            if isinstance(v, (int, float)) and v >= 0:
                return float(v)
    dur = payload.get("duration")
    if isinstance(dur, (int, float)) and dur >= 0:
        return float(dur)
    return None


# --- image generation ------------------------------------------------------


def _image_output_meta(item, prompt):
    """Generation metadata a provider reports per output image, worth keeping
    with the asset: ``revised_prompt`` (what the model actually rendered from
    — e.g. FLUX 3 Klein's prompt-upsampler caption; only kept when it differs
    from the prompt as typed), ``upsampled`` and the resolved ``seed``. Empty
    for providers that report none of these."""
    meta = {}
    revised = item.get("revised_prompt")
    if isinstance(revised, str) and revised.strip() and revised.strip() != (prompt or "").strip():
        meta["revised_prompt"] = revised.strip()
    if isinstance(item.get("upsampled"), bool):
        meta["upsampled"] = item["upsampled"]
    seed = item.get("seed")
    if isinstance(seed, int) and not isinstance(seed, bool):
        meta["seed"] = seed
    return meta


def _image_results_meta(metas):
    """``InferenceRequest.results["metadata"]`` for an image request: one
    entry per stored image (same order as ``image_asset_ids``), or None when
    no image carried any metadata."""
    return {"images": metas} if any(metas) else None


def _store_output_image(user, ir, b64_str, index, metadata=None):
    """Decode an upstream base64 image and persist it as an OUTPUT_IMAGE
    MediaAsset in object storage (with any per-image generation ``metadata``).
    Returns the asset, or None on bad data."""
    import base64

    from django.core.files.base import ContentFile

    from .models import MediaAsset

    try:
        raw = base64.b64decode(b64_str)
    except (ValueError, TypeError):
        return None
    asset = MediaAsset(
        user=user,
        inference_request=ir,
        kind=MediaAsset.OUTPUT_IMAGE,
        content_type="image/png",
        size_bytes=len(raw),
        metadata=metadata or {},
    )
    asset.file.save(f"image-{index}.png", ContentFile(raw), save=False)
    asset.save()
    return asset


def _asset_url(request, asset) -> str:
    from .serializers import asset_url

    return asset_url(asset, request)


# Model-specific image knobs inference.club passes straight through to the
# provider and keeps in the stored payload (so history, retry and async
# jobs replay them). Which ones a model honours is advertised per model via
# `supported_features` (e.g. `seed`, `steps`, `negative-prompt`,
# `transparent-background`, `custom-size`, `prompt-upsampling`,
# `layout-boxes`) — see the Qwen-Image 2.1 and FLUX 3 Image Klein services in
# the agent docs. Unknown keys are dropped rather than forwarded blindly.
from .seeds import pick_seed  # noqa: E402

IMAGE_EXTRA_PARAMS = ("seed", "steps", "negative_prompt", "guidance", "background", "upsample", "boxes")
MAX_LAYOUT_BOXES = 32


def _image_extras(data):
    """Pick the IMAGE_EXTRA_PARAMS present in a request body / form, coerced:
    ints for seed/steps, float for guidance, bool for upsample, a compact JSON
    list string for boxes (a list in a JSON body, a string in a form — the same
    on the wire either way), strings otherwise. Bad values are ignored (the
    field is simply not forwarded)."""
    out = {}
    for key in IMAGE_EXTRA_PARAMS:
        v = data.get(key)
        if v in (None, ""):
            continue
        try:
            if key in ("seed", "steps"):
                out[key] = int(v)
            elif key == "guidance":
                out[key] = float(v)
            elif key == "upsample":
                out[key] = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
            elif key == "boxes":
                boxes = json.loads(v) if isinstance(v, str) else v
                if isinstance(boxes, list) and boxes and all(isinstance(b, dict) for b in boxes):
                    out[key] = json.dumps(boxes[:MAX_LAYOUT_BOXES], separators=(",", ":"))
            else:
                out[key] = str(v)
        except (TypeError, ValueError):
            continue
    return out


def _model_takes_seed(provider_model) -> bool:
    """The deployment declares the ``seed`` feature (see _model_caps)."""
    try:
        return "seed" in (_model_caps(provider_model).get("supported_features") or [])
    except Exception:  # noqa: BLE001 - a placeholder/offline model has no service
        return False


def _image_extras_seeded(data, provider_model):
    """``_image_extras`` plus a concrete seed when the model takes one and the
    caller left it out, so every image can be made again. Call once per
    request and reuse the result: each call draws a new seed."""
    extras = _image_extras(data)
    if _model_takes_seed(provider_model):
        extras["seed"] = pick_seed(extras.get("seed"))
    return extras


class _ImageProxyBase(_RateLimitHeadersMixin, APIView):
    """Shared logic for /v1/images/* : synchronous, buffered, b64_json forced
    upstream, outputs stored in MinIO. Deliberately separate from the JSON LLM
    proxy and the STT view; routes only to ``image`` services."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "inference"
    inference_type = "IMAGE"
    upstream_path = ""  # set by subclass

    def _no_provider(self, model_name):
        return Response(
            {
                "error": {
                    "message": (
                        f"No online image provider serving model "
                        f"'{model_name}' for this user."
                    ),
                    "type": "no_provider",
                }
            },
            status=status.HTTP_404_NOT_FOUND,
        )

    def _finalize(self, request, ir, upstream, started, requested_format):
        """Store output images, shape the client response (url default /
        b64_json on request), and finalize the InferenceRequest."""
        if not upstream.ok:
            ir.status = "REQUESTED"
            ir.results = {"upstream_status": upstream.status_code}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            return Response(
                upstream.json()
                if upstream.headers.get("content-type", "").startswith("application/json")
                else {"error": upstream.text},
                status=upstream.status_code,
            )

        try:
            payload = upstream.json()
        except ValueError:
            payload = {}
        data = payload.get("data") if isinstance(payload, dict) else None
        out_data, asset_ids, metas = [], [], []
        prompt = (ir.payload or {}).get("prompt") or ""
        for i, item in enumerate(data or []):
            if not isinstance(item, dict):
                continue
            b64 = item.get("b64_json")
            meta = _image_output_meta(item, prompt)
            asset = _store_output_image(request.user, ir, b64, i, meta) if b64 else None
            if asset is not None:
                asset_ids.append(asset.id)
                metas.append(meta)
            entry = {}
            if requested_format == "b64_json":
                entry["b64_json"] = b64
            elif asset is not None:
                entry["url"] = _asset_url(request, asset)
            if item.get("revised_prompt"):
                entry["revised_prompt"] = item["revised_prompt"]
            if entry:
                out_data.append(entry)

        ir.status = "PROCESSED"
        ir.image_count = len(asset_ids)
        ir.results = {
            "created": payload.get("created") if isinstance(payload, dict) else None,
            "image_asset_ids": asset_ids,
            "count": len(asset_ids),
        }
        if meta := _image_results_meta(metas):
            ir.results["metadata"] = meta
        ir.latency_ms = int((time.monotonic() - started) * 1000)
        ir.save(
            update_fields=["status", "image_count", "results", "latency_ms", "modified_on"]
        )
        Provider.objects.filter(id=ir.provider_id).update(last_seen_at=timezone.now())
        return Response(
            {"created": payload.get("created") if isinstance(payload, dict) else None,
             # Mirrors the mesh/video endpoints — lets the UI link the stored
             # request (e.g. set a generated image as cover art) without a
             # follow-up list query.
             "request_id": str(ir.id),
             "data": out_data},
            status=upstream.status_code,
        )

    def _forward_error(self, ir, started, exc):
        ir.status = "REQUESTED"
        ir.results = {"error": str(exc)}
        ir.latency_ms = int((time.monotonic() - started) * 1000)
        ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
        logger.error("Upstream image request failed: %s", exc)
        return Response(
            {"error": {"message": str(exc), "type": "upstream_error"}},
            status=status.HTTP_502_BAD_GATEWAY,
        )


def _riva_encoding(response_format):
    """Map an OpenAI ``response_format`` to a (riva_encoding, content_type, ext).
    Riva returns WAV (LINEAR_PCM) natively; we support that and OGG/Opus, and
    fall back to WAV for formats Riva can't produce (mp3/aac/flac) rather than
    transcoding."""
    fmt = (response_format or "wav").lower()
    if fmt in ("opus", "ogg"):
        return "OGGOPUS", "audio/ogg", "ogg"
    # wav, pcm, and the unsupported mp3/aac/flac all resolve to WAV.
    return "LINEAR_PCM", "audio/wav", "wav"


def _wav_seconds(audio: bytes):
    """Duration (seconds) of a WAV blob, for metering. None for non-WAV."""
    import io
    import wave

    try:
        with wave.open(io.BytesIO(audio)) as w:
            rate = w.getframerate()
            return round(w.getnframes() / float(rate), 3) if rate else None
    except Exception:
        return None


def _tts_model_params(pm) -> dict:
    """``?model=<served id>`` for the Riva speech paths. The agent routes
    ``/audio/synthesize`` and ``/audio/list_voices`` by it when a host runs more
    than one tts service (Magpie on a GPU, nano-edge-tts on a CPU); a Riva NIM
    ignores the unknown query parameter."""
    name = getattr(pm, "name", "") or ""
    return {"model": name} if name else {}


def _flatten_voices(data) -> list:
    """Flatten Riva's nested list_voices shape
    ``{"en-US,es-US,...": {"voices": [...]}}`` into a sorted unique list."""
    out: list[str] = []
    if isinstance(data, dict):
        for v in data.values():
            if isinstance(v, dict) and isinstance(v.get("voices"), list):
                out.extend(str(x) for x in v["voices"])
            elif isinstance(v, list):
                out.extend(str(x) for x in v)
    elif isinstance(data, list):
        out.extend(str(x) for x in data)
    return sorted(set(out))


class AudioSpeechView(_RateLimitHeadersMixin, APIView):
    """``POST /v1/audio/speech`` — OpenAI-compatible text-to-speech.

    The request is the OpenAI shape (`model`, `input`, `voice`, …); we adapt it
    to the provider's NVIDIA Riva ``/v1/audio/synthesize`` endpoint, store the
    generated audio (public OUTPUT_AUDIO), and return the raw audio bytes —
    exactly like the OpenAI API. Routes only to `tts` services.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "inference"
    inference_type = "TTS"

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        visibility, collection_name = pop_sharing_params(request)
        go_async = _pop_async(request)
        text = body.get("input")
        if not isinstance(text, str) or not text.strip():
            return Response(
                {"error": {"message": "`input` is required.", "type": "missing_input"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(text) > settings.TTS_MAX_INPUT_CHARS:
            return Response(
                {"error": {"message": "Input text too long.", "type": "request_too_large"}},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )

        model_name = body.get("model")
        provider_model = _find_provider_for_model(
            request.user, model_name, service_type="tts"
        )
        if provider_model is None and go_async is False:
            # async:"auto" + known model whose provider is offline → queue it.
            from .capacity import offline_placeholder

            provider_model = offline_placeholder(request, model_name, "tts")
            go_async = provider_model is not None
        if provider_model is None:
            return Response(
                {
                    "error": {
                        "message": f"No online text-to-speech provider serving model "
                        f"'{model_name}' for this user.",
                        "type": "no_provider",
                    }
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        provider = provider_model.provider
        canonical = _model_slug(provider_model)
        voice = body.get("voice") or settings.TTS_DEFAULT_VOICE
        language = body.get("language") or settings.TTS_DEFAULT_LANGUAGE
        try:
            sample_rate = int(body.get("sample_rate_hz") or settings.TTS_DEFAULT_SAMPLE_RATE)
        except (TypeError, ValueError):
            sample_rate = settings.TTS_DEFAULT_SAMPLE_RATE
        requested_format = body.get("response_format") or "wav"
        encoding, content_type, ext = _riva_encoding(requested_format)

        stored_payload = {
            "model": canonical or model_name or "",
            "input": text,
            "voice": voice,
            "language": language,
            "response_format": requested_format,
        }
        if go_async:
            return _enqueue_async(
                request, self.inference_type, stored_payload,
                visibility, collection_name, model_name=canonical or model_name or "",
            )

        ir, _overflow = _admit_sync(
            request, provider_model, stored_payload=stored_payload, collection_name=collection_name,
            user=request.user,
            provider=provider,
            dispatch_meta=_dispatch_meta(provider_model),
            model_name=canonical or model_name or "",
            inference_type="TTS",
            payload=stored_payload,
            status="PROCESSING",
            visibility=visibility or "",
        )
        if _overflow is not None:
            return _overflow
        file_into_collection(request.user, ir, collection_name)

        # Adapt to Riva's multipart /audio/synthesize. Sent as multipart form
        # fields (files with (None, value)) to match the NIM's expectation.
        endpoint = provider.tailnet_base_url.rstrip("/") + "/audio/synthesize"
        fields = {
            "text": (None, text),
            "language": (None, language),
            "voice": (None, voice),
            "sample_rate_hz": (None, str(sample_rate)),
            "encoding": (None, encoding),
        }
        started = time.monotonic()
        try:
            upstream = requests.post(
                endpoint, files=fields, params=_tts_model_params(provider_model),
                timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
            )
        except requests.RequestException as e:
            ir.status = "REQUESTED"
            ir.results = {"error": str(e)}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            logger.error("Upstream speech synthesis failed: %s", e)
            return Response(
                {"error": {"message": str(e), "type": "upstream_error"}},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if not upstream.ok:
            ir.status = "REQUESTED"
            ir.results = {"upstream_status": upstream.status_code}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            return Response(
                upstream.json()
                if upstream.headers.get("content-type", "").startswith("application/json")
                else {"error": upstream.text[:500]},
                status=upstream.status_code,
            )

        audio = upstream.content
        out_ct = upstream.headers.get("content-type") or content_type
        seconds = _wav_seconds(audio)

        from django.core.files.base import ContentFile

        from .models import MediaAsset

        asset = None
        try:
            asset = MediaAsset(
                user=request.user, inference_request=ir, kind=MediaAsset.OUTPUT_AUDIO,
                content_type=out_ct, size_bytes=len(audio), duration_seconds=seconds,
            )
            asset.file.save(f"speech.{ext}", ContentFile(audio), save=False)
            asset.save()
        except Exception as e:
            logger.warning("output-audio store failed: %s", e)

        ir.status = "PROCESSED"
        ir.audio_seconds = seconds
        ir.results = {
            "audio_asset_id": asset.id if asset else None,
            "content_type": out_ct,
            "voice": voice,
            "characters": len(text),
        }
        ir.latency_ms = int((time.monotonic() - started) * 1000)
        ir.save(
            update_fields=["status", "audio_seconds", "results", "latency_ms", "modified_on"]
        )
        Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())

        # Bytes carry X-Asset-Id/X-Asset-Url so callers (Voice Agent) can persist +
        # replay this reply; delivery:"url" returns JSON instead.
        return media_response(request, ir, asset, audio, out_ct, f"speech.{ext}")


class AudioEnhanceView(_RateLimitHeadersMixin, APIView):
    """``POST /v1/audio/enhance`` — speech enhancement (NVIDIA Maxine Studio
    Voice). Audio file IN → cleaned audio file OUT.

    The request is ``multipart/form-data`` (an audio ``file`` + form fields)
    like ``/v1/audio/transcriptions``; the response is the raw enhanced audio
    bytes and a stored OUTPUT_AUDIO asset, like ``/v1/audio/speech``. Routes
    only to ``audio-enhance`` services.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "inference"
    inference_type = "ENHANCE"
    upstream_path = "/audio/enhance"

    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            return Response(
                {"error": {"message": "`file` is required.", "type": "missing_file"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if upload.size and upload.size > settings.STT_MAX_UPLOAD_BYTES:
            return Response(
                {
                    "error": {
                        "message": (
                            f"Audio file too large: {upload.size} bytes (max "
                            f"{settings.STT_MAX_UPLOAD_BYTES})."
                        ),
                        "type": "file_too_large",
                    }
                },
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
        ctype = (upload.content_type or "").split(";", 1)[0].strip().lower()
        if ctype and ctype not in settings.STT_ALLOWED_CONTENT_TYPES:
            return Response(
                {
                    "error": {
                        "message": f"Unsupported audio content-type: {ctype!r}.",
                        "type": "unsupported_media_type",
                    }
                },
                status=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            )

        visibility, collection_name = pop_sharing_params(request)
        model_name = request.data.get("model")
        provider_model = _find_provider_for_model(
            request.user, model_name, service_type="audio-enhance"
        )
        if provider_model is None:
            return Response(
                {
                    "error": {
                        "message": (
                            f"No online audio-enhancement provider serving model "
                            f"'{model_name}' for this user."
                        ),
                        "type": "no_provider",
                    }
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        provider = provider_model.provider
        served_name = provider_model.name
        canonical = _model_slug(provider_model)
        requested_format = request.data.get("response_format") or "wav"
        _, content_type, ext = _riva_encoding(requested_format)

        # Read the upload once: forward the same bytes upstream and persist them.
        # Bounded by STT_MAX_UPLOAD_BYTES checked above.
        audio_bytes = upload.read()

        ir, _overflow = _admit_sync(
            request, provider_model,
            user=request.user,
            provider=provider,
            dispatch_meta=_dispatch_meta(provider_model),
            model_name=canonical or model_name or "",
            inference_type="ENHANCE",
            payload={
                "model": canonical or model_name or "",
                "filename": getattr(upload, "name", "") or "",
                "content_type": ctype,
                "size_bytes": len(audio_bytes),
                "response_format": requested_format,
            },
            status="PROCESSING",
            visibility=visibility or "",
        )
        if _overflow is not None:
            return _overflow
        file_into_collection(request.user, ir, collection_name)

        in_asset = None
        if settings.STT_STORE_INPUT_AUDIO:
            in_asset = _store_input_audio(request.user, ir, upload, audio_bytes)
            if in_asset is not None:
                ir.payload["input_asset_id"] = in_asset.id
                ir.save(update_fields=["payload", "modified_on"])

        # Maxine Studio Voice only accepts PCM WAV — webm/opus (the browser mic
        # recorder's default), ogg, m4a, etc. fail upstream with INVALID_ARGUMENT.
        # Normalize any non-WAV input to WAV before forwarding; the stored
        # INPUT_AUDIO keeps the user's original bytes for replay.
        fwd_bytes = audio_bytes
        fwd_ct = ctype or "application/octet-stream"
        fwd_name = getattr(upload, "name", "audio") or "audio"
        if ctype not in ("audio/wav", "audio/x-wav", "audio/wave"):
            wav = _ffmpeg_to_wav(audio_bytes)
            if wav:
                fwd_bytes, fwd_ct, fwd_name = wav, "audio/wav", "audio.wav"
            else:
                logger.warning(
                    "audio/enhance: could not transcode %r to wav; forwarding as-is", ctype
                )

        endpoint = provider.tailnet_base_url.rstrip("/") + self.upstream_path
        data_fields = [("model", served_name or canonical or model_name or "")]
        if requested_format:
            data_fields.append(("response_format", requested_format))
        started = time.monotonic()
        try:
            upstream = requests.post(
                endpoint,
                files={"file": (fwd_name, fwd_bytes, fwd_ct)},
                data=data_fields,
                timeout=UPSTREAM_TIMEOUT_SECONDS,
                verify=False,
                proxies=_tailnet_proxies(),
            )
        except requests.RequestException as e:
            ir.status = "REQUESTED"
            ir.results = {"error": str(e)}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            logger.error("Upstream audio enhancement failed: %s", e)
            return Response(
                {"error": {"message": str(e), "type": "upstream_error"}},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if not upstream.ok:
            ir.status = "REQUESTED"
            ir.results = {"upstream_status": upstream.status_code}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            return Response(
                upstream.json()
                if upstream.headers.get("content-type", "").startswith("application/json")
                else {"error": upstream.text[:500]},
                status=upstream.status_code,
            )

        audio = upstream.content
        out_ct = upstream.headers.get("content-type") or content_type
        seconds = _wav_seconds(audio)

        from django.core.files.base import ContentFile

        from .models import MediaAsset

        out_asset = None
        try:
            out_asset = MediaAsset(
                user=request.user, inference_request=ir, kind=MediaAsset.OUTPUT_AUDIO,
                content_type=out_ct, size_bytes=len(audio), duration_seconds=seconds,
            )
            out_asset.file.save(f"enhanced.{ext}", ContentFile(audio), save=False)
            out_asset.save()
        except Exception as e:
            logger.warning("output-audio store failed: %s", e)

        ir.status = "PROCESSED"
        ir.audio_seconds = seconds
        ir.results = {
            "audio_asset_id": out_asset.id if out_asset else None,
            "input_asset_id": in_asset.id if in_asset else None,
            "content_type": out_ct,
        }
        ir.latency_ms = int((time.monotonic() - started) * 1000)
        ir.save(
            update_fields=["status", "audio_seconds", "results", "latency_ms", "modified_on"]
        )
        Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())

        return media_response(request, ir, out_asset, audio, out_ct, f"enhanced.{ext}")


# --- Voice cloning (Dia) — see docs/prd/09-voice-cloning.md ------------------

_SPEAKER_TAG_RE = re.compile(r"\[S(\d+)\]")


def _append_dia_end_tag(text):
    """Dia generates much cleaner audio when the script ends with a dangling
    speaker tag that marks end-of-sequence (nothing after it). Append it on a
    new line: the *other* speaker for a two-speaker dialogue (``…[S2] hi`` →
    ``…[S2] hi\\n[S1]``), or the same speaker when only one is used (``[S1]
    story`` → ``[S1] story\\n[S1]``). No-op when there are no tags or the script
    already ends with a bare tag."""
    s = (text or "").rstrip()
    if not s or _SPEAKER_TAG_RE.search(s) is None:
        return s
    if re.search(r"\[S\d+\]\s*$", s):  # already ends on a dangling tag
        return s
    nums = [int(n) for n in _SPEAKER_TAG_RE.findall(s)]
    last = nums[-1]
    nxt = (2 if last == 1 else 1) if len(set(nums)) >= 2 else last
    return f"{s}\n[S{nxt}]"


def _normalize_script(text):
    """Normalize a voice script and report which speakers it uses.

    Returns ``(normalized_text, speakers_used:set, error:str|None)``:

    - No ``[S*]`` tag at all → treat the whole thing as one line and prefix
      ``[S1] `` (the single-speaker default).
    - Has tags → must start with ``[S1]`` and use only ``[S1]``/``[S2]``
      (``[S3]+`` is rejected in V1).

    The returned text ends with a dangling speaker tag (see
    ``_append_dia_end_tag``); ``speakers_used`` reflects the real content turns,
    not that trailing control tag.
    """
    s = (text or "").strip()
    nums = [int(n) for n in _SPEAKER_TAG_RE.findall(s)]
    if not nums:
        return _append_dia_end_tag("[S1] " + s), {"S1"}, None
    if not s.startswith("[S1]"):
        return None, None, "Script must start with [S1]."
    bad = sorted({n for n in nums if n not in (1, 2)})
    if bad:
        tags = ", ".join(f"[S{n}]" for n in bad)
        return None, None, f"Only [S1] and [S2] are supported (found {tags})."
    return _append_dia_end_tag(s), {f"S{n}" for n in nums}, None


def _has_feature(pm, feature):
    return feature in (_model_caps(pm).get("supported_features") or [])


def _find_voice_provider(user, model_name):
    """Pick an online ``tts`` deployment that can voice-clone (advertises the
    ``voice-cloning`` feature). With an explicit ``model_name`` we defer to the
    normal router (the agent's voice route picks the Dia backend); otherwise we
    scan for the first accessible voice-cloning model."""
    if model_name:
        return _find_provider_for_model(user, model_name, service_type="tts")
    for provider in _online_providers(user):
        for pm in (
            provider.models.filter(is_active=True)
            .filter(service__service_type="tts")
            .select_related("provider", "service", "catalog_model")
        ):
            if _has_feature(pm, "voice-cloning"):
                return pm
    github_login = _user_real_github_login(user)
    candidates = (
        ProviderModel.objects.filter(
            is_active=True,
            provider__is_active=True,
            provider__accepting_requests=True,
        )
        .exclude(provider__tailnet_hostname="")
        .filter(service__service_type="tts")
        .select_related("provider", "service", "catalog_model")
    )
    for pm in candidates:
        if (
            _has_feature(pm, "voice-cloning")
            and _model_accessible(pm, user, github_login)
            and pm.provider.is_online
        ):
            return pm
    return None


def _pick_stt_model(user, model_name=None):
    """An online STT deployment for internal (voice-sample) transcription."""
    if model_name:
        return _find_provider_for_model(user, model_name, service_type="stt")
    for provider in _online_providers(user):
        pm = (
            provider.models.filter(is_active=True)
            .filter(service__service_type="stt")
            .select_related("provider", "service", "catalog_model")
            .first()
        )
        if pm is not None:
            return pm
    github_login = _user_real_github_login(user)
    candidates = (
        ProviderModel.objects.filter(
            is_active=True,
            provider__is_active=True,
            provider__accepting_requests=True,
        )
        .exclude(provider__tailnet_hostname="")
        .filter(service__service_type="stt")
        .select_related("provider", "service", "catalog_model")
    )
    for pm in candidates:
        if _model_accessible(pm, user, github_login) and pm.provider.is_online:
            return pm
    return None


def transcribe_audio_bytes(user, audio_bytes, filename="sample.wav",
                           content_type="audio/wav", model_name=None):
    """Best-effort STT used to auto-fill a voice sample's transcript. Returns
    ``(text, error)``. Intentionally *not* a billable ``InferenceRequest`` — a
    library utility, like a thumbnail. If no STT provider is online the caller
    keeps the sample with an empty transcript and the UI nudges for a manual
    one (Dia can't clone without it)."""
    pm = _pick_stt_model(user, model_name)
    if pm is None:
        return None, "no_stt_provider"
    provider = pm.provider
    endpoint = provider.tailnet_base_url.rstrip("/") + "/audio/transcriptions"
    try:
        upstream = requests.post(
            endpoint,
            files={"file": (filename, audio_bytes, content_type or "application/octet-stream")},
            data=[("model", pm.name), ("response_format", "json")],
            timeout=UPSTREAM_TIMEOUT_SECONDS,
            verify=False,
            proxies=_tailnet_proxies(),
        )
    except requests.RequestException as e:
        return None, str(e)
    if not upstream.ok:
        return None, f"upstream_{upstream.status_code}"
    try:
        payload = upstream.json()
    except ValueError:
        payload = {"text": upstream.text}
    return (payload.get("text") or "").strip(), None


def _read_asset_bytes(asset):
    """Read a stored MediaAsset's bytes through the storage backend."""
    f = asset.file
    f.open("rb")
    try:
        return f.read()
    finally:
        try:
            f.close()
        except Exception:
            pass


def _ffmpeg_to_wav(data, sample_rate=44100):
    """Transcode arbitrary audio bytes (webm/opus/mp3/m4a/ogg/…) to 16-bit PCM
    mono WAV via ffmpeg. Returns wav bytes, or ``None`` if ffmpeg is missing or
    the decode fails.

    Browser voice samples are recorded as webm/opus, which Dia's ``soundfile``
    (libsndfile) reader can't open ("Format not recognised"), so any audio
    prompt must be normalized to a real WAV here first. Uses temp files (not a
    pipe) so ffmpeg writes a proper seekable RIFF header."""
    import os
    import shutil
    import subprocess
    import tempfile

    if not data or shutil.which("ffmpeg") is None:
        return None
    inp = outp = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".in", delete=False) as fin:
            fin.write(data)
            inp = fin.name
        outp = inp + ".wav"
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", inp,
             "-ac", "1", "-ar", str(sample_rate), outp],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
        )
        if proc.returncode == 0 and os.path.exists(outp) and os.path.getsize(outp) > 44:
            with open(outp, "rb") as f:
                return f.read()
    except Exception as e:
        logger.warning("ffmpeg transcode failed: %s", e)
    finally:
        for p in (inp, outp):
            if p:
                try:
                    os.unlink(p)
                except OSError:
                    pass
    return None


def _is_wav(data) -> bool:
    return bool(data) and data[:4] == b"RIFF" and data[8:12] == b"WAVE"


def _concat_wavs(wavs, gap_seconds=0.3):
    """Concatenate uniform PCM WAV clips (mono, same rate — as produced by
    ``_ffmpeg_to_wav``) into one WAV with a short silence gap between speakers.
    Pure stdlib (``wave``), no numpy/soundfile. Returns wav bytes or ``None``."""
    import io as _io
    import wave

    try:
        out = _io.BytesIO()
        writer = None
        params = None
        for i, wb in enumerate(wavs):
            r = wave.open(_io.BytesIO(wb), "rb")
            try:
                if writer is None:
                    params = r.getparams()
                    writer = wave.open(out, "wb")
                    writer.setparams(params)
                writer.writeframes(r.readframes(r.getnframes()))
            finally:
                r.close()
            if i < len(wavs) - 1 and params is not None:
                gap = int(params.framerate * gap_seconds) * params.sampwidth * params.nchannels
                writer.writeframes(b"\x00" * gap)
        if writer is not None:
            writer.close()
            return out.getvalue()
    except Exception as e:
        logger.warning("wav concat failed: %s", e)
    return None


def _clamp(val, lo, hi, default):
    try:
        n = float(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


class VoiceGenerationsView(_RateLimitHeadersMixin, APIView):
    """``POST /v1/voice/generations`` — Dia voice cloning / text-to-dialogue.

    A JSON shape (``model``, ``input`` script, optional ``speakers`` map of
    ``S1``/``S2`` → voice-sample id, and Dia sampling controls). Routes only to
    ``tts`` services advertising ``voice-cloning``. The view resolves the
    referenced private voice samples to ``(audio, transcript)``, assembles
    Dia's audio prompt, forwards a multipart request through the agent
    (``/v1/voice/generations`` → Dia's ``/generate``), stores the result as a
    public ``OUTPUT_AUDIO``, and returns the bytes. See
    docs/prd/09-voice-cloning.md.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "inference"
    inference_type = "VOICE"
    upstream_path = "/voice/generations"

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        visibility, collection_name = pop_sharing_params(request)
        raw_text = body.get("input")
        if not isinstance(raw_text, str) or not raw_text.strip():
            return Response(
                {"error": {"message": "`input` is required.", "type": "missing_input"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(raw_text) > settings.TTS_MAX_INPUT_CHARS:
            return Response(
                {"error": {"message": "Input text too long.", "type": "request_too_large"}},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )

        text, speakers_used, err = _normalize_script(raw_text)
        if err:
            return Response(
                {"error": {"message": err, "type": "invalid_script"}},
                status=status.HTTP_400_BAD_REQUEST,
            )

        model_name = body.get("model")
        provider_model = _find_voice_provider(request.user, model_name)
        if provider_model is None:
            return Response(
                {
                    "error": {
                        "message": f"No online voice-cloning provider serving model "
                        f"'{model_name}' for this user.",
                        "type": "no_provider",
                    }
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        provider = provider_model.provider
        canonical = _model_slug(provider_model)

        # Resolve speaker → voice sample (only speakers the script actually uses,
        # in S1→S2 order so prompt audio and prompt transcript line up).
        from .models import VoiceSample

        speakers = body.get("speakers") if isinstance(body.get("speakers"), dict) else {}
        resolved = []
        for key in ("S1", "S2"):
            if key not in speakers_used or not speakers.get(key):
                continue
            try:
                sample = VoiceSample.objects.select_related("audio").get(
                    id=speakers[key], user=request.user
                )
            except (VoiceSample.DoesNotExist, ValueError, TypeError):
                return Response(
                    {"error": {"message": f"Voice sample {speakers[key]!r} not found.",
                               "type": "invalid_voice_sample"}},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not (sample.transcript or "").strip():
                return Response(
                    {"error": {"message": f"Voice sample for {sample.speaker_name!r} has no "
                               f"transcript; Dia needs one to clone.",
                               "type": "missing_transcript"}},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            resolved.append((key, sample))

        cfg_scale = _clamp(body.get("cfg_scale"), 1.0, 5.0, 3.0)
        temperature = _clamp(body.get("temperature"), 0.1, 2.0, 1.8)
        top_p = _clamp(body.get("top_p"), 0.1, 1.0, 0.95)
        cfg_filter_top_k = int(_clamp(body.get("cfg_filter_top_k"), 1, 100, 45))
        speed_factor = _clamp(body.get("speed_factor"), 0.5, 2.0, 1.0)
        max_new_tokens = int(_clamp(body.get("max_new_tokens"), 256, 4096, 3072))
        seed = pick_seed(body.get("seed"))

        # Assemble the cloning prompt: one tagged transcript line per speaker,
        # and a single audio prompt (the clip, or two clips concatenated). Each
        # clip is transcoded to real WAV first — browser samples are webm/opus,
        # which Dia's soundfile reader can't open.
        audio_prompt_bytes = None
        prompt_transcript = ""
        prompt_note = None
        if resolved:
            lines = [f"[{k}] {s.transcript.strip()}" for k, s in resolved]
            clips = []
            for _key, s in resolved:
                raw = _read_asset_bytes(s.audio)
                wav = _ffmpeg_to_wav(raw)
                if wav is None and _is_wav(raw):
                    wav = raw  # already a real WAV (e.g. ffmpeg unavailable)
                if wav is None:
                    return Response(
                        {"error": {"message": f"Could not decode the voice-sample "
                                   f"audio for {s.speaker_name!r} (format "
                                   f"{s.audio.content_type or 'unknown'!r}). Re-record "
                                   f"the sample or upload a WAV/MP3.",
                                   "type": "audio_decode_failed"}},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                clips.append(wav)
            prompt_transcript = "\n".join(lines)
            if len(clips) == 1:
                audio_prompt_bytes = clips[0]
            else:
                concat = _concat_wavs(clips)
                if concat is not None:
                    audio_prompt_bytes = concat
                else:
                    # Couldn't merge two voices — clone S1 only.
                    audio_prompt_bytes = clips[0]
                    prompt_transcript = lines[0]
                    prompt_note = "multi_voice_clone_unavailable"

        ir, _overflow = _admit_sync(
            request, provider_model,
            user=request.user,
            provider=provider,
            dispatch_meta=_dispatch_meta(provider_model),
            model_name=canonical or model_name or "",
            inference_type="VOICE",
            payload={
                "model": canonical or model_name or "",
                "input": text,
                "speakers": {k: s.id for k, s in resolved},
                "cfg_scale": cfg_scale,
                "temperature": temperature,
                "top_p": top_p,
                "cfg_filter_top_k": cfg_filter_top_k,
                "speed_factor": speed_factor,
                "max_new_tokens": max_new_tokens,
                "seed": seed,
            },
            status="PROCESSING",
            visibility=visibility or "",
        )
        if _overflow is not None:
            return _overflow
        file_into_collection(request.user, ir, collection_name)

        fields = {
            "text": (None, text),
            "max_new_tokens": (None, str(max_new_tokens)),
            "cfg_scale": (None, str(cfg_scale)),
            "temperature": (None, str(temperature)),
            "top_p": (None, str(top_p)),
            "cfg_filter_top_k": (None, str(cfg_filter_top_k)),
            "speed_factor": (None, str(speed_factor)),
            "seed": (None, str(seed)),
        }
        if audio_prompt_bytes is not None:
            fields["audio_prompt_text"] = (None, prompt_transcript)
            fields["audio_prompt"] = ("prompt.wav", audio_prompt_bytes, "audio/wav")

        endpoint = provider.tailnet_base_url.rstrip("/") + self.upstream_path
        started = time.monotonic()
        try:
            upstream = requests.post(
                endpoint, files=fields, timeout=UPSTREAM_TIMEOUT_SECONDS,
                verify=False, proxies=_tailnet_proxies(),
            )
        except requests.RequestException as e:
            ir.status = "REQUESTED"
            ir.results = {"error": str(e)}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            logger.error("Upstream voice generation failed: %s", e)
            return Response(
                {"error": {"message": str(e), "type": "upstream_error"}},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if not upstream.ok:
            err_text = (upstream.text or "")[:1000]
            ir.status = "REQUESTED"
            ir.results = {"upstream_status": upstream.status_code, "error": err_text}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            return Response(
                upstream.json()
                if upstream.headers.get("content-type", "").startswith("application/json")
                else {"error": {"message": err_text, "type": "upstream_error"}},
                status=upstream.status_code,
            )

        audio = upstream.content
        out_ct = (upstream.headers.get("content-type") or "audio/wav").split(";", 1)[0]
        try:
            seconds = float(upstream.headers.get("x-duration-seconds") or 0) or _wav_seconds(audio)
        except (TypeError, ValueError):
            seconds = _wav_seconds(audio)
        used_seed = upstream.headers.get("x-seed")

        from django.core.files.base import ContentFile

        from .models import MediaAsset

        asset = None
        try:
            asset = MediaAsset(
                user=request.user, inference_request=ir, kind=MediaAsset.OUTPUT_AUDIO,
                content_type=out_ct, size_bytes=len(audio), duration_seconds=seconds,
            )
            asset.file.save("voice.wav", ContentFile(audio), save=False)
            asset.save()
        except Exception as e:
            logger.warning("voice output-audio store failed: %s", e)

        ir.status = "PROCESSED"
        ir.audio_seconds = seconds
        ir.results = {
            "audio_asset_id": asset.id if asset else None,
            "content_type": out_ct,
            "seed": used_seed,
            "characters": len(text),
        }
        if prompt_note:
            ir.results["note"] = prompt_note
        ir.latency_ms = int((time.monotonic() - started) * 1000)
        ir.save(
            update_fields=["status", "audio_seconds", "results", "latency_ms", "modified_on"]
        )
        Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())

        resp = media_response(request, ir, asset, audio, out_ct, "voice.wav")
        if used_seed:
            resp["x-seed"] = used_seed
        return resp


# Output format → (content_type, file extension) for generated music. The agent
# passes the real Content-Type back from ACE-Step's audio download, so this is
# only the fallback + the stored-file extension.
_MUSIC_FORMATS = {
    "mp3": ("audio/mpeg", "mp3"),
    "wav": ("audio/wav", "wav"),
    "wav32": ("audio/wav", "wav"),
    "flac": ("audio/flac", "flac"),
    "opus": ("audio/ogg", "opus"),
    "aac": ("audio/aac", "aac"),
}


class MusicGenerationsView(_RateLimitHeadersMixin, APIView):
    """``POST /v1/music/generations`` — text-to-music (generate a song).

    The request is a simple JSON shape (``model``, ``prompt``, optional
    ``lyrics`` and generation controls). It routes only to ``music`` services
    (e.g. ACE-Step). ACE-Step's own API is async (submit a job, poll, download),
    but the agent runs that whole loop and hands us the finished audio in one
    reply — so this view looks just like TTS: forward, store the generated
    audio (public ``OUTPUT_AUDIO``), and return the raw bytes.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "inference"
    inference_type = "MUSIC"
    upstream_path = "/music/generations"

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        visibility, collection_name = pop_sharing_params(request)
        go_async = _pop_async(request)
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return Response(
                {"error": {"message": "`prompt` is required.", "type": "missing_prompt"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        lyrics = body.get("lyrics") if isinstance(body.get("lyrics"), str) else ""
        # Library metadata (music_tags.py): never forwarded upstream.
        from .music_tags import TagError, normalize_tags

        try:
            tags = normalize_tags(body.get("tags"))
        except TagError as e:
            return Response(
                {"error": {"message": str(e), "type": "invalid_tags"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        title = " ".join(str(body.get("title") or "").split())[:160]
        if len(prompt) + len(lyrics) > settings.TTS_MAX_INPUT_CHARS:
            return Response(
                {"error": {"message": "Prompt/lyrics too long.", "type": "request_too_large"}},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )

        model_name = body.get("model")
        provider_model = _find_provider_for_model(
            request.user, model_name, service_type="music"
        )
        if provider_model is None and go_async is False:
            # async:"auto" + known model whose provider is offline → queue it.
            from .capacity import offline_placeholder

            provider_model = offline_placeholder(request, model_name, "music")
            go_async = provider_model is not None
        if provider_model is None:
            return Response(
                {
                    "error": {
                        "message": f"No online music-generation provider serving model "
                        f"'{model_name}' for this user.",
                        "type": "no_provider",
                    }
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        provider = provider_model.provider
        served_name = provider_model.name
        canonical = _model_slug(provider_model)

        # --- coerce generation controls to safe ranges --------------------
        def _num(val, lo, hi, default):
            try:
                n = float(val)
            except (TypeError, ValueError):
                return default
            return max(lo, min(hi, n))

        audio_format = str(body.get("audio_format") or "mp3").lower()
        if audio_format not in _MUSIC_FORMATS:
            audio_format = "mp3"
        out_ct_fallback, ext = _MUSIC_FORMATS[audio_format]
        steps = int(_num(body.get("inference_steps"), 1, 200, 8))
        guidance = _num(body.get("guidance_scale"), 0, 30, 7.0)
        # "Randomize" means we draw the seed here, not the model server, so
        # the number is stored and the song can be made again.
        randomize = body.get("use_random_seed")
        randomize = True if randomize is None else bool(randomize)
        seed = pick_seed(None if randomize else body.get("seed"))
        randomize = False
        duration = body.get("audio_duration")
        duration = _num(duration, 5, 300, None) if duration is not None else None

        # ACE-Step's /release_task request shape. The agent forwards this body
        # verbatim, then polls and downloads the rendered audio.
        forward = {
            "model": served_name or canonical or model_name or "",
            "prompt": prompt,
            "lyrics": lyrics,
            "inference_steps": steps,
            "guidance_scale": guidance,
            "use_random_seed": randomize,
            "seed": seed,
            "audio_format": audio_format,
            "task_type": "text2music",
        }
        if duration is not None:
            forward["audio_duration"] = duration
        if isinstance(body.get("bpm"), (int, float)):
            forward["bpm"] = int(body["bpm"])
        if isinstance(body.get("key_scale"), str) and body["key_scale"].strip():
            forward["key_scale"] = body["key_scale"].strip()
        if isinstance(body.get("vocal_language"), str) and body["vocal_language"].strip():
            forward["vocal_language"] = body["vocal_language"].strip()

        stored_payload = {
            "model": canonical or model_name or "",
            "prompt": prompt,
            "lyrics": lyrics,
            # Kept with the payload so the queued path carries it too; it is
            # never forwarded upstream. Blank means "name it for me".
            "title": title,
            "tags": tags,
            "audio_duration": duration,
            "inference_steps": steps,
            "guidance_scale": guidance,
            "seed": seed,
            "use_random_seed": randomize,
            "audio_format": audio_format,
            # Stored so a retry / "reproduce in playground" is faithful.
            "bpm": forward.get("bpm"),
            "key_scale": forward.get("key_scale", ""),
        }
        if go_async:
            return _enqueue_async(
                request, self.inference_type, stored_payload,
                visibility, collection_name, model_name=canonical or model_name or "",
            )

        ir, _overflow = _admit_sync(
            request, provider_model, stored_payload=stored_payload, collection_name=collection_name,
            user=request.user,
            provider=provider,
            dispatch_meta=_dispatch_meta(provider_model),
            model_name=canonical or model_name or "",
            inference_type="MUSIC",
            payload=stored_payload,
            title=title,
            tags=tags,
            status="PROCESSING",
            visibility=visibility or "",
        )
        if _overflow is not None:
            return _overflow
        file_into_collection(request.user, ir, collection_name)

        endpoint = provider.tailnet_base_url.rstrip("/") + self.upstream_path
        started = time.monotonic()
        try:
            upstream = requests.post(
                endpoint, json=forward, timeout=UPSTREAM_TIMEOUT_SECONDS,
                verify=False, proxies=_tailnet_proxies(),
            )
        except requests.RequestException as e:
            ir.status = "REQUESTED"
            ir.results = {"error": str(e)}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            logger.error("Upstream music generation failed: %s", e)
            return Response(
                {"error": {"message": str(e), "type": "upstream_error"}},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if not upstream.ok:
            # Capture the agent's error text (it surfaces the ACE-Step failure
            # reason, e.g. a missing codec) so a failed run is diagnosable from
            # the request record, not just a bare status code.
            err_text = (upstream.text or "")[:1000]
            ir.status = "REQUESTED"
            ir.results = {"upstream_status": upstream.status_code, "error": err_text}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            return Response(
                upstream.json()
                if upstream.headers.get("content-type", "").startswith("application/json")
                else {"error": {"message": err_text, "type": "upstream_error"}},
                status=upstream.status_code,
            )

        audio = upstream.content
        out_ct = (upstream.headers.get("content-type") or out_ct_fallback).split(";", 1)[0]
        seconds = _wav_seconds(audio) or duration

        from django.core.files.base import ContentFile

        from .models import MediaAsset

        asset = None
        try:
            asset = MediaAsset(
                user=request.user, inference_request=ir, kind=MediaAsset.OUTPUT_AUDIO,
                content_type=out_ct, size_bytes=len(audio), duration_seconds=seconds,
            )
            asset.file.save(f"song.{ext}", ContentFile(audio), save=False)
            asset.save()
        except Exception as e:
            logger.warning("music output-audio store failed: %s", e)

        ir.status = "PROCESSED"
        ir.audio_seconds = seconds
        ir.results = {
            "audio_asset_id": asset.id if asset else None,
            "content_type": out_ct,
            "characters": len(prompt) + len(lyrics),
        }
        ir.latency_ms = int((time.monotonic() - started) * 1000)
        ir.save(
            update_fields=["status", "audio_seconds", "results", "latency_ms", "modified_on"]
        )
        Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())

        return media_response(request, ir, asset, audio, out_ct, f"song.{ext}")


def _decode_image_input(image):
    """Decode an inbound conditioning image (``data:`` URI or raw base64) to
    ``(bytes, content_type)``, or ``(None, None)`` when it's an http(s) URL or
    unparseable. Used to persist the first-frame image as an INPUT_IMAGE asset
    so an image-to-video run is replayable and unfurls with its source frame."""
    import base64

    if not isinstance(image, str) or not image.strip():
        return None, None
    s = image.strip()
    if s.startswith("http://") or s.startswith("https://"):
        return None, None  # a remote URL — nothing to store locally
    ct = "image/png"
    if s.startswith("data:"):
        header, _, b64 = s.partition(",")
        if ";base64" not in header or not b64:
            return None, None
        mime = header[5:].split(";", 1)[0].strip()
        if mime:
            ct = mime
        s = b64
    try:
        return base64.b64decode(s), ct
    except (ValueError, TypeError):
        return None, None


def _ltx_params(upstream) -> dict:
    """The resolved (snapped) generation params LTX returns in the
    ``X-LTX-Params`` response header, as a dict. Empty when absent/unparseable."""
    raw = upstream.headers.get("X-LTX-Params") or upstream.headers.get("x-ltx-params")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


# --- LTX-2.5 video inputs ---------------------------------------------------
# Beyond prompt + first-frame `image`, LTX-2.5 conditions on keyframe images at
# any frame, an audio track (audio-to-video), a source video (video-to-video via
# IC-LoRA, retake) and LoRAs. Every media input may be inline (data URI / base64
# / https URL) or a reference to an existing asset — `"asset:<public_id>"` or
# `{"asset": "<public_id>"}` — so a song from ACE-Step, a Dia voice, a FLUX
# image or an earlier video feeds straight in, and the output records it as
# provenance (`derived_from`). See docs/prd/23-ltx-2.5-video.md.
VIDEO_MODES = ("auto", "t2v", "i2v", "keyframes", "a2v", "v2v", "retake", "t2a", "v2a")
VIDEO_MAX_KEYFRAMES = 8
VIDEO_INPUT_MAX_BYTES = 80 * 1024 * 1024
_VIDEO_LORA_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


class _VideoInputError(ValueError):
    pass


def _sniff_media_type(raw: bytes, default: str) -> str:
    head = raw[:16]
    if head.startswith(b"\x89PNG"):
        return "image/png"
    if head.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if head[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        return "audio/wav"
    if head[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio/mpeg"
    if head.startswith(b"OggS"):
        return "audio/ogg"
    if head.startswith(b"fLaC"):
        return "audio/flac"
    if raw[4:8] == b"ftyp":
        return "audio/mp4" if raw[8:12] in (b"M4A ", b"M4B ") else "video/mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    return default


def _video_media(user, value, label, default_ct):
    """Resolve one media input to ``(forward_value, raw, content_type, source_asset)``.
    Asset references are read (visibility-checked) and inlined as a data URI;
    inline base64 is decoded so it can be stored; http(s) URLs pass through."""
    import base64

    from .models import MediaAsset

    ref = None
    if isinstance(value, dict):
        ref = value.get("asset") or value.get("asset_id")
    elif isinstance(value, str) and value.startswith("asset:"):
        ref = value[len("asset:"):]
    if ref:
        asset = MediaAsset.objects.filter(public_id=str(ref).strip()).first()
        if asset is None or not asset.is_visible_to(user):
            raise _VideoInputError(f"{label}: asset '{ref}' not found.")
        if asset.size_bytes and asset.size_bytes > VIDEO_INPUT_MAX_BYTES:
            raise _VideoInputError(f"{label}: asset is too large.")
        with asset.file.open("rb") as fh:
            raw = fh.read()
        ct = asset.content_type or _sniff_media_type(raw, default_ct)
        return f"data:{ct};base64,{base64.b64encode(raw).decode('ascii')}", raw, ct, asset
    if not isinstance(value, str) or not value.strip():
        raise _VideoInputError(f"{label}: expected a data URI, base64, URL or asset reference.")
    s = value.strip()
    if s.startswith(("http://", "https://")):
        return s, None, None, None
    raw, ct = _decode_image_input(s)
    if not raw:
        raise _VideoInputError(f"{label}: could not decode.")
    if len(raw) > VIDEO_INPUT_MAX_BYTES:
        raise _VideoInputError(f"{label}: too large.")
    ct = ct if s.startswith("data:") else _sniff_media_type(raw, default_ct)
    return f"data:{ct};base64,{base64.b64encode(raw).decode('ascii')}", raw, ct, None


def _video_extras(user, body):
    """Validate the LTX-2.5 extension fields. Returns ``(forward, payload,
    inputs)``: what to send upstream, what to persist (no base64), and the media
    inputs to store/link once the request row exists."""
    from .models import MediaAsset

    fwd, pay, inputs = {}, {}, []
    mode = body.get("mode")
    if mode not in (None, ""):
        if mode not in VIDEO_MODES:
            raise _VideoInputError(f"`mode` must be one of {', '.join(VIDEO_MODES)}.")
        fwd["mode"] = pay["mode"] = mode
    lora = body.get("lora")
    if lora not in (None, ""):
        if not isinstance(lora, str) or not _VIDEO_LORA_RE.match(lora):
            raise _VideoInputError("`lora` must be a LoRA slug like `day-to-night`.")
        fwd["lora"] = pay["lora"] = lora
    for key, lo, hi in (("lora_strength", 0.0, 2.0), ("video_strength", 0.0, 1.0),
                        ("retake_start", 0.0, 600.0), ("retake_end", 0.0, 600.0),
                        ("audio_start_time", 0.0, 3600.0)):
        if body.get(key) is not None:
            v = _clamp(body.get(key), lo, hi, None)
            if v is None:
                raise _VideoInputError(f"`{key}` must be a number.")
            fwd[key] = pay[key] = v
    if "retake_start" in fwd and "retake_end" in fwd and fwd["retake_end"] <= fwd["retake_start"]:
        raise _VideoInputError("`retake_end` must be after `retake_start`.")
    quality = body.get("quality")
    if quality not in (None, ""):
        if quality not in ("fast", "hq"):
            raise _VideoInputError("`quality` must be `fast` or `hq`.")
        fwd["quality"] = pay["quality"] = quality
    if body.get("auto_duration") is not None:
        fwd["auto_duration"] = pay["auto_duration"] = bool(body.get("auto_duration"))

    images = body.get("images")
    if images not in (None, []):
        if not isinstance(images, list) or len(images) > VIDEO_MAX_KEYFRAMES:
            raise _VideoInputError(f"`images` must be a list of at most {VIDEO_MAX_KEYFRAMES} keyframes.")
        out = []
        for i, c in enumerate(images):
            if not isinstance(c, dict) or "image" not in c:
                raise _VideoInputError(f"images[{i}] needs an `image`.")
            uri, raw, ct, src = _video_media(user, c["image"], f"images[{i}]", "image/png")
            entry, meta = {"image": uri}, {"index": i}
            if c.get("frame") is not None:
                frame = _clamp(c.get("frame"), 0, 2000, None)
                if frame is None:
                    raise _VideoInputError(f"images[{i}].frame must be a number.")
                entry["frame"] = meta["frame"] = int(frame)
            pos = c.get("position")
            if pos in ("first", "last"):
                entry["position"] = meta["position"] = pos
            elif pos is not None:
                v = _clamp(pos, 0.0, 1.0, None)
                if v is None:
                    raise _VideoInputError(f"images[{i}].position must be first, last or 0..1.")
                entry["position"] = meta["position"] = v
            entry["strength"] = meta["strength"] = _clamp(c.get("strength", 1.0), 0.0, 1.0, 1.0)
            out.append(entry)
            inputs.append({"role": "keyframe", "kind": MediaAsset.INPUT_IMAGE, "raw": raw, "ct": ct,
                           "source": src, "url": uri if raw is None else None, "meta": meta})
        fwd["images"] = out
    for key, kind, default_ct in (("audio", MediaAsset.INPUT_AUDIO, "audio/wav"),
                                  ("video", MediaAsset.INPUT_VIDEO, "video/mp4")):
        if body.get(key) not in (None, ""):
            uri, raw, ct, src = _video_media(user, body[key], f"`{key}`", default_ct)
            fwd[key] = uri
            inputs.append({"role": key, "kind": kind, "raw": raw, "ct": ct, "source": src,
                           "url": uri if raw is None else None, "meta": {}})
    return fwd, pay, inputs


def _store_video_inputs(user, ir, inputs):
    """Persist inline media inputs as INPUT_* assets on ``ir`` (referenced
    assets are linked, not copied). Returns ``(refs, assets)`` — the replayable
    payload refs and the assets the output derives from."""
    from django.core.files.base import ContentFile

    from .models import MediaAsset

    refs, assets = [], []
    for i, inp in enumerate(inputs):
        meta = {"role": inp["role"], **inp["meta"]}
        a = inp.get("source")
        if a is None and inp.get("raw"):
            try:
                ct = inp.get("ct") or "application/octet-stream"
                ext = (ct.rsplit("/", 1)[-1] or "bin").replace("mpeg", "mp3").replace("jpeg", "jpg")
                a = MediaAsset(user=user, inference_request=ir, kind=inp["kind"], content_type=ct,
                               size_bytes=len(inp["raw"]), metadata=meta)
                a.file.save(f"{inp['role']}-{i}.{ext}", ContentFile(inp["raw"]), save=False)
                a.save()
            except Exception as e:  # noqa: BLE001
                logger.warning("video input store failed: %s", e)
                a = None
        if a is not None:
            assets.append(a)
            refs.append({**meta, "asset": a.public_id})
        elif inp.get("url"):
            refs.append({**meta, "url": inp["url"]})
    return refs, assets


def _video_inputs_forward(ir, refs):
    """Rebuild the upstream media fields from stored payload refs (retry /
    async). Returns ``(forward_fields, assets)``."""
    import base64

    from .models import MediaAsset

    fwd, assets, images = {}, [], []
    for ref in refs or []:
        value = ref.get("url")
        if ref.get("asset"):
            a = MediaAsset.objects.filter(public_id=ref["asset"]).first()
            if a is None or not a.is_visible_to(ir.user):
                continue
            with a.file.open("rb") as fh:
                raw = fh.read()
            value = f"data:{a.content_type or 'application/octet-stream'};base64,{base64.b64encode(raw).decode('ascii')}"
            assets.append(a)
        if not value:
            continue
        if ref.get("role") == "keyframe":
            entry = {"image": value, "strength": ref.get("strength", 1.0)}
            for k in ("frame", "position"):
                if ref.get(k) is not None:
                    entry[k] = ref[k]
            images.append((ref.get("index", len(images)), entry))
        elif ref.get("role") in ("audio", "video"):
            fwd[ref["role"]] = value
    if images:
        fwd["images"] = [e for _, e in sorted(images, key=lambda t: t[0])]
    return fwd, assets


def _store_video_output(user, ir, upstream, seconds, resolved, sources):
    """Store the generated MP4 (or WAV for text-to-audio) and link provenance."""
    from django.core.files.base import ContentFile

    from .models import MediaAsset

    data = upstream.content
    out_ct = (upstream.headers.get("content-type") or "video/mp4").split(";", 1)[0]
    is_audio = out_ct.startswith("audio/")
    asset = MediaAsset(
        user=user, inference_request=ir,
        kind=MediaAsset.OUTPUT_AUDIO if is_audio else MediaAsset.OUTPUT_VIDEO,
        content_type=out_ct, size_bytes=len(data), duration_seconds=seconds,
        metadata={k: resolved[k] for k in ("width", "height", "fps", "num_frames", "mode", "lora")
                  if isinstance(resolved.get(k), (int, float, str))},
    )
    asset.file.save("audio.wav" if is_audio else "video.mp4", ContentFile(data), save=False)
    asset.save()
    asset.record_derivation(sources)
    return asset, data, out_ct


def _video_seconds(resolved, fallback):
    if isinstance(resolved.get("duration"), (int, float)):
        return float(resolved["duration"])
    r_frames, r_fps = resolved.get("num_frames"), resolved.get("fps")
    if isinstance(r_frames, (int, float)) and isinstance(r_fps, (int, float)) and r_fps:
        return round(r_frames / float(r_fps), 3)
    return fallback


class VideoGenerationsView(_RateLimitHeadersMixin, APIView):
    """``POST /v1/videos/generations`` — text/image-to-video (generate an MP4).

    A simple JSON shape (``model``, ``prompt``, optional first-frame ``image``
    and generation controls). It routes only to ``video`` services (e.g. LTX-2).
    Like music/TTS this is one-shot: forward, store the generated video (public
    ``OUTPUT_VIDEO``), persist the optional conditioning image (``INPUT_IMAGE``,
    used as the share/OG preview), and return the raw MP4 bytes.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "inference"
    inference_type = "VIDEO"
    upstream_path = "/videos/generations"

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        visibility, collection_name = pop_sharing_params(request)
        go_async = _pop_async(request)
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return Response(
                {"error": {"message": "`prompt` is required.", "type": "missing_prompt"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(prompt) > settings.IMAGE_MAX_PROMPT_CHARS:
            return Response(
                {"error": {"message": "Prompt too long.", "type": "request_too_large"}},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )

        model_name = body.get("model")
        provider_model = _find_provider_for_model(
            request.user, model_name, service_type="video"
        )
        if provider_model is None and go_async is False:
            # async:"auto" + known model whose provider is offline → queue it.
            from .capacity import offline_placeholder

            provider_model = offline_placeholder(request, model_name, "video")
            go_async = provider_model is not None
        if provider_model is None:
            return Response(
                {
                    "error": {
                        "message": f"No online video-generation provider serving model "
                        f"'{model_name}' for this user.",
                        "type": "no_provider",
                    }
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        provider = provider_model.provider
        served_name = provider_model.name
        canonical = _model_slug(provider_model)

        def _num(val, lo, hi, default):
            try:
                n = float(val)
            except (TypeError, ValueError):
                return default
            return max(lo, min(hi, n))

        def _int(val, lo, hi, default):
            v = _num(val, lo, hi, default)
            return int(v) if v is not None else None

        # --- generation controls, coerced to LTX's safe ranges -------------
        negative_prompt = body.get("negative_prompt")
        negative_prompt = negative_prompt.strip() if isinstance(negative_prompt, str) else ""
        image = body.get("image") if isinstance(body.get("image"), (str, dict)) else ""
        image_source = None
        if image and (isinstance(image, dict) or image.startswith("asset:")):
            try:
                image, _raw, _ct, image_source = _video_media(request.user, image, "`image`", "image/png")
            except _VideoInputError as e:
                return Response({"error": {"message": str(e), "type": "invalid_input"}},
                                status=status.HTTP_400_BAD_REQUEST)
        image_strength = _num(body.get("image_strength"), 0.0, 1.0, 1.0)
        try:
            extra_fwd, extra_pay, extra_inputs = _video_extras(request.user, body)
        except _VideoInputError as e:
            return Response({"error": {"message": str(e), "type": "invalid_input"}},
                            status=status.HTTP_400_BAD_REQUEST)
        duration = body.get("duration")
        duration = _num(duration, 1, 20, None) if duration is not None else None
        num_frames = (
            _int(body.get("num_frames"), 1, 1281, None)
            if body.get("num_frames") is not None
            else None
        )
        fps = _num(body.get("fps"), 1, 60, None) if body.get("fps") is not None else None
        width = _int(body.get("width"), 64, 1920, None) if body.get("width") is not None else None
        height = _int(body.get("height"), 64, 1920, None) if body.get("height") is not None else None
        steps = (
            _int(body.get("num_inference_steps"), 1, 100, None)
            if body.get("num_inference_steps") is not None
            else None
        )
        guidance = (
            _num(body.get("guidance_scale"), 0, 30, None)
            if body.get("guidance_scale") is not None
            else None
        )
        enhance_prompt = bool(body.get("enhance_prompt"))
        seed = pick_seed(None if body.get("use_random_seed") else body.get("seed"))

        # The LTX /generate request shape. The agent forwards this body verbatim
        # to the upstream server's POST /generate and streams the MP4 back.
        # Normalize smart punctuation — LTX-2 encodes the prompt as latin-1 and
        # 500s on non-breaking hyphens / curly quotes / em dashes.
        forward = {"prompt": _normalize_prompt_punct(prompt), "enhance_prompt": enhance_prompt}
        if served_name or canonical or model_name:
            forward["model"] = served_name or canonical or model_name
        if negative_prompt:
            forward["negative_prompt"] = _normalize_prompt_punct(negative_prompt)
        if image:
            forward["image"] = image
            forward["image_strength"] = image_strength
        if duration is not None:
            forward["duration"] = duration
        if num_frames is not None:
            forward["num_frames"] = num_frames
        if fps is not None:
            forward["fps"] = fps
        if width is not None:
            forward["width"] = width
        if height is not None:
            forward["height"] = height
        if steps is not None:
            forward["num_inference_steps"] = steps
        if guidance is not None:
            forward["guidance_scale"] = guidance
        if seed is not None:
            forward["seed"] = seed
        forward.update(extra_fwd)

        stored_payload = {
            # Stored so a retry / "reproduce in playground" is faithful. The
            # (potentially large) base64 image is NOT stored here — the
            # persisted INPUT_IMAGE asset is the source of truth for replay.
            "model": canonical or model_name or "",
            "prompt": prompt,
            "negative_prompt": negative_prompt,
            "has_image": bool(image),
            "image_strength": image_strength if image else None,
            "duration": duration,
            "num_frames": num_frames,
            "fps": fps,
            "width": width,
            "height": height,
            "num_inference_steps": steps,
            "guidance_scale": guidance,
            "enhance_prompt": enhance_prompt,
            "seed": seed,
            **extra_pay,
        }
        if image_source is not None:
            stored_payload["image_asset"] = image_source.public_id

        def _store_inputs(target):
            """Persist/link the LTX-2.5 media inputs and record them in the
            payload so retries and async jobs can replay them."""
            refs, assets = _store_video_inputs(request.user, target, extra_inputs)
            if image_source is not None:
                assets.append(image_source)
            if refs:
                target.payload = {**(target.payload or {}), "inputs": refs}
                target.save(update_fields=["payload", "modified_on"])
            return assets

        def _store_first_frame(target):
            """Persist the optional first-frame image (public, like outputs) so
            the image-to-video run is replayable and its share link unfurls."""
            if not image or image_source is not None:
                return
            from django.core.files.base import ContentFile

            from .models import MediaAsset

            raw_img, img_ct = _decode_image_input(image)
            if not raw_img:
                return
            try:
                src = MediaAsset(
                    user=request.user, inference_request=target,
                    kind=MediaAsset.INPUT_IMAGE,
                    content_type=img_ct or "image/png", size_bytes=len(raw_img),
                )
                ext = (img_ct or "image/png").rsplit("/", 1)[-1] or "png"
                src.file.save(f"first-frame.{ext}", ContentFile(raw_img), save=False)
                src.save()
            except Exception as e:
                logger.warning("video input-image store failed: %s", e)

        def _store_queued(target):
            """A sync call that overflowed into the queue keeps all its inputs."""
            _store_first_frame(target)
            _store_inputs(target)

        if go_async:
            from . import jobs as _jobs
            from .job_views import accepted

            if not _jobs.async_enabled():
                return Response(
                    {"error": {"message": "Async processing is not enabled.",
                               "type": "async_disabled"}},
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            job = _jobs.enqueue_job(
                request.user, self.inference_type, stored_payload,
                model_name=canonical or model_name or "",
                visibility=visibility or "", collection_name=collection_name,
                idempotency_key=request.headers.get("Idempotency-Key", "") or "",
            )
            _store_first_frame(job)  # so image-to-video can run from the queue
            _store_inputs(job)
            return accepted(job, getattr(request, "_ic_queued_reason", None) or "requested")

        ir, _overflow = _admit_sync(
            request, provider_model, stored_payload=stored_payload, collection_name=collection_name, on_queued=_store_queued,
            user=request.user,
            provider=provider,
            dispatch_meta=_dispatch_meta(provider_model),
            model_name=canonical or model_name or "",
            inference_type="VIDEO",
            payload=stored_payload,
            status="PROCESSING",
            visibility=visibility or "",
        )
        if _overflow is not None:
            return _overflow
        file_into_collection(request.user, ir, collection_name)
        _store_first_frame(ir)
        input_assets = _store_inputs(ir)

        endpoint = provider.tailnet_base_url.rstrip("/") + self.upstream_path
        started = time.monotonic()
        try:
            upstream = requests.post(
                endpoint, json=forward, timeout=settings.VIDEO_UPSTREAM_TIMEOUT_SECONDS,
                verify=False, proxies=_tailnet_proxies(),
            )
        except requests.RequestException as e:
            ir.status = "REQUESTED"
            ir.results = {"error": str(e)}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            logger.error("Upstream video generation failed: %s", e)
            return Response(
                {"error": {"message": str(e), "type": "upstream_error"}},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if not upstream.ok:
            err_text = (upstream.text or "")[:1000]
            ir.status = "REQUESTED"
            ir.results = {"upstream_status": upstream.status_code, "error": err_text}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            return Response(
                upstream.json()
                if upstream.headers.get("content-type", "").startswith("application/json")
                else {"error": {"message": err_text, "type": "upstream_error"}},
                status=upstream.status_code,
            )

        resolved = _ltx_params(upstream)
        # Duration: prefer what the server reports (probe / frames÷fps), falling
        # back to the requested duration.
        seconds = _video_seconds(resolved, duration)
        from .models import MediaAsset

        first_frames = list(MediaAsset.objects.filter(inference_request=ir, kind=MediaAsset.INPUT_IMAGE,
                                                      metadata__role__isnull=True))
        asset = None
        video, out_ct = upstream.content, (upstream.headers.get("content-type") or "video/mp4").split(";", 1)[0]
        try:
            asset, video, out_ct = _store_video_output(
                request.user, ir, upstream, seconds, resolved, [*input_assets, *first_frames])
        except Exception as e:
            logger.warning("video output store failed: %s", e)

        ir.status = "PROCESSED"
        ir.audio_seconds = seconds  # reused as the duration meter for video
        ir.results = {
            "video_asset_id": asset.id if asset else None,
            "content_type": out_ct,
            "duration": seconds,
            "params": resolved or None,
        }
        ir.latency_ms = int((time.monotonic() - started) * 1000)
        ir.save(
            update_fields=["status", "audio_seconds", "results", "latency_ms", "modified_on"]
        )
        Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())

        fname = "audio.wav" if out_ct.startswith("audio/") else "video.mp4"
        return media_response(request, ir, asset, video, out_ct, fname)


class AudioVoicesView(_RateLimitHeadersMixin, APIView):
    """``GET /v1/audio/voices?model=<id>`` — the voices a TTS model offers.

    An inference.club extension (not in OpenAI's API) that proxies the
    provider's Riva ``list_voices`` so the playground can populate a dropdown
    that matches what the NIM actually serves.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "models"

    def get(self, request):
        model_name = request.query_params.get("model")
        provider_model = _find_provider_for_model(
            request.user, model_name, service_type="tts"
        )
        if provider_model is None:
            return Response(
                {"error": {"message": "No text-to-speech model found.", "type": "no_provider"}},
                status=status.HTTP_404_NOT_FOUND,
            )
        endpoint = provider_model.provider.tailnet_base_url.rstrip("/") + "/audio/list_voices"
        try:
            upstream = requests.get(
                endpoint, params=_tts_model_params(provider_model), timeout=30,
                verify=False, proxies=_tailnet_proxies(),
            )
            upstream.raise_for_status()
            data = upstream.json()
        except (requests.RequestException, ValueError) as e:
            logger.warning("list_voices failed: %s", e)
            return Response(
                {"error": {"message": "Could not load voices.", "type": "upstream_error"}},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        return Response({"voices": _flatten_voices(data)})


class ImageGenerationsView(_ImageProxyBase):
    """``POST /v1/images/generations`` — OpenAI-compatible text-to-image."""

    upstream_path = "/images/generations"

    def post(self, request):
        body = request.data
        if not isinstance(body, dict):
            return Response(
                {"error": {"message": "JSON body required.", "type": "invalid_request"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Popped before `forward = dict(body)` below so the copy is clean.
        visibility, collection_name = pop_sharing_params(request)
        go_async = _pop_async(request)
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return Response(
                {"error": {"message": "`prompt` is required.", "type": "missing_prompt"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(prompt) > settings.IMAGE_MAX_PROMPT_CHARS:
            return Response(
                {"error": {"message": "Prompt too long.", "type": "request_too_large"}},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )

        model_name = body.get("model")
        provider_model = _find_provider_for_model(
            request.user, model_name, service_type="image"
        )
        if provider_model is None and go_async is False:
            # async:"auto" + known model whose provider is offline → queue it.
            from .capacity import offline_placeholder

            provider_model = offline_placeholder(request, model_name, "image")
            go_async = provider_model is not None
        if provider_model is None:
            return self._no_provider(model_name)

        provider = provider_model.provider
        served_name = provider_model.name
        canonical = _model_slug(provider_model)
        requested_format = body.get("response_format") or "url"

        n_in = body.get("n")
        if isinstance(n_in, int) and n_in > settings.IMAGE_MAX_N:
            n_in = settings.IMAGE_MAX_N
        extras = _image_extras_seeded(body, provider_model)
        stored_payload = {
            "model": canonical or model_name or "",
            "prompt": prompt,
            "n": n_in,
            "size": body.get("size"),
            "quality": body.get("quality"),
            "response_format": requested_format,
            **extras,
        }
        if go_async:
            return _enqueue_async(
                request, self.inference_type, stored_payload,
                visibility, collection_name, model_name=canonical or model_name or "",
            )

        # Forward a copy: force b64_json (the only thing the server returns and
        # what we need to store), rewrite the model id, clamp n. The model
        # knobs go out exactly as stored (coerced; unparseable ones dropped),
        # so a live call and a retry/replay send the same thing.
        forward = {k: v for k, v in body.items() if k not in IMAGE_EXTRA_PARAMS}
        forward.update(extras)
        forward["response_format"] = "b64_json"
        if served_name:
            forward["model"] = served_name
        if n_in is not None:
            forward["n"] = n_in

        ir, _overflow = _admit_sync(
            request, provider_model, stored_payload=stored_payload, collection_name=collection_name,
            user=request.user,
            provider=provider,
            dispatch_meta=_dispatch_meta(provider_model),
            model_name=canonical or model_name or "",
            inference_type="IMAGE",
            payload=stored_payload,
            status="PROCESSING",
            visibility=visibility or "",
        )
        if _overflow is not None:
            return _overflow
        file_into_collection(request.user, ir, collection_name)

        endpoint = provider.tailnet_base_url.rstrip("/") + self.upstream_path
        started = time.monotonic()
        try:
            upstream = requests.post(
                endpoint, json=forward, timeout=UPSTREAM_TIMEOUT_SECONDS,
                verify=False, proxies=_tailnet_proxies(),
            )
        except requests.RequestException as e:
            return self._forward_error(ir, started, e)
        return self._finalize(request, ir, upstream, started, requested_format)


class ImageEditsView(_ImageProxyBase):
    """``POST /v1/images/edits`` — edit one or more source images with a prompt
    (multipart: image + prompt, optional mask).

    Accepts a single ``image`` file (OpenAI's classic single-source edit) or
    several ``image[]`` files for multi-reference editing — FLUX.2 Klein fuses
    up to 8 reference images, Qwen-Image 2.1 up to 10. Both keys are merged
    and every source is stored (``INPUT_IMAGE``) so the edit stays replayable.
    The model-specific knobs in ``IMAGE_EXTRA_PARAMS`` (seed, steps,
    negative_prompt, guidance, background) are forwarded as form fields."""

    upstream_path = "/images/edits"

    # Qwen-Image 2.1 takes up to 10 references (FLUX.2 Klein 8); cap to keep
    # the multipart forward bounded regardless of what the client sends.
    MAX_INPUT_IMAGES = 10

    def post(self, request):
        # Merge the single-source (`image`) and multi-reference (`image[]`)
        # keys; order is preserved so the first reference stays primary.
        uploads = request.FILES.getlist("image") + request.FILES.getlist("image[]")
        if not uploads:
            return Response(
                {"error": {"message": "`image` file is required.", "type": "missing_file"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(uploads) > self.MAX_INPUT_IMAGES:
            return Response(
                {"error": {"message": f"At most {self.MAX_INPUT_IMAGES} images may be edited at once.",
                           "type": "too_many_images"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        for upload in uploads:
            if upload.size and upload.size > settings.IMAGE_MAX_UPLOAD_BYTES:
                return Response(
                    {"error": {"message": "Image too large.", "type": "file_too_large"}},
                    status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                )
            ctype = (upload.content_type or "").split(";", 1)[0].strip().lower()
            if ctype and ctype not in settings.IMAGE_ALLOWED_CONTENT_TYPES:
                return Response(
                    {"error": {"message": f"Unsupported image type: {ctype!r}.",
                               "type": "unsupported_media_type"}},
                    status=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                )
        prompt = request.data.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            return Response(
                {"error": {"message": "`prompt` is required.", "type": "missing_prompt"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        visibility, collection_name = pop_sharing_params(request)

        model_name = request.data.get("model")
        provider_model = _find_provider_for_model(
            request.user, model_name, service_type="image"
        )
        if provider_model is None:
            return self._no_provider(model_name)

        provider = provider_model.provider
        served_name = provider_model.name
        canonical = _model_slug(provider_model)
        requested_format = request.data.get("response_format") or "url"

        # Read every source up front (name, bytes, content-type) so we can both
        # store and forward each one.
        sources = []
        for upload in uploads:
            sources.append((
                getattr(upload, "name", "image.png") or "image.png",
                upload.read(),
                (upload.content_type or "").split(";", 1)[0].strip().lower(),
            ))
        mask = request.FILES.get("mask")
        mask_bytes = mask.read() if mask is not None else None

        extras = _image_extras_seeded(request.data, provider_model)
        ir, _overflow = _admit_sync(
            request, provider_model,
            user=request.user,
            provider=provider,
            dispatch_meta=_dispatch_meta(provider_model),
            model_name=canonical or model_name or "",
            inference_type="IMAGE",
            payload={
                "model": canonical or model_name or "",
                "prompt": prompt,
                "size": request.data.get("size"),
                "n": request.data.get("n"),
                "response_format": requested_format,
                "edit": True,
                "image_count": len(sources),
                **extras,
            },
            status="PROCESSING",
            visibility=visibility or "",
        )
        if _overflow is not None:
            return _overflow
        file_into_collection(request.user, ir, collection_name)

        # Store every source image (public, like outputs) so the edit — including
        # all references — stays replayable.
        from django.core.files.base import ContentFile

        from .models import MediaAsset

        for name, data, ctype in sources:
            try:
                src = MediaAsset(
                    user=request.user, inference_request=ir, kind=MediaAsset.INPUT_IMAGE,
                    content_type=ctype or "image/png", size_bytes=len(data),
                )
                src.file.save(name or "source.png", ContentFile(data), save=False)
                src.save()
            except Exception as e:  # storage hiccup shouldn't fail the edit
                logger.warning("input-image store failed: %s", e)

        # Build the multipart forward. A single source uses the classic `image`
        # field; multiple references go through `image[]` (a list of same-named
        # parts, which `requests` sends as repeated multipart fields).
        if len(sources) == 1:
            name, data, ctype = sources[0]
            files = [("image", (name, data, ctype or "application/octet-stream"))]
        else:
            files = [("image[]", (name, data, ctype or "application/octet-stream"))
                     for name, data, ctype in sources]
        if mask_bytes is not None:
            files.append(("mask", (getattr(mask, "name", "mask.png"), mask_bytes,
                                   (mask.content_type or "image/png"))))
        data_fields = [("prompt", prompt), ("response_format", "b64_json")]
        if served_name:
            data_fields.append(("model", served_name))
        for key in ("size", "n"):
            v = request.data.get(key)
            if v not in (None, ""):
                if key == "n":
                    try:
                        v = str(min(int(v), settings.IMAGE_MAX_N))
                    except (TypeError, ValueError):
                        continue
                data_fields.append((key, v))
        for key, v in extras.items():
            data_fields.append((key, str(v)))

        endpoint = provider.tailnet_base_url.rstrip("/") + self.upstream_path
        started = time.monotonic()
        try:
            upstream = requests.post(
                endpoint, files=files, data=data_fields,
                timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
            )
        except requests.RequestException as e:
            return self._forward_error(ir, started, e)
        return self._finalize(request, ir, upstream, started, requested_format)


# --- web scrape (URL → markdown) -------------------------------------------


class ScrapeView(_RateLimitHeadersMixin, APIView):
    """``POST /v1/scrape`` — fetch a URL and return clean markdown (Firecrawl).

    A "high-level" inference modality: the provider's scrape service crawls the
    page and uses an LLM under the hood for clean extraction. The agent returns
    the markdown, which we persist as an OUTPUT_DOC asset so workflows (the
    ``scrape`` node) can chain it into a dialog/summary step. Body: ``{"url":
    "...", "model": "firecrawl"}`` (+ optional ``async``). See PRD 12.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "inference"
    inference_type = "SCRAPE"

    def post(self, request):
        body = request.data
        if not isinstance(body, dict):
            return Response(
                {"error": {"message": "JSON body required.", "type": "invalid_request"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        visibility, collection_name = pop_sharing_params(request)
        go_async = _pop_async(request)
        url = body.get("url")
        if not isinstance(url, str) or not url.strip():
            return Response(
                {"error": {"message": "`url` is required.", "type": "missing_url"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        url = url.strip()

        model_name = body.get("model")
        provider_model = _find_provider_for_model(
            request.user, model_name, service_type="scrape"
        )
        if provider_model is None and go_async is False:
            # async:"auto" + known model whose provider is offline → queue it.
            from .capacity import offline_placeholder

            provider_model = offline_placeholder(request, model_name, "scrape")
            go_async = provider_model is not None
        if provider_model is None:
            return Response(
                {"error": {"message": (
                    f"No online web-scrape provider serving model "
                    f"'{model_name}' for this user."), "type": "no_provider"}},
                status=status.HTTP_404_NOT_FOUND,
            )

        provider = provider_model.provider
        canonical = _model_slug(provider_model)
        stored_payload = {"model": canonical or model_name or "", "url": url}

        if go_async:
            return _enqueue_async(
                request, self.inference_type, stored_payload,
                visibility, collection_name, model_name=canonical or model_name or "",
            )

        ir, _overflow = _admit_sync(
            request, provider_model, stored_payload=stored_payload, collection_name=collection_name,
            user=request.user, provider=provider,
            dispatch_meta=_dispatch_meta(provider_model),
            model_name=canonical or model_name or "",
            inference_type="SCRAPE", payload=stored_payload,
            status="PROCESSING", visibility=visibility or "",
        )
        if _overflow is not None:
            return _overflow
        file_into_collection(request.user, ir, collection_name)

        ok, err = _run_scrape(ir, provider, url, time.monotonic())
        if not ok:
            return Response(
                {"error": {"message": err or "scrape failed", "type": "upstream_error"}},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        r = ir.results or {}
        return Response(
            {
                "request_id": str(ir.id),
                "markdown": r.get("markdown", ""),
                "title": r.get("title", ""),
                "source_url": r.get("source_url", url),
                "doc_asset_id": r.get("doc_asset_id"),
                "chars": r.get("chars", 0),
            },
            status=status.HTTP_200_OK,
        )


# --- video compose (central FFmpeg render) ---------------------------------


class ComposeView(_RateLimitHeadersMixin, APIView):
    """``POST /v1/videos/compose`` — assemble a narrated slideshow MP4 from
    per-section image + audio assets (PRD 12 §5.5). Rendered centrally on the
    worker with FFmpeg — *not* on a provider cluster — so it always runs as an
    async job. Body: ``{"images": [asset_id…], "audio": [asset_id…]}`` (the
    workflow ``compose`` node passes the upstream steps' outputs, which carry
    the same asset ids). An optional ``captions`` list (strings or section
    dicts, aligned to the sections) is burned in over each clip, and an optional
    ``music`` asset is ducked under the narration as a music bed (V4). Returns
    the queued job (202)."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "inference"
    inference_type = "RENDER"

    def post(self, request):
        from . import workflows

        body = request.data
        if not isinstance(body, dict):
            return Response(
                {"error": {"message": "JSON body required.", "type": "invalid_request"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        visibility, collection_name = pop_sharing_params(request)
        _pop_async(request)  # compose is always async; strip the flag if present

        image_ids = workflows._extract_asset_ids(body.get("images"))
        audio_ids = workflows._extract_asset_ids(body.get("audio"))
        if not image_ids or not audio_ids:
            return Response(
                {"error": {"message": (
                    "`images` and `audio` must be non-empty lists of asset ids."),
                    "type": "invalid_request"}},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payload = {"images": image_ids, "audio": audio_ids}
        captions = body.get("captions")
        if isinstance(captions, list) and captions:
            payload["captions"] = captions
        music_ids = workflows._extract_asset_ids(body.get("music"))
        if music_ids:
            payload["music"] = music_ids
        return _enqueue_async(
            request, self.inference_type, payload, visibility, collection_name,
        )


# --- image-to-3D (mesh) ----------------------------------------------------

# Valid TRELLIS.2 render resolutions: 512 (fast) · 1024 · 1536 (sharpest).
MESH_RESOLUTIONS = {"512", "1024", "1536"}


def _coerce_mesh_options(raw):
    """Validate & whitelist the client's ``options`` JSON for a mesh request.

    Returns ``(options_dict, error_message)``. The error is a string when the
    options are malformed (the caller turns it into a 400), else None. Only the
    knobs we expose pass through; ``formats`` is always forced to GLB (our
    canonical artifact) and ``response_mode`` is left to the agent.
    """
    opts = {"formats": ["glb"]}
    if raw in (None, ""):
        return opts, None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None, "`options` was not valid JSON."
    if not isinstance(raw, dict):
        return None, "`options` must be a JSON object."

    if "resolution" in raw and raw["resolution"] is not None:
        res = str(raw["resolution"])
        if res not in MESH_RESOLUTIONS:
            return None, f"resolution must be one of {sorted(MESH_RESOLUTIONS)}."
        opts["resolution"] = res
    # Always a concrete seed (drawn here when randomized or left out), so the
    # stored options can rebuild the same mesh.
    seed_in = None
    if not raw.get("randomize_seed") and raw.get("seed") is not None:
        try:
            seed_in = int(raw["seed"])
        except (TypeError, ValueError):
            return None, "seed must be an integer."
    opts["seed"] = pick_seed(seed_in)
    if "texture_size" in raw and raw["texture_size"] is not None:
        try:
            ts = int(raw["texture_size"])
        except (TypeError, ValueError):
            return None, "texture_size must be an integer."
        if not (512 <= ts <= 4096):
            return None, "texture_size must be between 512 and 4096."
        opts["texture_size"] = ts
    return opts, None


def _parse_trellis_metadata(header_value):
    """Parse the ``X-Trellis-Metadata`` response header (seed, vertices, faces,
    timing). Returns a dict (possibly empty) — never raises."""
    if not header_value:
        return {}
    try:
        meta = json.loads(header_value)
    except (ValueError, TypeError):
        return {}
    return meta if isinstance(meta, dict) else {}


class Mesh3DGenerationsView(_RateLimitHeadersMixin, APIView):
    """``POST /v1/3d/generations`` — image-to-3D (multipart: ``image`` +
    optional ``options`` JSON string). Routes only to ``mesh`` services
    (e.g. TRELLIS.2): one image in, a textured GLB out.

    The agent speaks the same multipart shape upstream and returns the raw GLB
    bytes plus generation metadata in the ``X-Trellis-Metadata`` header. We
    store the GLB as an ``OUTPUT_MODEL`` asset (and the source as
    ``INPUT_IMAGE``), then hand the client a JSON manifest with the stored
    model URL — the dashboard loads that straight into a three.js viewer.
    """

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "inference"
    upstream_path = "/3d/generations"

    def _no_provider(self, model_name):
        return Response(
            {"error": {"message": (
                f"No online image-to-3D provider serving model '{model_name}' "
                "for this user. Run an agent with a service of type: mesh."),
                "type": "no_provider"}},
            status=status.HTTP_404_NOT_FOUND,
        )

    def post(self, request):
        upload = request.FILES.get("image")
        if upload is None:
            return Response(
                {"error": {"message": "`image` file is required.", "type": "missing_file"}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if upload.size and upload.size > settings.IMAGE_MAX_UPLOAD_BYTES:
            return Response(
                {"error": {"message": "Image too large.", "type": "file_too_large"}},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
        ctype = (upload.content_type or "").split(";", 1)[0].strip().lower()
        if ctype and ctype not in settings.IMAGE_ALLOWED_CONTENT_TYPES:
            return Response(
                {"error": {"message": f"Unsupported image type: {ctype!r}.",
                           "type": "unsupported_media_type"}},
                status=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            )

        visibility, collection_name = pop_sharing_params(request)
        options, opt_err = _coerce_mesh_options(request.data.get("options"))
        if opt_err is not None:
            return Response(
                {"error": {"message": opt_err, "type": "invalid_options"}},
                status=status.HTTP_400_BAD_REQUEST,
            )

        model_name = request.data.get("model")
        provider_model = _find_provider_for_model(
            request.user, model_name, service_type="mesh"
        )
        if provider_model is None:
            return self._no_provider(model_name)

        provider = provider_model.provider
        served_name = provider_model.name
        canonical = _model_slug(provider_model)
        image_bytes = upload.read()

        ir, _overflow = _admit_sync(
            request, provider_model,
            user=request.user,
            provider=provider,
            dispatch_meta=_dispatch_meta(provider_model),
            model_name=canonical or model_name or "",
            inference_type="MESH",
            payload={
                "model": canonical or model_name or "",
                "options": options,
                "source_filename": getattr(upload, "name", "input.png"),
            },
            status="PROCESSING",
            visibility=visibility or "",
        )
        if _overflow is not None:
            return _overflow
        file_into_collection(request.user, ir, collection_name)

        from django.core.files.base import ContentFile

        from .models import MediaAsset

        # Store the source image (public, like outputs) so every surface can
        # show "the image that became this model" and the run is replayable.
        try:
            src = MediaAsset(
                user=request.user, inference_request=ir, kind=MediaAsset.INPUT_IMAGE,
                content_type=ctype or "image/png", size_bytes=len(image_bytes),
            )
            src.file.save(getattr(upload, "name", "source.png") or "source.png",
                          ContentFile(image_bytes), save=False)
            src.save()
        except Exception as e:  # storage hiccup shouldn't fail the generation
            logger.warning("mesh input-image store failed: %s", e)

        files = {"image": (getattr(upload, "name", "image.png"), image_bytes,
                           ctype or "application/octet-stream")}
        data_fields = [("options", json.dumps(options))]
        if served_name:
            data_fields.append(("model", served_name))

        endpoint = provider.tailnet_base_url.rstrip("/") + self.upstream_path
        started = time.monotonic()
        try:
            upstream = requests.post(
                endpoint, files=files, data=data_fields,
                timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
            )
        except requests.RequestException as e:
            ir.status = "REQUESTED"
            ir.results = {"error": str(e)}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            logger.error("Upstream mesh request failed: %s", e)
            return Response(
                {"error": {"message": str(e), "type": "upstream_error"}},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if not upstream.ok:
            ir.status = "REQUESTED"
            ir.results = {"upstream_status": upstream.status_code}
            ir.latency_ms = int((time.monotonic() - started) * 1000)
            ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
            return Response(
                upstream.json()
                if upstream.headers.get("content-type", "").startswith("application/json")
                else {"error": upstream.text[:500]},
                status=upstream.status_code,
            )

        glb = upstream.content
        meta = _parse_trellis_metadata(upstream.headers.get("X-Trellis-Metadata"))
        out_ct = (upstream.headers.get("content-type") or "model/gltf-binary").split(";", 1)[0]

        asset = None
        try:
            asset = MediaAsset(
                user=request.user, inference_request=ir, kind=MediaAsset.OUTPUT_MODEL,
                content_type=out_ct or "model/gltf-binary", size_bytes=len(glb),
                metadata=meta,
            )
            asset.file.save("model.glb", ContentFile(glb), save=False)
            asset.save()
        except Exception as e:
            logger.warning("mesh output-model store failed: %s", e)

        ir.status = "PROCESSED"
        ir.results = {
            "model_asset_id": asset.id if asset else None,
            "content_type": out_ct,
            "metadata": meta,
            "options": options,
        }
        ir.latency_ms = int((time.monotonic() - started) * 1000)
        ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
        Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())

        model_url = _asset_url(request, asset) if asset else None
        return Response(
            {
                "created": int(timezone.now().timestamp()),
                "request_id": str(ir.id),
                "metadata": meta,
                "data": [{"url": model_url, "type": "model/gltf-binary"}],
            },
            status=status.HTTP_200_OK,
        )


# ===========================================================================
# Retry: re-run a FAILED inference request *in place*.
#
# A failed request keeps everything needed to run again: its `payload` (the
# original parameters) and, for file inputs (STT/MESH), the stored INPUT_AUDIO /
# INPUT_IMAGE asset. The runners below reconstruct each modality's upstream call
# from that and update the SAME InferenceRequest row, mirroring the forward +
# store logic of the corresponding /v1 view. The live inference views are left
# untouched; this path is purely additive.
# ===========================================================================

# inference_type → routing service_type (None = LLM, no restriction).
_RETRY_SERVICE_TYPE = {
    "LLM": None, "STT": "stt", "TTS": "tts",
    "IMAGE": "image", "MESH": "mesh", "MUSIC": "music", "VIDEO": "video",
    "SCRAPE": "scrape", "RENDER": "render", "ENHANCE": "audio-enhance",
    # VOICE (Dia) routes to a tts-typed voice-cloning service; the agent picks
    # the /v1/voice/generations path by endpoint, not by this service type.
    "VOICE": "tts", "TRIM": "trim",
}


def _retry_endpoint(provider, path: str) -> str:
    return provider.tailnet_base_url.rstrip("/") + path


def _retry_store_exc(ir, started, exc):
    ir.status = "REQUESTED"
    ir.results = {"error": str(exc)}
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
    logger.error("retry %s upstream failed: %s", ir.inference_type, exc)
    return False, str(exc)


def _retry_store_upstream_error(ir, started, upstream):
    """Persist a non-2xx upstream reply (its text carries the real reason, e.g.
    a provider-side error) so the failed retry is diagnosable."""
    try:
        if upstream.headers.get("content-type", "").startswith("application/json"):
            txt = json.dumps(upstream.json())[:1000]
        else:
            txt = (upstream.text or "")[:1000]
    except Exception:
        txt = (getattr(upstream, "text", "") or "")[:1000]
    ir.status = "REQUESTED"
    ir.results = {"upstream_status": upstream.status_code, "error": txt}
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
    return False, txt or f"Upstream returned HTTP {upstream.status_code}"


def _store_output_doc(user, ir, markdown, *, title="", source_url=""):
    """Persist scraped markdown as an OUTPUT_DOC MediaAsset (PRD 12). The page
    title + source url live in ``metadata``. Returns the asset, or None."""
    from django.core.files.base import ContentFile

    from .models import MediaAsset  # noqa: F811

    raw = (markdown or "").encode("utf-8")
    asset = MediaAsset(
        user=user, inference_request=ir, kind=MediaAsset.OUTPUT_DOC,
        content_type="text/markdown; charset=utf-8", size_bytes=len(raw),
        metadata={"title": title or "", "source_url": source_url or ""},
    )
    asset.file.save("document.md", ContentFile(raw), save=False)
    asset.save()
    return asset


def _run_scrape(ir, provider, url, started):
    """Forward a scrape to the provider agent's ``/scrape``, store the returned
    markdown as an OUTPUT_DOC asset, and finalize ``ir``. The agent replies with
    the extracted markdown as text/markdown plus X-Scrape-Title /
    X-Scrape-Source-Url headers (it tolerates a Firecrawl-shaped JSON too).
    Shared by ScrapeView (sync) and ``_rerun_scrape`` (async/retry). Returns
    ``(ok, error)``."""
    try:
        upstream = requests.post(
            _retry_endpoint(provider, "/scrape"), json={"url": url},
            timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
        )
    except requests.RequestException as e:
        return _retry_store_exc(ir, started, e)
    if not upstream.ok:
        return _retry_store_upstream_error(ir, started, upstream)

    ctype = (upstream.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            j = upstream.json()
            d = (j.get("data") or {}) if isinstance(j, dict) else {}
            meta = d.get("metadata") or {}
            markdown = d.get("markdown") or ""
            title = meta.get("title") or ""
            source_url = meta.get("sourceURL") or url
        except ValueError:
            markdown, title, source_url = upstream.text or "", "", url
    else:
        markdown = upstream.text or ""
        title = upstream.headers.get("X-Scrape-Title") or ""
        source_url = upstream.headers.get("X-Scrape-Source-Url") or url

    asset = None
    try:
        asset = _store_output_doc(ir.user, ir, markdown, title=title, source_url=source_url)
    except Exception as e:
        logger.warning("scrape: doc store failed: %s", e)

    ir.status = "PROCESSED"
    ir.results = {
        "markdown": markdown,
        "doc_asset_id": asset.id if asset else None,
        "title": title,
        "source_url": source_url,
        "chars": len(markdown),
    }
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
    Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())
    return True, None


def _rerun_scrape(ir, provider_model):
    url = (ir.payload or {}).get("url") or ""
    if not url:
        return _retry_simple_fail(ir, "No URL stored for this scrape request.")
    return _run_scrape(ir, provider_model.provider, url, time.monotonic())


def _rerun_render(ir, provider_model):
    """RENDER (compose) runner — central FFmpeg, no provider. ``provider_model``
    is None (the dispatcher claims RENDER jobs centrally; see jobs.CENTRAL_TYPES)."""
    from . import render

    return render.run_render_job(ir)


def _rerun_trim(ir, provider_model):
    """TRIM (narration silence/pause trim) runner — central FFmpeg, no provider
    (claimed centrally; see jobs.CENTRAL_TYPES)."""
    from . import narration

    return narration.run_trim_job(ir)


def _retry_read_input_asset(ir, kind):
    """Bytes + content-type of the request's stored input asset of ``kind``
    (INPUT_AUDIO / INPUT_IMAGE), or (None, None) if it wasn't kept."""
    from .models import MediaAsset  # noqa: F811

    a = ir.assets.filter(kind=kind).order_by("created_on").first()
    if a is None or not a.file:
        return None, None
    try:
        with a.file.open("rb") as f:
            return f.read(), (a.content_type or "")
    except Exception as e:
        logger.warning("retry: reading input asset failed: %s", e)
        return None, None


def _retry_save_output_audio(ir, audio, out_ct, ext, seconds):
    from django.core.files.base import ContentFile

    from .models import MediaAsset  # noqa: F811

    asset = None
    try:
        asset = MediaAsset(
            user=ir.user, inference_request=ir, kind=MediaAsset.OUTPUT_AUDIO,
            content_type=out_ct, size_bytes=len(audio), duration_seconds=seconds,
        )
        asset.file.save(f"output.{ext}", ContentFile(audio), save=False)
        asset.save()
    except Exception as e:
        logger.warning("retry: output-audio store failed: %s", e)
    return asset


def _inline_stored_images(body, user):
    """Turn stored image parts back into something a model server can read.

    A stored chat payload keeps images as ``{"type": "image_url", "image_url":
    {"url": "/api/inference/assets/<id>/"}, "asset_id": "<id>"}`` (see
    ``_slim_payload_for_storage``): no base64 in the database, but also not a
    URL the model server can fetch. Replays (retries, async jobs such as the
    Endless "look" step) read each referenced asset and send it inline again,
    and drop the ``asset_id`` key vLLM would reject. Changes ``body`` in place
    (its ``messages`` list is replaced, the stored payload is untouched)."""
    import base64

    from .models import MediaAsset  # noqa: F811

    msgs = body.get("messages")
    if not isinstance(msgs, list):
        return
    out = []
    for m in msgs:
        content = m.get("content") if isinstance(m, dict) else None
        if not isinstance(content, list) or not any(
            isinstance(p, dict) and "asset_id" in p for p in content
        ):
            out.append(m)
            continue
        parts = []
        for p in content:
            if isinstance(p, dict) and "asset_id" in p:
                aid = p.get("asset_id")
                p = {k: v for k, v in p.items() if k != "asset_id"}
                if p.get("type") == "image_url" and aid:
                    a = MediaAsset.objects.filter(public_id=aid).first()
                    if a is not None and a.file and a.is_visible_to(user):
                        with a.file.open("rb") as fh:
                            raw = base64.b64encode(fh.read()).decode("ascii")
                        p = {"type": "image_url",
                             "image_url": {"url": f"data:{a.content_type or 'image/png'};base64,{raw}"}}
            parts.append(p)
        out.append({**m, "content": parts})
    body["messages"] = out


def _rerun_llm(ir, provider_model):
    provider = provider_model.provider
    body = dict(ir.payload or {})
    body["model"] = provider_model.name or body.get("model") or ir.model_name
    body["stream"] = False  # retries are always buffered
    _inline_stored_images(body, ir.user)
    path = "/chat/completions" if "messages" in body else "/completions"
    started = time.monotonic()
    try:
        upstream = requests.post(
            _retry_endpoint(provider, path), json=body,
            timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
        )
    except requests.RequestException as e:
        return _retry_store_exc(ir, started, e)
    if not upstream.ok:
        return _retry_store_upstream_error(ir, started, upstream)
    try:
        data = upstream.json()
    except ValueError:
        data = {"raw": upstream.text}
    ir.status = "PROCESSED"
    ir.results = data
    ir.prompt_tokens, ir.completion_tokens, ir.total_tokens = _usage_tokens(data)
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=[
        "status", "results", "prompt_tokens", "completion_tokens",
        "total_tokens", "latency_ms", "modified_on",
    ])
    Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())
    return True, None


def _rerun_stt(ir, provider_model):
    from .models import MediaAsset  # noqa: F811

    provider = provider_model.provider
    audio, ctype = _retry_read_input_asset(ir, MediaAsset.INPUT_AUDIO)
    if audio is None:
        return _retry_simple_fail(
            ir, "The original audio wasn't stored, so this transcription can't be retried."
        )
    p = ir.payload or {}
    caps = _model_caps(provider_model)
    supports_ts = "timestamps" in (caps.get("supported_features") or [])
    requested_format = p.get("response_format") or "json"
    fmt = requested_format
    if fmt == "verbose_json" and not supports_ts:
        fmt = "json"
    data_fields = [("model", provider_model.name or p.get("model") or ir.model_name),
                   ("response_format", fmt)]
    if p.get("language"):
        data_fields.append(("language", p["language"]))
    if p.get("prompt"):
        data_fields.append(("prompt", p["prompt"]))
    started = time.monotonic()
    try:
        upstream = requests.post(
            _retry_endpoint(provider, "/audio/transcriptions"),
            files={"file": (p.get("filename") or "audio", audio, ctype or "application/octet-stream")},
            data=data_fields,
            timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
        )
    except requests.RequestException as e:
        return _retry_store_exc(ir, started, e)
    if not upstream.ok:
        return _retry_store_upstream_error(ir, started, upstream)
    try:
        payload = upstream.json()
    except ValueError:
        payload = {"text": upstream.text}
    ir.status = "PROCESSED"
    ir.results = payload
    ir.audio_seconds = _audio_seconds(payload)
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=["status", "results", "audio_seconds", "latency_ms", "modified_on"])
    Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())
    return True, None


def _rerun_tts(ir, provider_model):
    provider = provider_model.provider
    p = ir.payload or {}
    text = p.get("input") or ""
    voice = p.get("voice") or settings.TTS_DEFAULT_VOICE
    language = p.get("language") or settings.TTS_DEFAULT_LANGUAGE
    requested_format = p.get("response_format") or "wav"
    encoding, content_type, ext = _riva_encoding(requested_format)
    fields = {
        "text": (None, text),
        "language": (None, language),
        "voice": (None, voice),
        "sample_rate_hz": (None, str(settings.TTS_DEFAULT_SAMPLE_RATE)),
        "encoding": (None, encoding),
    }
    started = time.monotonic()
    try:
        upstream = requests.post(
            _retry_endpoint(provider, "/audio/synthesize"), files=fields,
            params=_tts_model_params(provider_model), timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
        )
    except requests.RequestException as e:
        return _retry_store_exc(ir, started, e)
    if not upstream.ok:
        return _retry_store_upstream_error(ir, started, upstream)
    audio = upstream.content
    out_ct = upstream.headers.get("content-type") or content_type
    seconds = _wav_seconds(audio)
    asset = _retry_save_output_audio(ir, audio, out_ct, ext, seconds)
    ir.status = "PROCESSED"
    ir.audio_seconds = seconds
    ir.results = {"audio_asset_id": asset.id if asset else None,
                  "content_type": out_ct, "voice": voice, "characters": len(text)}
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=["status", "audio_seconds", "results", "latency_ms", "modified_on"])
    Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())
    return True, None


def _rerun_voice(ir, provider_model):
    """VOICE (Dia) async runner — used by the workflow ``voice`` step. Forwards
    the stored script + Dia sampling controls (notably a fixed ``seed``, so the
    generated voice is identical across every section) to the agent's
    ``/voice/generations`` → Dia, and stores the result as OUTPUT_AUDIO.

    Sample-free generation (no cloning): the workflow narrates the [S1]/[S2]
    dialogue directly, and consistency comes from the shared seed rather than a
    reference clip. (Voice-sample cloning stays on the synchronous
    VoiceGenerationsView, which needs uploaded blobs.)"""
    provider = provider_model.provider
    p = ir.payload or {}
    text = p.get("input") or p.get("text") or ""
    if not str(text).strip():
        return _retry_simple_fail(ir, "No input script stored for this voice request.")
    # End the script with a dangling speaker tag so Dia knows where the sequence
    # stops — markedly improves audio quality for single- and multi-speaker.
    text = _append_dia_end_tag(str(text))

    def _f(key, default):
        v = p.get(key)
        return str(v if v is not None else default)

    fields = {
        "text": (None, str(text)),
        "max_new_tokens": (None, _f("max_new_tokens", 3072)),
        "cfg_scale": (None, _f("cfg_scale", 3.0)),
        "temperature": (None, _f("temperature", 1.8)),
        "top_p": (None, _f("top_p", 0.95)),
        "cfg_filter_top_k": (None, _f("cfg_filter_top_k", 45)),
        "speed_factor": (None, _f("speed_factor", 1.0)),
        # A real (non-negative) seed makes Dia's voice reproducible; the workflow
        # passes the SAME seed to every section so all narration shares a voice.
        "seed": (None, str(pick_seed(p.get("seed")))),
    }
    endpoint = provider.tailnet_base_url.rstrip("/") + "/voice/generations"
    started = time.monotonic()
    # Serialize on the voice device so the Studio and workflow paths never hit
    # the single-threaded server at the same time (one model per device).
    from .locks import device_lock, provider_device_key
    try:
        with device_lock(provider_device_key(provider_model), ttl=UPSTREAM_TIMEOUT_SECONDS + 60):
            upstream = requests.post(
                endpoint, files=fields, timeout=UPSTREAM_TIMEOUT_SECONDS,
                verify=False, proxies=_tailnet_proxies(),
            )
    except requests.RequestException as e:
        return _retry_store_exc(ir, started, e)
    if not upstream.ok:
        return _retry_store_upstream_error(ir, started, upstream)

    audio = upstream.content
    out_ct = (upstream.headers.get("content-type") or "audio/wav").split(";", 1)[0]
    try:
        seconds = float(upstream.headers.get("x-duration-seconds") or 0) or _wav_seconds(audio)
    except (TypeError, ValueError):
        seconds = _wav_seconds(audio)
    used_seed = upstream.headers.get("x-seed")
    asset = _retry_save_output_audio(ir, audio, out_ct, "wav", seconds)
    ir.status = "PROCESSED"
    ir.audio_seconds = seconds
    ir.results = {
        "audio_asset_id": asset.id if asset else None,
        "content_type": out_ct, "seed": used_seed, "characters": len(str(text)),
    }
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=["status", "audio_seconds", "results", "latency_ms", "modified_on"])
    Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())
    return True, None


def _rerun_enhance(ir, provider_model):
    """ENHANCE (StudioVoice clean) async runner — used by the workflow ``clean``
    step. Reads the upstream audio (the voice step's OUTPUT_AUDIO, referenced by
    ``audio_asset_id``, or a stored INPUT_AUDIO for a retried sync request),
    forwards it to the agent's ``/audio/enhance`` (NVIDIA Maxine Studio Voice),
    and stores the cleaned result as a new OUTPUT_AUDIO — the original is left
    untouched, so cleaned-vs-original stays separable."""
    from .models import MediaAsset  # noqa: F811

    provider = provider_model.provider
    p = ir.payload or {}
    audio, ctype = None, None
    aid = p.get("audio_asset_id") or p.get("input_asset_id")
    if aid:
        a = MediaAsset.objects.filter(id=aid, user=ir.user).first()
        if a is not None and a.file:
            try:
                with a.file.open("rb") as f:
                    audio = f.read()
                ctype = a.content_type or ""
            except Exception as e:
                logger.warning("enhance: reading source asset %s failed: %s", aid, e)
    if audio is None:
        audio, ctype = _retry_read_input_asset(ir, MediaAsset.INPUT_AUDIO)
    if audio is None:
        return _retry_simple_fail(ir, "The audio to clean wasn't available.")

    requested_format = p.get("response_format") or "wav"
    _, content_type, ext = _riva_encoding(requested_format)
    served = provider_model.name or p.get("model") or ir.model_name
    data_fields = [("model", served or ""), ("response_format", requested_format)]
    started = time.monotonic()
    try:
        upstream = requests.post(
            _retry_endpoint(provider, "/audio/enhance"),
            files={"file": (p.get("filename") or "audio.wav", audio, ctype or "application/octet-stream")},
            data=data_fields, timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
        )
    except requests.RequestException as e:
        return _retry_store_exc(ir, started, e)
    if not upstream.ok:
        return _retry_store_upstream_error(ir, started, upstream)

    out = upstream.content
    out_ct = upstream.headers.get("content-type") or content_type
    seconds = _wav_seconds(out)
    asset = _retry_save_output_audio(ir, out, out_ct, ext, seconds)
    ir.status = "PROCESSED"
    ir.audio_seconds = seconds
    ir.results = {
        "audio_asset_id": asset.id if asset else None,
        "content_type": out_ct, "source_asset_id": aid,
    }
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=["status", "audio_seconds", "results", "latency_ms", "modified_on"])
    Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())
    return True, None


def _rerun_image(ir, provider_model):
    provider = provider_model.provider
    p = ir.payload or {}
    if p.get("edit"):
        return _rerun_image_edit(ir, provider_model)
    forward = {
        "model": provider_model.name or p.get("model") or ir.model_name,
        "prompt": p.get("prompt") or "",
        "response_format": "b64_json",
    }
    if p.get("n") is not None:
        forward["n"] = p["n"]
    if p.get("size"):
        forward["size"] = p["size"]
    if p.get("quality"):
        forward["quality"] = p["quality"]
    forward.update(_image_extras(p))
    started = time.monotonic()
    try:
        upstream = requests.post(
            _retry_endpoint(provider, "/images/generations"), json=forward,
            timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
        )
    except requests.RequestException as e:
        return _retry_store_exc(ir, started, e)
    if not upstream.ok:
        return _retry_store_upstream_error(ir, started, upstream)
    return _rerun_image_store(ir, provider, upstream, started)


def _rerun_image_edit(ir, provider_model):
    """Replay an image edit from its stored sources: every INPUT_IMAGE on the
    request, oldest first (the first stays the primary image), sent as
    multipart like ``ImageEditsView``. This is what lets an async job (Endless
    frame refreshes and reference-guided cuts) or a retry run an edit."""
    from .models import MediaAsset  # noqa: F811

    provider = provider_model.provider
    p = ir.payload or {}
    sources = []
    for a in ir.assets.filter(kind=MediaAsset.INPUT_IMAGE).order_by("created_on", "id"):
        try:
            with a.file.open("rb") as fh:
                sources.append((a.file.name.rsplit("/", 1)[-1] or "image.png", fh.read(),
                                a.content_type or "image/png"))
        except Exception as e:
            logger.warning("retry: reading edit source failed: %s", e)
    if not sources:
        return _retry_simple_fail(
            ir, "The source image(s) for this edit weren't stored, so it can't be run again."
        )
    sources = sources[:ImageEditsView.MAX_INPUT_IMAGES]
    field = "image" if len(sources) == 1 else "image[]"
    files = [(field, (name, data, ctype)) for name, data, ctype in sources]
    data_fields = [("prompt", p.get("prompt") or ""), ("response_format", "b64_json"),
                   ("model", provider_model.name or p.get("model") or ir.model_name)]
    for key in ("size", "n"):
        if p.get(key) not in (None, ""):
            data_fields.append((key, str(p[key])))
    for key, v in _image_extras(p).items():
        data_fields.append((key, str(v)))
    started = time.monotonic()
    try:
        upstream = requests.post(
            _retry_endpoint(provider, "/images/edits"), files=files, data=data_fields,
            timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
        )
    except requests.RequestException as e:
        return _retry_store_exc(ir, started, e)
    if not upstream.ok:
        return _retry_store_upstream_error(ir, started, upstream)
    return _rerun_image_store(ir, provider, upstream, started)


def _rerun_image_store(ir, provider, upstream, started):
    """Store a replayed image request's outputs and finalize the row."""
    p = ir.payload or {}
    try:
        payload = upstream.json()
    except ValueError:
        payload = {}
    data = payload.get("data") if isinstance(payload, dict) else None
    asset_ids, metas = [], []
    for i, item in enumerate(data or []):
        if not isinstance(item, dict):
            continue
        b64 = item.get("b64_json")
        meta = _image_output_meta(item, p.get("prompt") or "")
        asset = _store_output_image(ir.user, ir, b64, i, meta) if b64 else None
        if asset is not None:
            asset_ids.append(asset.id)
            metas.append(meta)
    ir.status = "PROCESSED"
    ir.image_count = len(asset_ids)
    ir.results = {
        "created": payload.get("created") if isinstance(payload, dict) else None,
        "image_asset_ids": asset_ids, "count": len(asset_ids),
    }
    if meta := _image_results_meta(metas):
        ir.results["metadata"] = meta
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=["status", "image_count", "results", "latency_ms", "modified_on"])
    Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())
    return True, None


def _rerun_mesh(ir, provider_model):
    from django.core.files.base import ContentFile

    from .models import MediaAsset  # noqa: F811

    provider = provider_model.provider
    image, ctype = _retry_read_input_asset(ir, MediaAsset.INPUT_IMAGE)
    if image is None:
        return _retry_simple_fail(
            ir, "The original image wasn't stored, so this 3D generation can't be retried."
        )
    p = ir.payload or {}
    options = p.get("options") or {}
    files = {"image": (p.get("source_filename") or "image.png", image, ctype or "application/octet-stream")}
    data_fields = [("options", json.dumps(options))]
    if provider_model.name:
        data_fields.append(("model", provider_model.name))
    started = time.monotonic()
    try:
        upstream = requests.post(
            _retry_endpoint(provider, "/3d/generations"), files=files, data=data_fields,
            timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
        )
    except requests.RequestException as e:
        return _retry_store_exc(ir, started, e)
    if not upstream.ok:
        return _retry_store_upstream_error(ir, started, upstream)
    glb = upstream.content
    meta = _parse_trellis_metadata(upstream.headers.get("X-Trellis-Metadata"))
    out_ct = (upstream.headers.get("content-type") or "model/gltf-binary").split(";", 1)[0]
    asset = None
    try:
        asset = MediaAsset(
            user=ir.user, inference_request=ir, kind=MediaAsset.OUTPUT_MODEL,
            content_type=out_ct or "model/gltf-binary", size_bytes=len(glb), metadata=meta,
        )
        asset.file.save("model.glb", ContentFile(glb), save=False)
        asset.save()
    except Exception as e:
        logger.warning("retry: mesh output store failed: %s", e)
    ir.status = "PROCESSED"
    ir.results = {"model_asset_id": asset.id if asset else None,
                  "content_type": out_ct, "metadata": meta, "options": options}
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=["status", "results", "latency_ms", "modified_on"])
    Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())
    return True, None


def _rerun_music(ir, provider_model):
    provider = provider_model.provider
    p = ir.payload or {}
    audio_format = str(p.get("audio_format") or "mp3").lower()
    out_ct_fallback, ext = _MUSIC_FORMATS.get(audio_format, _MUSIC_FORMATS["mp3"])
    # Rows queued before seeds were always concrete carry -1: settle one now
    # and keep it, so the finished song records the seed that made it.
    seed = pick_seed(None if p.get("use_random_seed") else p.get("seed"))
    if seed != p.get("seed") or p.get("use_random_seed"):
        ir.payload = {**p, "seed": seed, "use_random_seed": False}
        ir.save(update_fields=["payload", "modified_on"])
    forward = {
        "model": provider_model.name or p.get("model") or ir.model_name,
        "prompt": p.get("prompt") or "",
        "lyrics": p.get("lyrics") or "",
        "inference_steps": p.get("inference_steps") or 8,
        "guidance_scale": p.get("guidance_scale") if p.get("guidance_scale") is not None else 7.0,
        "use_random_seed": False,
        "seed": seed,
        "audio_format": audio_format,
        "task_type": "text2music",
    }
    duration = p.get("audio_duration")
    if duration is not None:
        forward["audio_duration"] = duration
    if isinstance(p.get("bpm"), (int, float)):
        forward["bpm"] = int(p["bpm"])
    if isinstance(p.get("key_scale"), str) and p["key_scale"].strip():
        forward["key_scale"] = p["key_scale"].strip()
    started = time.monotonic()
    try:
        upstream = requests.post(
            _retry_endpoint(provider, "/music/generations"), json=forward,
            timeout=UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
        )
    except requests.RequestException as e:
        return _retry_store_exc(ir, started, e)
    if not upstream.ok:
        return _retry_store_upstream_error(ir, started, upstream)
    audio = upstream.content
    out_ct = (upstream.headers.get("content-type") or out_ct_fallback).split(";", 1)[0]
    seconds = _wav_seconds(audio) or duration
    asset = _retry_save_output_audio(ir, audio, out_ct, ext, seconds)
    ir.status = "PROCESSED"
    ir.audio_seconds = seconds
    ir.results = {"audio_asset_id": asset.id if asset else None,
                  "content_type": out_ct, "characters": len(forward["prompt"]) + len(forward["lyrics"])}
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=["status", "audio_seconds", "results", "latency_ms", "modified_on"])
    Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())
    return True, None


# LLMs (e.g. Nemotron) often emit "smart" punctuation — non-breaking hyphen
# (U+2011), en/em dashes, curly quotes, ellipsis, non-breaking spaces. The LTX-2
# video server encodes the prompt as latin-1 and 500s on any of these. Map them
# to ASCII before forwarding. Only punctuation is touched, so genuine non-latin
# text (e.g. CJK) is preserved — though a latin-1 upstream would still need its
# own UTF-8 fix to accept that.
_PROMPT_PUNCT = {
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-",
    "―": "-", "‘": "'", "’": "'", "‚": "'", "′": "'",
    "“": '"', "”": '"', "„": '"', "″": '"',
    "…": "...", " ": " ", " ": " ", " ": " ",
}
_PROMPT_PUNCT_RE = re.compile("|".join(map(re.escape, _PROMPT_PUNCT)))


def _normalize_prompt_punct(text):
    """Replace LLM smart-punctuation with ASCII so a latin-1 upstream (LTX-2)
    doesn't choke. No-op for non-strings."""
    if not isinstance(text, str):
        return text
    return _PROMPT_PUNCT_RE.sub(lambda m: _PROMPT_PUNCT[m.group()], text)


def _rerun_video(ir, provider_model):
    import base64

    from django.core.files.base import ContentFile

    from .models import MediaAsset  # noqa: F811

    provider = provider_model.provider
    p = ir.payload or {}
    forward = {
        "model": provider_model.name or p.get("model") or ir.model_name,
        "prompt": _normalize_prompt_punct(p.get("prompt") or ""),
        "enhance_prompt": bool(p.get("enhance_prompt")),
    }
    if p.get("negative_prompt"):
        forward["negative_prompt"] = _normalize_prompt_punct(p["negative_prompt"])
    if p.get("has_image") and not p.get("image_asset"):
        image, ctype = _retry_read_input_asset(ir, MediaAsset.INPUT_IMAGE)
        if image is None:
            return _retry_simple_fail(
                ir, "The original first-frame image wasn't stored, so this video can't be retried."
            )
        forward["image"] = f"data:{ctype or 'image/png'};base64,{base64.b64encode(image).decode('ascii')}"
        if p.get("image_strength") is not None:
            forward["image_strength"] = p["image_strength"]
    for key in ("duration", "num_frames", "fps", "width", "height",
                "num_inference_steps", "guidance_scale", "seed",
                "mode", "lora", "lora_strength", "video_strength", "retake_start",
                "retake_end", "audio_start_time", "quality", "auto_duration"):
        if p.get(key) is not None:
            forward[key] = p[key]
    media_fwd, input_assets = _video_inputs_forward(ir, p.get("inputs"))
    forward.update(media_fwd)
    if p.get("image_asset") and "image" not in forward:
        src = MediaAsset.objects.filter(public_id=p["image_asset"]).first()
        if src is not None and src.is_visible_to(ir.user):
            with src.file.open("rb") as fh:
                forward["image"] = f"data:{src.content_type or 'image/png'};base64,{base64.b64encode(fh.read()).decode('ascii')}"
            if p.get("image_strength") is not None:
                forward["image_strength"] = p["image_strength"]
            input_assets.append(src)
    started = time.monotonic()
    try:
        upstream = requests.post(
            _retry_endpoint(provider, "/videos/generations"), json=forward,
            timeout=settings.VIDEO_UPSTREAM_TIMEOUT_SECONDS, verify=False, proxies=_tailnet_proxies(),
        )
    except requests.RequestException as e:
        return _retry_store_exc(ir, started, e)
    if not upstream.ok:
        return _retry_store_upstream_error(ir, started, upstream)
    resolved = _ltx_params(upstream)
    seconds = _video_seconds(resolved, p.get("duration"))
    first_frames = list(MediaAsset.objects.filter(inference_request=ir, kind=MediaAsset.INPUT_IMAGE,
                                                  metadata__role__isnull=True))
    out_ct = (upstream.headers.get("content-type") or "video/mp4").split(";", 1)[0]
    asset = None
    try:
        asset, _data, out_ct = _store_video_output(
            ir.user, ir, upstream, seconds, resolved, [*input_assets, *first_frames])
    except Exception as e:
        logger.warning("retry: video output store failed: %s", e)
        asset = None
    if asset is None:
        # Don't report success with no video — that silently breaks any
        # downstream step (e.g. compose) and masks storage bugs.
        return _retry_simple_fail(ir, "Generated video could not be stored.")
    ir.status = "PROCESSED"
    ir.audio_seconds = seconds
    ir.results = {"video_asset_id": asset.id if asset else None,
                  "content_type": out_ct, "duration": seconds, "params": resolved or None}
    ir.latency_ms = int((time.monotonic() - started) * 1000)
    ir.save(update_fields=["status", "audio_seconds", "results", "latency_ms", "modified_on"])
    Provider.objects.filter(id=provider.id).update(last_seen_at=timezone.now())
    return True, None


def _retry_simple_fail(ir, message):
    ir.status = "REQUESTED"
    ir.results = {"error": message}
    ir.save(update_fields=["status", "results", "modified_on"])
    return False, message


_RETRY_RUNNERS = {
    "LLM": _rerun_llm, "STT": _rerun_stt, "TTS": _rerun_tts,
    "IMAGE": _rerun_image, "MESH": _rerun_mesh, "MUSIC": _rerun_music,
    "VIDEO": _rerun_video, "SCRAPE": _rerun_scrape, "RENDER": _rerun_render,
    "VOICE": _rerun_voice, "ENHANCE": _rerun_enhance, "TRIM": _rerun_trim,
}


AT_CAPACITY = "at_capacity"  # sentinel error from rerun_inference_request


def rerun_inference_request(ir):
    """Re-run a failed InferenceRequest in place. Resolves a current provider,
    resets the row to PROCESSING (dropping any stale OUTPUT_* assets but keeping
    INPUT_* ones), then dispatches to the modality runner. Returns (ok, error)."""
    from .models import MediaAsset  # noqa: F811

    itype = ir.inference_type
    if itype not in _RETRY_RUNNERS:
        return False, f"Retry isn't supported for {itype} requests."

    model_name = ir.model_name or (ir.payload or {}).get("model")
    provider_model = _find_provider_for_model(
        ir.user, model_name, service_type=_RETRY_SERVICE_TYPE[itype]
    )
    if provider_model is None:
        return _retry_simple_fail(
            ir, f"No online provider is serving '{model_name}' right now."
        )

    # Take a slot on the device first (shared budget with sync + async), so a
    # burst of retries can't overload a single-slot GPU.
    from .capacity import claim_existing

    if not claim_existing(ir, provider_model):
        return False, AT_CAPACITY
    from .capacity import end_lease

    try:
        return _rerun_claimed(ir, itype, provider_model)
    finally:
        end_lease(ir)


def _rerun_claimed(ir, itype, provider_model):
    from .models import MediaAsset  # noqa: F811

    # Clear stale outputs; keep stored inputs (needed to re-run STT/MESH).
    ir.assets.filter(kind__in=[
        MediaAsset.OUTPUT_AUDIO, MediaAsset.OUTPUT_IMAGE, MediaAsset.OUTPUT_MODEL,
        MediaAsset.OUTPUT_VIDEO,
    ]).delete()
    ir.provider = provider_model.provider
    ir.status = "PROCESSING"
    ir.results = None
    ir.latency_ms = None
    ir.ttft_ms = None
    ir.prompt_tokens = ir.completion_tokens = ir.total_tokens = None
    ir.audio_seconds = None
    ir.image_count = None
    ir.save(update_fields=[
        "provider", "status", "results", "latency_ms", "ttft_ms",
        "prompt_tokens", "completion_tokens", "total_tokens",
        "audio_seconds", "image_count", "modified_on",
    ])
    return _RETRY_RUNNERS[itype](ir, provider_model)


class RetryInferenceRequestView(_RateLimitHeadersMixin, APIView):
    """``POST /api/inference/requests/<id>/retry/`` — re-run a FAILED request in
    place (owner only). Synchronous, like the original endpoints."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "inference"

    def post(self, request, id):
        from .models import InferenceRequest

        ir = InferenceRequest.objects.filter(id=id).first()
        if ir is None:
            return Response(
                {"error": {"message": "No such inference request.", "type": "not_found"}},
                status=status.HTTP_404_NOT_FOUND,
            )
        if ir.user_id != request.user.id:
            return Response(
                {"error": {"message": "You can only retry your own requests.", "type": "forbidden"}},
                status=status.HTTP_403_FORBIDDEN,
            )
        if ir.status == "PROCESSING":
            return Response(
                {"error": {"message": "This request is still running.", "type": "conflict"}},
                status=status.HTTP_409_CONFLICT,
            )
        if ir.status == "PROCESSED":
            return Response(
                {"error": {"message": "This request already succeeded.", "type": "conflict"}},
                status=status.HTTP_409_CONFLICT,
            )

        ok, err = rerun_inference_request(ir)
        if not ok and err == AT_CAPACITY:
            from .capacity import at_capacity_response

            return at_capacity_response(ir.model_name or "")
        if not ok:
            return Response(
                {"error": {"message": err or "Retry failed.", "type": "upstream_error"},
                 "id": ir.id, "status": ir.status},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        return Response({"id": ir.id, "status": ir.status}, status=status.HTTP_200_OK)


class CapacityView(_RateLimitHeadersMixin, APIView):
    """``GET /v1/capacity`` — live per-service load for everything the caller
    can route to: in-flight requests vs ``max_concurrent`` (and the shared GPU
    resource group, if any), plus queued jobs. Lets an agent decide whether to
    fire now, queue (``async: "auto"``) or wait — instead of discovering a busy
    GPU by hitting it."""

    permission_classes = [IsAuthenticated]
    throttle_classes = [AccountTypeScopedRateThrottle]
    throttle_scope = "models"

    def get(self, request):
        from .capacity import snapshot_for_user

        rows = snapshot_for_user(request.user)
        st = request.query_params.get("service_type")
        if st:
            rows = [r for r in rows if r["service_type"] == st]
        return Response({"object": "list", "data": rows})
