import re

from django.conf import settings
from django.db.models import Sum
from rest_framework import serializers

from .models import (
    ACCESS_RESTRICTED,
    ChatThread,
    Collection,
    ContentReport,
    Host,
    InferenceRequest,
    MediaAsset,
    Provider,
    ProviderModel,
    ProviderService,
    ServiceManifest,
    VISIBILITY_VALUES,
    VoiceSample,
)

# Some reasoning models embed their thinking inline as <think>…</think> in the
# content rather than in a separate field; this lets us pull it out as a
# fallback. (The current Nemotron/vLLM setup uses a separate `reasoning`
# delta field, handled in openai_views._assemble_streamed_results.)
_THINK_RE = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)


class AgentRegisterSerializer(serializers.Serializer):
    """Body of POST /api/inference/agent/register/.

    The agent says "here's the friendly name and the hostname I'd like to
    advertise"; the server picks a canonical hostname (per-provider) and
    returns a Tailscale auth key so the agent can join the tailnet.
    """

    name = serializers.CharField(max_length=128, required=False, allow_blank=True)
    tailnet_hostname = serializers.CharField(max_length=255, required=False, allow_blank=True)
    agent_port = serializers.IntegerField(
        required=False, default=443, min_value=1, max_value=65535
    )


class ProviderModelSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProviderModel
        fields = ["id", "name", "context_window", "is_active"]


def _parsed_with_service_meta(manifest, *, include_ids: bool):
    """The manifest's parsed structure with each service enriched from its
    ProviderService row: ``logo_url`` (the operator-uploaded brand mark, when
    set) and — for owner views only — ``service_id`` so the dashboard can
    target the logo-upload endpoint. Returns a copy; never mutates the stored
    JSONField."""
    import copy

    parsed = manifest.parsed
    if not isinstance(parsed, dict):
        return parsed
    meta_by_name: dict[str, tuple[int, str | None]] = {}
    for svc in manifest.provider.services.all():
        logo_url = svc.logo.url if svc.logo else None
        if logo_url or include_ids:
            meta_by_name[svc.name] = (svc.id, logo_url)
    if not meta_by_name:
        return parsed
    out = copy.deepcopy(parsed)
    for host in out.get("hosts") or []:
        if not isinstance(host, dict):
            continue
        for s in host.get("services") or []:
            if not isinstance(s, dict):
                continue
            meta = meta_by_name.get(s.get("name"))
            if not meta:
                continue
            sid, logo_url = meta
            if logo_url:
                s["logo_url"] = logo_url
            if include_ids:
                s["service_id"] = sid
    return out


class PublicServiceManifestSerializer(serializers.ModelSerializer):
    """Public-facing manifest view — exposes the parsed structure but not
    the raw YAML (which may contain notes the operator wouldn't want
    on a public profile)."""

    parsed = serializers.SerializerMethodField()

    class Meta:
        model = ServiceManifest
        fields = [
            "schema_version",
            "parsed",
            "uploaded_at",
            "is_valid",
        ]

    def get_parsed(self, obj):
        return _parsed_with_service_meta(obj, include_ids=False)


class ServiceManifestSerializer(serializers.ModelSerializer):
    """Owner-facing manifest view — includes raw YAML and validation errors
    so the dashboard can show the operator exactly what they uploaded and
    what (if anything) the server rejected."""

    parsed = serializers.SerializerMethodField()

    class Meta:
        model = ServiceManifest
        fields = [
            "schema_version",
            "raw_yaml",
            "parsed",
            "uploaded_at",
            "is_valid",
            "validation_errors",
        ]

    def get_parsed(self, obj):
        return _parsed_with_service_meta(obj, include_ids=True)


class AccessPolicyValidationMixin:
    """Shared validation for the ``access_policy`` + ``allowed_github_users``
    pair used at every gating level — cluster (Provider), node (Host) and
    service (ProviderService). Normalizes the allowlist and clears it whenever
    the policy isn't RESTRICTED."""

    def validate_allowed_github_users(self, value):
        if not isinstance(value, list):
            raise serializers.ValidationError("Must be a list of GitHub usernames.")
        cleaned, seen = [], set()
        for entry in value:
            if not isinstance(entry, str):
                raise serializers.ValidationError("Each username must be a string.")
            handle = entry.strip().lstrip("@")
            key = handle.lower()
            if handle and key not in seen:
                seen.add(key)
                cleaned.append(handle)
        return cleaned

    def validate(self, attrs):
        # Only RESTRICTED keeps an allowlist.
        policy = attrs.get("access_policy", getattr(self.instance, "access_policy", None))
        if policy != ACCESS_RESTRICTED:
            attrs["allowed_github_users"] = []
        return attrs


class ProviderSerializer(serializers.ModelSerializer):
    # Only active models — inactive rows are kept for history (e.g. a model
    # removed from the manifest) but must not show in the dashboard / profile.
    models = serializers.SerializerMethodField()
    is_online = serializers.BooleanField(read_only=True)
    manifest = ServiceManifestSerializer(read_only=True)

    def get_models(self, obj):
        # Filter in Python to reuse the prefetched `models` and avoid an extra
        # query per provider.
        active = [m for m in obj.models.all() if m.is_active]
        return ProviderModelSerializer(active, many=True).data

    class Meta:
        model = Provider
        fields = [
            "id",
            "name",
            "tailnet_hostname",
            "agent_port",
            "is_active",
            "is_online",
            "accepting_requests",
            "access_policy",
            "allowed_github_users",
            "registered_at",
            "last_seen_at",
            "models",
            "manifest",
            "created_on",
        ]


class ProviderUpdateSerializer(AccessPolicyValidationMixin, serializers.ModelSerializer):
    """Owner-editable provider settings: the pause/kill switch and the
    cluster-level access policy."""

    class Meta:
        model = Provider
        fields = [
            "id",
            "name",
            "accepting_requests",
            "access_policy",
            "allowed_github_users",
        ]
        read_only_fields = ["id", "name"]


class PublicProviderSerializer(ProviderSerializer):
    """Network-wide listing. Adds ``github_login`` (the user's GitHub
    handle, since signup is GitHub-only) and ``owner`` (preferred display
    name — github_login when present, otherwise the email local-part as a
    safety net).

    Overrides ``manifest`` with the public-facing serializer so we don't
    leak the raw YAML or validation errors to other users on the
    network-wide listing or the public profile.
    """

    owner = serializers.SerializerMethodField()
    github_login = serializers.SerializerMethodField()
    manifest = PublicServiceManifestSerializer(read_only=True)

    class Meta(ProviderSerializer.Meta):
        fields = ProviderSerializer.Meta.fields + ["owner", "github_login"]

    def _github_social(self, obj):
        # social_django registers a reverse manager named ``social_auth`` on
        # the user. Iterate manually so prefetch_related kicks in.
        for sa in obj.user.social_auth.all():
            if sa.provider == "github":
                return sa
        return None

    def get_github_login(self, obj) -> str | None:
        sa = self._github_social(obj)
        if not sa:
            return None
        return (sa.extra_data or {}).get("login") or None

    def get_owner(self, obj) -> str:
        login = self.get_github_login(obj)
        if login:
            return login
        email = getattr(obj.user, "email", "") or ""
        return email.split("@", 1)[0]


# --- helpers shared by the inference-request serializers -----------------
#
# Normalize the heterogeneous OpenAI request/response shapes (chat vs legacy
# completions, string vs multimodal content, buffered vs streamed) into a few
# simple structures the dashboard can render uniformly.


def _stringify_content(content) -> str:
    """Flatten a message ``content`` (string, or list of multimodal parts)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict):
                if isinstance(p.get("text"), str):
                    parts.append(p["text"])
                elif p.get("type") not in ("image_url", "video_url", "input_audio"):
                    # Media parts are rendered separately (see _message_media);
                    # only mark genuinely-unknown part types in the text.
                    parts.append(f"[{p.get('type', 'part')}]")
        return "\n".join(parts)
    return ""


_MEDIA_KIND_BY_TYPE = {
    "image_url": "image",
    "video_url": "video",
    "input_audio": "audio",
}


def _message_media(content, request) -> list[dict]:
    """Renderable media for a message's multimodal ``content`` — resolves a
    stored asset ref (``asset_id``, written by the proxy when it slims inline
    base64; PRD 17 §6) to its gated URL, and passes through any plain
    (non-base64) image/video URL. Base64 parts with no asset ref aren't
    renderable (legacy requests stored before the slimming existed)."""
    if not isinstance(content, list):
        return []
    out = []
    for p in content:
        if not isinstance(p, dict):
            continue
        kind = _MEDIA_KIND_BY_TYPE.get(p.get("type"))
        if not kind:
            continue
        aid = p.get("asset_id")
        url = None
        if aid:
            path = f"/api/inference/assets/{aid}/"
            url = request.build_absolute_uri(path) if request is not None else path
        else:
            holder = p.get(p.get("type"))
            u = holder.get("url") if isinstance(holder, dict) else None
            if isinstance(u, str) and u and not u.startswith("data:"):
                url = request.build_absolute_uri(u) if (request is not None and u.startswith("/")) else u
        if url:
            out.append({"kind": kind, "url": url})
    return out


def _extract_messages(payload, request=None) -> list[dict]:
    """Return the request as a list of ``{role, content, media}`` messages.

    Handles chat (``messages``) and legacy completions (``prompt``). ``media``
    is the renderable attachment list (empty for text-only turns)."""
    if not isinstance(payload, dict):
        return []
    msgs = payload.get("messages")
    if isinstance(msgs, list):
        out = []
        for m in msgs:
            if isinstance(m, dict):
                out.append(
                    {
                        "role": m.get("role", ""),
                        "content": _stringify_content(m.get("content")),
                        "media": _message_media(m.get("content"), request),
                    }
                )
        return out
    prompt = payload.get("prompt")
    if isinstance(prompt, str):
        return [{"role": "user", "content": prompt, "media": []}]
    return []


def _response_choice_text(results) -> str:
    """Raw assistant text from a buffered or streamed result (may still
    contain inline <think> tags for models that embed reasoning that way)."""
    if not isinstance(results, dict):
        return ""
    choices = results.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        c0 = choices[0]
        msg = c0.get("message")
        if isinstance(msg, dict) and isinstance(msg.get("content"), str):
            return msg["content"]
        if isinstance(c0.get("text"), str):
            return c0["text"]
    # Speech-to-text responses are a flat {"text": "..."} (no choices), as are
    # some other non-chat endpoints.
    if isinstance(results.get("text"), str):
        return results["text"]
    if isinstance(results.get("content"), str):  # defensive fallback
        return results["content"]
    return ""


def _extract_response_text(results) -> str:
    """The assistant's final answer, with any inline <think> block removed so
    the visible response isn't polluted by reasoning."""
    text = _response_choice_text(results)
    return _THINK_RE.sub("", text).strip() if text else text


def _extract_reasoning(results) -> str:
    """The reasoning/thinking trace, if the model produced one.

    Checks the dedicated ``reasoning`` / ``reasoning_content`` field (on the
    message or top-level), then falls back to an inline <think>…</think> block.
    """
    if not isinstance(results, dict):
        return ""
    choices = results.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        msg = choices[0].get("message")
        if isinstance(msg, dict):
            for k in ("reasoning", "reasoning_content"):
                v = msg.get(k)
                if isinstance(v, str) and v.strip():
                    return v
    for k in ("reasoning", "reasoning_content"):
        v = results.get(k)
        if isinstance(v, str) and v.strip():
            return v
    m = _THINK_RE.search(_response_choice_text(results))
    return m.group(1).strip() if m else ""


def _extract_usage(results):
    if isinstance(results, dict) and isinstance(results.get("usage"), dict):
        u = results["usage"]
        return {
            "prompt_tokens": u.get("prompt_tokens"),
            "completion_tokens": u.get("completion_tokens"),
            "total_tokens": u.get("total_tokens"),
        }
    return None


def _is_streamed(obj) -> bool:
    if isinstance(obj.results, dict) and obj.results.get("streamed"):
        return True
    return bool(isinstance(obj.payload, dict) and obj.payload.get("stream"))


def _truncate(text: str, limit: int = 280) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _effect_summary(obj):
    """For EFFECT requests: the preset, the active stage types and coarse
    waveforms of original and result, so list cards can draw the A/B player
    without the full payload/results."""
    if obj.inference_type != "EFFECT":
        return None
    payload = obj.payload if isinstance(obj.payload, dict) else {}
    eff = (obj.results or {}).get("effect", {}) if isinstance(obj.results, dict) else {}

    def coarse(peaks, n=120):
        if not peaks:
            return []
        step = len(peaks) / n
        return [max(peaks[int(i * step): max(int((i + 1) * step), int(i * step) + 1)]) for i in range(n)]

    return {
        "preset": payload.get("preset"),
        "chain": [{"type": st.get("type"), "params": {}, "bypass": False}
                  for st in payload.get("chain") or [] if not st.get("bypass")],
        "peaks_in": coarse(eff.get("peaks_in")),
        "peaks_out": coarse(eff.get("peaks_out")),
    }


def _input_audio_url(obj, request) -> str | None:
    """The owner-gated URL to replay this request's stored input audio (STT),
    or None. Only exposed to the request's owner since the asset route is
    owner-only."""
    # An audio effect's original is half of what it shows (before/after), so
    # it is served to whoever may see the request; the asset route enforces
    # the same rule (MediaAsset.is_visible_to follows the request).
    if obj.inference_type != "EFFECT":
        if request is None or not request.user.is_authenticated:
            return None
        if obj.user_id != request.user.id:
            return None
    asset = next(
        (a for a in obj.assets.all() if a.kind == "INPUT_AUDIO"),
        None,
    )
    if asset is None:
        return None
    return asset_url(asset, request)


def asset_url(asset, request) -> str | None:
    """Browser-facing URL for one asset.

    **World-public** media that physically lives in the public bucket is linked
    **directly** at its bucket/CDN URL. That keeps it to a single cross-origin
    hop (page origin → storage.googleapis.com), so the CORS ``Origin`` survives
    and CORS-mode loads work: the music visualizer reads the audio through a
    Web Audio ``AnalyserNode`` (``crossOrigin`` <audio>) and ``<model-viewer>``
    fetches the GLB. Routing those through the gated app route instead produces a
    *second* origin hop (page → api.<domain> → bucket); the Fetch spec then
    resets ``Origin`` to ``null`` on the final hop, the bucket omits
    ``Access-Control-Allow-Origin``, and the browser blocks the load. The gated
    route would 302 to this very URL anyway (``serve_media_asset``), so emitting
    it directly exposes nothing that wasn't already world-readable.

    Everything else keeps the **owner-gated app route** keyed by the opaque
    ``public_id`` (docs/prd/17-user-uploaded-media.md §4.3): every byte then
    passes the audience check in ``MediaAssetView``, which streams non-public
    media so a SECRET request's bytes never get a raw, world-reachable storage
    URL."""
    if request is None:
        return None
    if (
        settings.MEDIA_DIRECT_PUBLIC_URLS
        and asset.kind in MediaAsset.PUBLIC_KINDS
        and asset.is_world_public
    ):
        try:
            return asset.file.url
        except Exception:
            pass  # fall back to the gated route if the bucket URL can't be built
    ref = asset.public_id or asset.id
    return request.build_absolute_uri(f"/api/inference/assets/{ref}/")


def _asset_urls(obj, request, kind: str) -> list[str]:
    """Browser-facing URLs for this request's assets of ``kind`` (e.g.
    OUTPUT_IMAGE). Output kinds are public, so no owner gate."""
    out = []
    for a in obj.assets.all():
        if a.kind == kind:
            # Prime the FK cache: these assets all belong to `obj`, so this
            # spares asset_url's is_world_public check a per-asset query.
            a.inference_request = obj
            url = asset_url(a, request)
            if url:
                out.append(url)
    return out


def _cover_image_url(obj, request) -> str | None:
    """Absolute URL to the square cover art linked via ``cover_request``
    (a request's track art or a collection's playlist art), or None."""
    if obj.cover_request_id is None:
        return None
    urls = _asset_urls(obj.cover_request, request, "OUTPUT_IMAGE")
    return urls[0] if urls else None


def _model_url(obj, request) -> str | None:
    """Absolute URL to this request's generated 3D model (the GLB), or None.
    OUTPUT_MODEL assets are public, like generated images."""
    urls = _asset_urls(obj, request, "OUTPUT_MODEL")
    return urls[0] if urls else None


def _mesh_meta(obj) -> dict | None:
    """The image-to-3D generation stats (seed, vertices, faces, timing) for a
    MESH request, mirrored from the upstream ``X-Trellis-Metadata``. None for
    other request types or when no metadata was captured."""
    if obj.inference_type != "MESH" or not isinstance(obj.results, dict):
        return None
    meta = obj.results.get("metadata")
    return meta if isinstance(meta, dict) and meta else None


def _image_meta(obj) -> dict | None:
    """Per-image generation metadata for an IMAGE request — the provider's
    ``revised_prompt`` (e.g. FLUX 3 Klein's upsampled caption), ``upsampled``
    and ``seed`` — flattened from the first image, plus ``images`` (one entry
    per output, ordered like ``image_urls``) when there are several. None for
    other request types or when the provider reported nothing."""
    if obj.inference_type != "IMAGE" or not isinstance(obj.results, dict):
        return None
    meta = obj.results.get("metadata")
    images = meta.get("images") if isinstance(meta, dict) else None
    if not isinstance(images, list) or not any(isinstance(m, dict) and m for m in images):
        return None
    out = dict(images[0]) if isinstance(images[0], dict) else {}
    if len(images) > 1:
        out["images"] = images
    return out


def _video_url(obj, request) -> str | None:
    """Absolute URL to this request's generated video (the MP4), or None.
    OUTPUT_VIDEO assets are public, like generated images. Covers both
    generated video (VIDEO) and composed slideshows (RENDER, PRD 12)."""
    if obj.inference_type not in ("VIDEO", "RENDER"):
        return None
    urls = _asset_urls(obj, request, "OUTPUT_VIDEO")
    return urls[0] if urls else None


class MediaAssetDetailSerializer(serializers.ModelSerializer):
    """JSON view of one media asset + its provenance (PRD 12 §5.1), served at
    ``GET /v1/assets/<id>``. ``url`` is the browser-facing URL (public-bucket or
    app route); ``produced_by`` is the job that made it; ``derived_from`` /
    ``derivatives`` are the upstream/downstream assets in the provenance graph —
    so any artifact traces back to its component parts."""

    url = serializers.SerializerMethodField()
    produced_by = serializers.SerializerMethodField()
    derived_from = serializers.SerializerMethodField()
    derivatives = serializers.SerializerMethodField()

    class Meta:
        model = MediaAsset
        fields = [
            "id", "public_id", "kind", "visibility", "content_type",
            "size_bytes", "duration_seconds", "metadata", "url", "produced_by",
            "derived_from", "derivatives", "created_on",
        ]

    def get_url(self, obj):
        return asset_url(obj, self.context.get("request"))

    def get_produced_by(self, obj):
        if obj.inference_request_id is None:
            return None
        return {
            "request_id": obj.inference_request_id,
            "type": obj.inference_request.inference_type,
        }

    def get_derived_from(self, obj):
        return [
            {"id": a.id, "kind": a.kind} for a in obj.derived_from.all()
        ]

    def get_derivatives(self, obj):
        return [
            {"id": a.id, "kind": a.kind} for a in obj.derivatives.all()
        ]


def _video_meta(obj) -> dict | None:
    """The text/image-to-video generation stats (duration + resolved
    width/height/fps/frames/seed) for a VIDEO request, from the LTX
    ``X-LTX-Params``. None for other request types or when nothing was captured."""
    if obj.inference_type != "VIDEO" or not isinstance(obj.results, dict):
        return None
    out: dict = {}
    if obj.results.get("duration") is not None:
        out["seconds"] = obj.results["duration"]
    params = obj.results.get("params")
    if isinstance(params, dict):
        for key in ("width", "height", "fps", "num_frames", "seed"):
            if params.get(key) is not None:
                out[key] = params[key]
    return out or None


def _transcription(results) -> dict | None:
    """Structured transcription extras (segments/words/language/duration) from
    a verbose_json STT response, for the timestamp visualization. None when the
    response is plain text only."""
    if not isinstance(results, dict):
        return None
    out = {}
    for key in ("words", "segments"):
        v = results.get(key)
        if isinstance(v, list) and v:
            out[key] = v
    for key in ("language", "duration"):
        v = results.get(key)
        if v is not None:
            out[key] = v
    return out or None


def _user_real_github_login(user):
    """The user's actual GitHub login (None for guest/passcode accounts).
    Internal-only: used to match node-access allowlists, which name real
    GitHub identities. Never expose this for aliased users."""
    for sa in user.social_auth.all():
        if sa.provider == "github":
            return (sa.extra_data or {}).get("login") or None
    return None


def _user_github_login(user):
    # The owner's *public* handle (PRD 08): the canonical CustomUser.handle,
    # which is the GitHub login for non-aliased GitHub users and a generated
    # slug for aliased/anonymous accounts. The key keeps its historical name
    # because the frontend uses it as the profile URL slug everywhere; the
    # real GitHub login is never emitted for aliased users.
    handle = getattr(user, "handle", None)
    if handle:
        return handle
    # Defensive fallback for rows created before the backfill migration ran.
    for sa in user.social_auth.all():
        if sa.provider == "github":
            return (sa.extra_data or {}).get("login") or None
    return None


def _user_owner(user) -> str:
    """Preferred display handle for a request's owner: the public handle if
    set, else the email local-part."""
    login = _user_github_login(user)
    if login:
        return login
    email = getattr(user, "email", "") or ""
    return email.split("@", 1)[0]


class OwnerAttributionMixin(serializers.Serializer):
    """Adds owner display fields + an is_owner flag (relative to the
    requesting user) to an inference-request serializer."""

    owner = serializers.SerializerMethodField()
    github_login = serializers.SerializerMethodField()
    is_owner = serializers.SerializerMethodField()

    def get_owner(self, obj) -> str:
        return _user_owner(obj.user)

    def get_github_login(self, obj):
        return _user_github_login(obj.user)

    def get_is_owner(self, obj) -> bool:
        request = self.context.get("request")
        return bool(
            request
            and request.user.is_authenticated
            and obj.user_id == request.user.id
        )


class SharingFieldsMixin(serializers.Serializer):
    """Adds visibility + curation fields to an inference-request serializer:
    the visibility level, the (owner-only) share token, the aggregate star
    count, and per-viewer ``is_starred`` / ``is_bookmarked`` flags.

    The flags read annotations (``user_has_starred`` / ``user_has_bookmarked``)
    when the view provides them, so list endpoints avoid an N+1; otherwise they
    fall back to a per-row existence check."""

    visibility = serializers.CharField(read_only=True)
    share_token = serializers.SerializerMethodField()
    star_count = serializers.IntegerField(read_only=True)
    is_starred = serializers.SerializerMethodField()
    is_bookmarked = serializers.SerializerMethodField()
    # Staff home-page curation flag; world-readable (featured content is
    # PUBLIC by construction), writable only via the staff feature endpoint.
    is_featured = serializers.SerializerMethodField()

    def _is_owner(self, obj) -> bool:
        request = self.context.get("request")
        return bool(
            request
            and request.user.is_authenticated
            and obj.user_id == request.user.id
        )

    def get_share_token(self, obj):
        # Only the owner needs the token (to build share links); don't leak the
        # link handle for others' content on shared/profile views.
        return obj.share_token if self._is_owner(obj) else None

    def get_is_starred(self, obj) -> bool:
        if hasattr(obj, "user_has_starred"):
            return bool(obj.user_has_starred)
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return False
        return obj.stars.filter(user=request.user).exists()

    def get_is_bookmarked(self, obj) -> bool:
        if hasattr(obj, "user_has_bookmarked"):
            return bool(obj.user_has_bookmarked)
        request = self.context.get("request")
        if not request or not request.user.is_authenticated:
            return False
        return obj.bookmarks.filter(user=request.user).exists()

    def get_is_featured(self, obj) -> bool:
        return obj.featured_at is not None


SHARING_FIELDS = [
    "visibility",
    "share_token",
    "star_count",
    "is_starred",
    "is_bookmarked",
    "is_featured",
]


class InferenceProviderMiniSerializer(serializers.ModelSerializer):
    """The node/agent a request ran on, plus enough about its owner (the
    "provider" of the compute) to link to their public profile + cluster."""

    owner_handle = serializers.SerializerMethodField()
    is_online = serializers.BooleanField(read_only=True)

    class Meta:
        model = Provider
        fields = ["id", "name", "owner_handle", "is_online"]

    def get_owner_handle(self, obj):
        return getattr(getattr(obj, "user", None), "handle", None) or None


def _gpus_for_host(provider, host_id):
    """GPU model names declared for ``host_id`` in the provider's manifest;
    falls back to every GPU the provider declares if the host can't be matched
    (e.g. older manifests). Empty when there's no usable manifest."""
    manifest = getattr(provider, "manifest", None)
    if manifest is None or not isinstance(manifest.parsed, dict):
        return []
    hosts = manifest.parsed.get("hosts") or []

    def host_gpus(h):
        # Manifests use either a singular ``gpu`` (dict or string) per host or a
        # ``gpus`` list of dicts — support both.
        out = []
        candidates = list(h.get("gpus") or [])
        if h.get("gpu"):
            candidates.append(h["gpu"])
        for gpu in candidates:
            model = gpu.get("model") if isinstance(gpu, dict) else gpu
            if model and str(model) not in out:
                out.append(str(model))
        return out

    if host_id:
        for h in hosts:
            if isinstance(h, dict) and (h.get("id") or h.get("host") or h.get("name")) == host_id:
                return host_gpus(h)
        # The request named a host the manifest no longer describes — report
        # "unknown" rather than guessing. (Union-ing every host's GPUs is what
        # made a single-GPU request appear to span the whole fleet.)
        return []
    # No host recorded (legacy rows). Only a single-host provider lets us
    # attribute GPUs unambiguously; multi-host providers stay "unknown".
    if len(hosts) == 1 and isinstance(hosts[0], dict):
        return host_gpus(hosts[0])
    return []


def request_host_info(req):
    """Where a request ran:
    ``{host_id, hostname, provider_id, gpus:[{index,model,vram_gb}], gpu}``.

    Prefers the durable ``host``/``gpu`` FKs snapshotted at dispatch (survive the
    manifest changing). Falls back to the legacy dispatch_meta + manifest-JSON
    walk for rows created before the backfill. ``gpu`` is the specific device the
    request used when known (single-GPU hosts), else None."""
    host = req.host if req.host_id else None
    if host is not None:
        gpus = [
            {"index": g.index, "model": g.model, "vram_gb": g.vram_gb}
            for g in host.gpus.all()
        ]
        used = req.gpu
        return {
            "host_id": host.host_id,
            "hostname": host.hostname or "",
            "provider_id": host.provider_id,
            "gpus": gpus,
            "gpu": {"index": used.index, "model": used.model} if used else None,
        }

    # --- legacy fallback (un-backfilled rows) -------------------------------
    meta = req.dispatch_meta or {}
    provider = req.provider
    host_id = meta.get("host_id") or None
    pm_id = meta.get("provider_model_id")
    if pm_id and host_id is None:
        pm = (
            ProviderModel.objects.filter(id=pm_id)
            .select_related("service", "provider", "provider__manifest")
            .first()
        )
        if pm:
            provider = pm.provider
            if pm.service_id and pm.service.manifest_host_id:
                host_id = pm.service.manifest_host_id
    models = _gpus_for_host(provider, host_id) if provider else []
    return {
        "host_id": host_id,
        "hostname": "",
        "provider_id": provider.id if provider else None,
        "gpus": [{"index": i, "model": m, "vram_gb": None} for i, m in enumerate(models)],
        "gpu": None,
    }


class ChatThreadListSerializer(serializers.ModelSerializer):
    """Slim card for the Chats list — metadata + counters, never the messages
    blob (which can be large when logprobs are stored)."""

    class Meta:
        model = ChatThread
        fields = [
            "public_id",
            "source",
            "title",
            "model",
            "message_count",
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "has_logprobs",
            "title_generated",
            "created_on",
            "modified_on",
        ]
        read_only_fields = fields


class ChatThreadSerializer(serializers.ModelSerializer):
    """Detail + write. Accepts ``messages``/``model``/``title`` on create and
    PATCH; the counters (``message_count``, token totals, ``has_logprobs``) are
    derived server-side in ``ChatThread.save`` and are read-only here."""

    class Meta:
        model = ChatThread
        fields = [
            "public_id",
            "source",
            "title",
            "model",
            "messages",
            "message_count",
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "has_logprobs",
            "title_generated",
            "created_on",
            "modified_on",
        ]
        read_only_fields = [
            "public_id",
            "message_count",
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "has_logprobs",
            "title_generated",
            "created_on",
            "modified_on",
        ]


class InferenceRequestSerializer(serializers.ModelSerializer):
    """Write serializer for POST /requests/ (kept for the create path)."""

    class Meta:
        model = InferenceRequest
        fields = [
            "id",
            "user",
            "inference_type",
            "payload",
            "status",
            "results",
            "created_on",
            "modified_on",
        ]
        read_only_fields = [
            "id",
            "user",
            "status",
            "results",
            "created_on",
            "modified_on",
        ]

    def create(self, validated_data):
        return InferenceRequest.objects.create(**validated_data)


def _music_bpm(obj):
    """A song's tempo as requested (``payload.bpm``); null when unset or not
    a song."""
    if obj.inference_type != "MUSIC" or not isinstance(obj.payload, dict):
        return None
    bpm = obj.payload.get("bpm")
    return int(bpm) if isinstance(bpm, (int, float)) and bpm > 0 else None


class InferenceRequestListSerializer(
    SharingFieldsMixin, OwnerAttributionMixin, serializers.ModelSerializer
):
    """Slim card view — previews + counts, no full payload/results so the
    list stays cheap even when a request has a long message history.
    Includes owner attribution so the network-wide list can show who ran it."""

    provider = InferenceProviderMiniSerializer(read_only=True)
    usage = serializers.SerializerMethodField()
    prompt_preview = serializers.SerializerMethodField()
    response_preview = serializers.SerializerMethodField()
    message_count = serializers.SerializerMethodField()
    streamed = serializers.SerializerMethodField()
    has_reasoning = serializers.SerializerMethodField()
    audio_url = serializers.SerializerMethodField()
    output_audio_url = serializers.SerializerMethodField()
    image_urls = serializers.SerializerMethodField()
    input_image_url = serializers.SerializerMethodField()
    input_image_urls = serializers.SerializerMethodField()
    model_url = serializers.SerializerMethodField()
    mesh = serializers.SerializerMethodField()
    image = serializers.SerializerMethodField()
    video_url = serializers.SerializerMethodField()
    video = serializers.SerializerMethodField()
    cover_image_url = serializers.SerializerMethodField()
    gpu_label = serializers.SerializerMethodField()
    host = serializers.SerializerMethodField()
    effect = serializers.SerializerMethodField()
    bpm = serializers.SerializerMethodField()

    class Meta:
        model = InferenceRequest
        fields = [
            "id",
            "public_id",
            "inference_type",
            "status",
            "model_name",
            "provider",
            "effect",
            "owner",
            "github_login",
            "is_owner",
            *SHARING_FIELDS,
            "latency_ms",
            "gpu_label",
            "host",
            "usage",
            "audio_seconds",
            "audio_url",
            "output_audio_url",
            "image_count",
            "image_urls",
            "input_image_url",
            "input_image_urls",
            "model_url",
            "mesh",
            "image",
            "video_url",
            "video",
            "cover_image_url",
            "title",
            "tags",
            "bpm",
            "prompt_preview",
            "response_preview",
            "message_count",
            "streamed",
            "has_reasoning",
            "created_on",
            "modified_on",
        ]

    def get_audio_url(self, obj):
        return _input_audio_url(obj, self.context.get("request"))

    def get_output_audio_url(self, obj):
        urls = _asset_urls(obj, self.context.get("request"), "OUTPUT_AUDIO")
        return urls[0] if urls else None

    def get_image_urls(self, obj):
        if obj.inference_type != "IMAGE":
            return []
        return _asset_urls(obj, self.context.get("request"), "OUTPUT_IMAGE")

    def get_input_image_url(self, obj):
        urls = _asset_urls(obj, self.context.get("request"), "INPUT_IMAGE")
        return urls[0] if urls else None

    def get_input_image_urls(self, obj):
        # Every source for a (possibly multi-reference) edit, in upload order.
        if obj.inference_type != "IMAGE":
            return []
        return _asset_urls(obj, self.context.get("request"), "INPUT_IMAGE")

    def get_model_url(self, obj):
        return _model_url(obj, self.context.get("request"))

    def get_mesh(self, obj):
        return _mesh_meta(obj)

    def get_image(self, obj):
        return _image_meta(obj)

    def get_video_url(self, obj):
        return _video_url(obj, self.context.get("request"))

    def get_video(self, obj):
        return _video_meta(obj)

    def get_cover_image_url(self, obj):
        return _cover_image_url(obj, self.context.get("request"))

    def get_usage(self, obj):
        return _extract_usage(obj.results)

    def get_message_count(self, obj) -> int:
        return len(_extract_messages(obj.payload))

    def get_streamed(self, obj) -> bool:
        return _is_streamed(obj)

    def get_prompt_preview(self, obj) -> str:
        # Image / TTS (and other non-chat) requests carry a flat `prompt` /
        # `input` field instead of chat messages.
        if isinstance(obj.payload, dict) and not _extract_messages(obj.payload):
            for key in ("prompt", "input"):
                if isinstance(obj.payload.get(key), str):
                    return _truncate(obj.payload[key])
        msgs = _extract_messages(obj.payload)
        for m in reversed(msgs):
            if m["role"] == "user":
                return _truncate(m["content"])
        return _truncate(msgs[-1]["content"]) if msgs else ""

    def get_response_preview(self, obj) -> str:
        return _truncate(_extract_response_text(obj.results))

    def get_effect(self, obj):
        return _effect_summary(obj)

    def get_bpm(self, obj):
        return _music_bpm(obj)

    def get_has_reasoning(self, obj) -> bool:
        return bool(_extract_reasoning(obj.results))

    def get_host(self, obj):
        return request_host_info(obj)

    def get_gpu_label(self, obj):
        # A short "where it ran" chip for the list rows (e.g. "RTX 4090"). Prefers
        # the specific GPU used, then the host's first GPU, then the bare host id;
        # None when nothing is known (legacy/unmatched rows).
        info = request_host_info(obj)
        if info.get("gpu"):
            return info["gpu"].get("model") or None
        gpus = info.get("gpus") or []
        return (gpus[0].get("model") if gpus else None) or info.get("host_id") or None


class InferenceRequestDetailSerializer(
    SharingFieldsMixin, OwnerAttributionMixin, serializers.ModelSerializer
):
    """Full detail view — normalized messages + response plus the raw
    payload/results so the dashboard can show everything, fully expanded."""

    provider = InferenceProviderMiniSerializer(read_only=True)
    host = serializers.SerializerMethodField()
    usage = serializers.SerializerMethodField()
    messages = serializers.SerializerMethodField()
    response_text = serializers.SerializerMethodField()
    reasoning = serializers.SerializerMethodField()
    streamed = serializers.SerializerMethodField()
    tokens_per_second = serializers.SerializerMethodField()
    audio_url = serializers.SerializerMethodField()
    output_audio_url = serializers.SerializerMethodField()
    transcription = serializers.SerializerMethodField()
    image_urls = serializers.SerializerMethodField()
    input_image_url = serializers.SerializerMethodField()
    input_image_urls = serializers.SerializerMethodField()
    model_url = serializers.SerializerMethodField()
    mesh = serializers.SerializerMethodField()
    image = serializers.SerializerMethodField()
    video_url = serializers.SerializerMethodField()
    video = serializers.SerializerMethodField()
    cover_image_url = serializers.SerializerMethodField()
    bpm = serializers.SerializerMethodField()

    class Meta:
        model = InferenceRequest
        fields = [
            "id",
            "public_id",
            "user",
            "inference_type",
            "status",
            "model_name",
            "provider",
            "host",
            "owner",
            "github_login",
            "is_owner",
            *SHARING_FIELDS,
            "latency_ms",
            "ttft_ms",
            "tokens_per_second",
            "usage",
            "audio_seconds",
            "audio_url",
            "output_audio_url",
            "transcription",
            "image_count",
            "image_urls",
            "input_image_url",
            "input_image_urls",
            "model_url",
            "mesh",
            "image",
            "video_url",
            "video",
            "cover_image_url",
            "title",
            "tags",
            "bpm",
            "messages",
            "response_text",
            "reasoning",
            "streamed",
            "payload",
            "results",
            "created_on",
            "modified_on",
        ]
        read_only_fields = fields

    def get_audio_url(self, obj):
        return _input_audio_url(obj, self.context.get("request"))

    def get_output_audio_url(self, obj):
        urls = _asset_urls(obj, self.context.get("request"), "OUTPUT_AUDIO")
        return urls[0] if urls else None

    def get_transcription(self, obj):
        return _transcription(obj.results)

    def get_image_urls(self, obj):
        if obj.inference_type != "IMAGE":
            return []
        return _asset_urls(obj, self.context.get("request"), "OUTPUT_IMAGE")

    def get_input_image_url(self, obj):
        urls = _asset_urls(obj, self.context.get("request"), "INPUT_IMAGE")
        return urls[0] if urls else None

    def get_input_image_urls(self, obj):
        # Every source for a (possibly multi-reference) edit, in upload order.
        return _asset_urls(obj, self.context.get("request"), "INPUT_IMAGE")

    def get_model_url(self, obj):
        return _model_url(obj, self.context.get("request"))

    def get_mesh(self, obj):
        return _mesh_meta(obj)

    def get_image(self, obj):
        return _image_meta(obj)

    def get_video_url(self, obj):
        return _video_url(obj, self.context.get("request"))

    def get_video(self, obj):
        return _video_meta(obj)

    def get_cover_image_url(self, obj):
        return _cover_image_url(obj, self.context.get("request"))

    def get_usage(self, obj):
        return _extract_usage(obj.results)

    def get_host(self, obj):
        return request_host_info(obj)

    def get_bpm(self, obj):
        return _music_bpm(obj)

    def get_messages(self, obj) -> list[dict]:
        return _extract_messages(obj.payload, self.context.get("request"))

    def get_response_text(self, obj) -> str:
        return _extract_response_text(obj.results)

    def get_reasoning(self, obj) -> str:
        return _extract_reasoning(obj.results)

    def get_streamed(self, obj) -> bool:
        return _is_streamed(obj)

    def get_tokens_per_second(self, obj):
        # Throughput on generated tokens: completion_tokens / generation time
        # (total latency minus time-to-first-token), the OpenRouter definition.
        if not obj.completion_tokens or not obj.latency_ms:
            return None
        gen_ms = obj.latency_ms - (obj.ttft_ms or 0)
        if gen_ms <= 0:
            return None
        return round(obj.completion_tokens / (gen_ms / 1000), 1)


class ProviderServiceSerializer(AccessPolicyValidationMixin, serializers.ModelSerializer):
    """Owner-facing view of one of their services + its access policy."""

    provider = InferenceProviderMiniSerializer(read_only=True)
    models = serializers.SerializerMethodField()
    # Keep the public API field name `host_id` stable after the model rename.
    host_id = serializers.CharField(source="manifest_host_id", read_only=True)

    class Meta:
        model = ProviderService
        fields = [
            "id",
            "provider",
            "name",
            "host_id",
            "engine",
            "is_active",
            "access_policy",
            "allowed_github_users",
            "models",
        ]
        read_only_fields = [
            "id",
            "provider",
            "name",
            "engine",
            "is_active",
            "models",
        ]

    def get_models(self, obj) -> list[str]:
        return [m.name for m in obj.models.all() if m.is_active]


class HostAccessSerializer(AccessPolicyValidationMixin, serializers.ModelSerializer):
    """Owner-facing view + write of one physical node's access policy (the
    node-level gate, between the cluster and the service)."""

    provider_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = Host
        fields = [
            "id",
            "provider_id",
            "host_id",
            "hostname",
            "is_active",
            "access_policy",
            "allowed_github_users",
        ]
        read_only_fields = ["id", "provider_id", "host_id", "hostname", "is_active"]


class InferenceRequestVisibilitySerializer(serializers.ModelSerializer):
    """Owner-only write serializer for PATCH /requests/<id>/: the visibility
    (edit-visibility modal) and the display title."""

    class Meta:
        model = InferenceRequest
        fields = ["id", "visibility", "title", "tags"]
        read_only_fields = ["id"]

    def validate_tags(self, value):
        from .music_tags import TagError, normalize_tags

        try:
            return normalize_tags(value)
        except TagError as e:
            raise serializers.ValidationError(str(e))

    def validate_title(self, value):
        return " ".join((value or "").split())[:160]

    def validate_visibility(self, value):
        if value not in VISIBILITY_VALUES:
            raise serializers.ValidationError(
                f"Must be one of {sorted(VISIBILITY_VALUES)}."
            )
        owner = getattr(self.instance, "user", None)
        if value == "PUBLIC" and getattr(owner, "is_anonymous_account", False):
            raise serializers.ValidationError(
                "Guest and passcode accounts cannot publish publicly."
            )
        return value


class CollectionSerializer(serializers.ModelSerializer):
    """Read view of a collection — metadata + counts + owner attribution. The
    items themselves are returned by the collection-detail endpoint."""

    item_count = serializers.SerializerMethodField()
    audio_count = serializers.SerializerMethodField()
    video_count = serializers.SerializerMethodField()
    total_audio_seconds = serializers.SerializerMethodField()
    star_total = serializers.SerializerMethodField()
    cover_image_url = serializers.SerializerMethodField()
    owner = serializers.SerializerMethodField()
    github_login = serializers.SerializerMethodField()
    is_owner = serializers.SerializerMethodField()
    share_token = serializers.SerializerMethodField()
    unshareable_count = serializers.SerializerMethodField()

    class Meta:
        model = Collection
        fields = [
            "id",
            "name",
            "slug",
            "description",
            "kind",
            "visibility",
            "item_count",
            "audio_count",
            "video_count",
            "total_audio_seconds",
            "star_total",
            "cover_image_url",
            "owner",
            "github_login",
            "is_owner",
            "share_token",
            "unshareable_count",
            "created_on",
            "modified_on",
        ]
        read_only_fields = [
            "id",
            "slug",
            "item_count",
            "audio_count",
            "video_count",
            "total_audio_seconds",
            "star_total",
            "cover_image_url",
            "owner",
            "github_login",
            "is_owner",
            "share_token",
            "unshareable_count",
            "created_on",
            "modified_on",
        ]

    def get_share_token(self, obj):
        # Owner-only, like a request's: the link is theirs to hand out.
        return obj.share_token if self.get_is_owner(obj) else None

    def get_unshareable_count(self, obj):
        """How many items a link holder would not see (owner-only; null for
        everyone else)."""
        if not self.get_is_owner(obj):
            return None
        return obj.unshareable_items().count()

    def get_item_count(self, obj) -> int:
        if hasattr(obj, "item_count"):
            return obj.item_count
        return obj.items.count()

    def get_audio_count(self, obj) -> int:
        if hasattr(obj, "audio_count"):
            return obj.audio_count
        return obj.items.filter(request__inference_type="MUSIC").count()

    def get_video_count(self, obj) -> int:
        if hasattr(obj, "video_count"):
            return obj.video_count
        return obj.items.filter(request__inference_type="VIDEO").count()

    def get_total_audio_seconds(self, obj):
        if hasattr(obj, "total_audio_seconds"):
            return obj.total_audio_seconds
        return obj.items.filter(request__inference_type="MUSIC").aggregate(
            s=Sum("request__audio_seconds")
        )["s"]

    def get_star_total(self, obj) -> int:
        # Popularity proxy for "albums": the summed star_count of member songs.
        # Annotated by the list view; aggregated on demand otherwise.
        if hasattr(obj, "star_total"):
            return obj.star_total or 0
        return (
            obj.items.aggregate(s=Sum("request__star_count"))["s"] or 0
        )

    def get_cover_image_url(self, obj):
        request = self.context.get("request")
        url = _cover_image_url(obj, request)
        if url:
            return url
        # No cover of its own: borrow the first member's, so an album made of
        # songs with art is never a blank tile. One short query per uncovered
        # collection; collection lists are small.
        item = (
            obj.items.filter(request__cover_request__isnull=False)
            .select_related("request__cover_request")
            .first()
        )
        return _cover_image_url(item.request, request) if item else None

    def get_owner(self, obj) -> str:
        return _user_owner(obj.user)

    def get_github_login(self, obj):
        return _user_github_login(obj.user)

    def get_is_owner(self, obj) -> bool:
        request = self.context.get("request")
        return bool(
            request
            and request.user.is_authenticated
            and obj.user_id == request.user.id
        )


class CollectionWriteSerializer(serializers.ModelSerializer):
    """Create / update a collection. ``slug`` is derived server-side from the
    name (unique per user), so it isn't accepted from the client."""

    class Meta:
        model = Collection
        fields = ["name", "description", "visibility", "kind"]

    def validate_visibility(self, value):
        if value not in VISIBILITY_VALUES:
            raise serializers.ValidationError(
                f"Must be one of {sorted(VISIBILITY_VALUES)}."
            )
        request = self.context.get("request")
        if (
            value == "PUBLIC"
            and request is not None
            and getattr(request.user, "is_anonymous_account", False)
        ):
            raise serializers.ValidationError(
                "Guest and passcode accounts cannot publish publicly."
            )
        return value

    def validate_name(self, value):
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("Name cannot be blank.")
        return value


# --- Voice cloning (PRD 09) --------------------------------------------------


class VoiceSampleSerializer(serializers.ModelSerializer):
    """Read shape for a voice sample. ``audio_url`` is the owner-gated route to
    the private INPUT_AUDIO blob (voice prints are never public in V1)."""

    audio_url = serializers.SerializerMethodField()
    content_type = serializers.CharField(source="audio.content_type", read_only=True)

    class Meta:
        model = VoiceSample
        fields = [
            "id",
            "speaker_name",
            "label",
            "is_default",
            "transcript",
            "transcript_source",
            "language",
            "duration_seconds",
            "audio_url",
            "content_type",
            "created_on",
        ]
        read_only_fields = fields

    def get_audio_url(self, obj):
        return asset_url(obj.audio, self.context.get("request"))


class VoiceSampleWriteSerializer(serializers.ModelSerializer):
    """Create/update fields a client may set. The ``audio`` asset, ownership,
    and ``transcript_source`` are managed by the view, never accepted here."""

    class Meta:
        model = VoiceSample
        fields = ["speaker_name", "label", "is_default", "transcript", "language"]
        extra_kwargs = {
            "speaker_name": {"required": False},
            "label": {"required": False},
            "is_default": {"required": False},
            "transcript": {"required": False},
            "language": {"required": False},
        }

    def validate_speaker_name(self, value):
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("Speaker name cannot be blank.")
        return value


# --- Content moderation ------------------------------------------------------


class ContentReportCreateSerializer(serializers.ModelSerializer):
    """Member-facing: file a report against a request. The request, reporter,
    and status are all set by the view, never accepted from the client."""

    class Meta:
        model = ContentReport
        fields = ["reason", "details"]

    def validate_reason(self, value):
        valid = {c[0] for c in ContentReport._meta.get_field("reason").choices}
        if value not in valid:
            raise serializers.ValidationError(f"Must be one of {sorted(valid)}.")
        return value

    def validate_details(self, value):
        return (value or "").strip()[:2000]


class ReportedRequestMiniSerializer(serializers.ModelSerializer):
    """Slim view of the reported request, embedded in the staff queue so a
    moderator can triage without opening each one. No full payload/results."""

    owner = serializers.SerializerMethodField()
    github_login = serializers.SerializerMethodField()
    prompt_preview = serializers.SerializerMethodField()

    class Meta:
        model = InferenceRequest
        fields = [
            "id",
            "inference_type",
            "model_name",
            "visibility",
            "status",
            "owner",
            "github_login",
            "prompt_preview",
            "created_on",
        ]

    def get_owner(self, obj) -> str:
        return _user_owner(obj.user)

    def get_github_login(self, obj):
        return _user_github_login(obj.user)

    def get_prompt_preview(self, obj) -> str:
        if isinstance(obj.payload, dict) and not _extract_messages(obj.payload):
            for key in ("prompt", "input"):
                if isinstance(obj.payload.get(key), str):
                    return _truncate(obj.payload[key])
        msgs = _extract_messages(obj.payload)
        for m in reversed(msgs):
            if m["role"] == "user":
                return _truncate(m["content"])
        return _truncate(msgs[-1]["content"]) if msgs else ""


class ContentReportSerializer(serializers.ModelSerializer):
    """Staff-facing report: the moderation record plus an embedded preview of
    the reported request and the reporter's handle."""

    request = ReportedRequestMiniSerializer(read_only=True)
    reason_display = serializers.CharField(source="get_reason_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    reporter = serializers.SerializerMethodField()
    resolved_by = serializers.SerializerMethodField()

    class Meta:
        model = ContentReport
        fields = [
            "id",
            "request",
            "reporter",
            "reason",
            "reason_display",
            "details",
            "status",
            "status_display",
            "resolution_note",
            "resolved_by",
            "resolved_at",
            "created_on",
        ]
        # Read-only view: skip the auto UniqueTogetherValidator DRF derives from
        # the (reporter, request) constraint — it would otherwise rewrite the
        # read-only `reporter` method field into a hidden write field.
        validators: list = []

    def get_reporter(self, obj):
        return _user_owner(obj.reporter) if obj.reporter else None

    def get_resolved_by(self, obj):
        return _user_owner(obj.resolved_by) if obj.resolved_by else None


class ContentReportUpdateSerializer(serializers.ModelSerializer):
    """Staff-facing: triage a report. Only the outcome fields are writable; the
    view stamps resolved_by/resolved_at when moving to a terminal status."""

    class Meta:
        model = ContentReport
        fields = ["status", "resolution_note"]

    def validate_status(self, value):
        valid = {c[0] for c in ContentReport._meta.get_field("status").choices}
        if value not in valid:
            raise serializers.ValidationError(f"Must be one of {sorted(valid)}.")
        return value
