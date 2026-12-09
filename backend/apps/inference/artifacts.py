"""Artifacts: articles made with the club's models (docs/prd/24-artifacts.md).

An artifact is an ordered list of blocks — Markdown, images, video, audio and
model-written HTML. This module validates blocks and serves the session API:

- ``GET/POST /api/inference/artifacts/`` — my artifacts / create one
- ``GET/PATCH/DELETE /api/inference/artifacts/<public_id>/`` — read (anyone the
  visibility allows), change or delete (owner only)

Generation itself goes through the existing ``/v1`` endpoints from the editor,
so nothing model-specific lives here.
"""

from __future__ import annotations

import json
import re
import secrets

from django.http import Http404
from rest_framework import generics, serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .models import (
    VISIBILITY_PRIVATE,
    VISIBILITY_PUBLIC,
    VISIBILITY_SECRET,
    VISIBILITY_UNLISTED,
    VISIBILITY_VALUES,
    Artifact,
    MediaAsset,
)
from .pagination import StandardResultsSetPagination

MAX_BLOCKS = 200
MAX_HTML_BYTES = 600_000
MAX_TEXT_CHARS = 100_000
MAX_TOTAL_BYTES = 2_000_000
MAX_SHORT = 2_000  # prompts, captions, titles

BLOCK_TYPES = ("text", "image", "video", "audio", "html")
HTML_ASPECTS = ("16/9", "4/3", "1/1", "3/4", "tall")

# The string fields each block type keeps (anything else is dropped), with
# their size limit.
_FIELDS: dict[str, dict[str, int]] = {
    "text": {"markdown": MAX_TEXT_CHARS},
    "image": {"url": MAX_SHORT, "asset_id": 64, "prompt": MAX_SHORT, "model": 255,
              "caption": MAX_SHORT, "alt": MAX_SHORT},
    "video": {"url": MAX_SHORT, "asset_id": 64, "poster": MAX_SHORT, "prompt": MAX_SHORT,
              "model": 255, "caption": MAX_SHORT, "job_id": 64},
    "audio": {"url": MAX_SHORT, "asset_id": 64, "title": MAX_SHORT, "caption": MAX_SHORT},
    "html": {"html": MAX_HTML_BYTES, "prompt": MAX_SHORT, "model": 255, "title": MAX_SHORT,
             "caption": MAX_SHORT, "aspect": 8},
}

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
_ASSET_IN_URL = re.compile(r"/assets/([A-Za-z0-9_-]+)/?")
_SAFE_URL = re.compile(r"^(https?://|/)", re.IGNORECASE)


def clean_blocks(raw) -> list[dict]:
    """Validate and normalise a client's block list. Raises
    ``serializers.ValidationError`` with a message safe to show."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise serializers.ValidationError("blocks must be a list")
    if len(raw) > MAX_BLOCKS:
        raise serializers.ValidationError(f"an artifact holds at most {MAX_BLOCKS} blocks")
    out: list[dict] = []
    seen: set[str] = set()
    for i, b in enumerate(raw):
        if not isinstance(b, dict):
            raise serializers.ValidationError(f"block {i + 1} is not an object")
        kind = b.get("type")
        if kind not in BLOCK_TYPES:
            raise serializers.ValidationError(f"block {i + 1} has an unknown type")
        bid = str(b.get("id") or "")
        if not _ID_RE.match(bid) or bid in seen:
            bid = secrets.token_urlsafe(6)
        seen.add(bid)
        block = {"id": bid, "type": kind}
        for name, limit in _FIELDS[kind].items():
            v = b.get(name)
            if v is None or v == "":
                continue
            if not isinstance(v, (str, int, float)):
                raise serializers.ValidationError(f"block {i + 1}: {name} must be text")
            v = str(v)
            size = len(v.encode("utf-8")) if name == "html" else len(v)
            if size > limit:
                raise serializers.ValidationError(f"block {i + 1}: {name} is too long")
            block[name] = v
        for name in ("url", "poster"):
            if name in block and not _SAFE_URL.match(block[name]):
                raise serializers.ValidationError(f"block {i + 1}: {name} must be an http(s) link")
        if kind == "html" and block.get("aspect") not in HTML_ASPECTS:
            block["aspect"] = "16/9"
        out.append(block)
    if len(json.dumps(out).encode("utf-8")) > MAX_TOTAL_BYTES:
        raise serializers.ValidationError("this artifact is too large")
    return out


def _asset_ids(blocks) -> set[str]:
    ids = set()
    for b in blocks or []:
        if b.get("type") not in ("image", "video", "audio"):
            continue
        if b.get("asset_id"):
            ids.add(b["asset_id"])
        m = _ASSET_IN_URL.search(b.get("url") or "")
        if m:
            ids.add(m.group(1))
    return ids


_REACH = {
    VISIBILITY_SECRET: 0, VISIBILITY_PRIVATE: 1, VISIBILITY_UNLISTED: 2, VISIBILITY_PUBLIC: 2,
}


def media_warnings(artifact) -> list[dict]:
    """Embedded generations whose own audience is narrower than the artifact's,
    so a viewer the artifact admits would see a broken image. Owner-facing."""
    reach = _REACH.get(artifact.visibility, 0)
    if reach == 0:
        return []
    ids = _asset_ids(artifact.blocks)
    if not ids:
        return []
    out = []
    assets = MediaAsset.objects.filter(public_id__in=ids).select_related("inference_request")
    for a in assets:
        v = a.inference_request.visibility if a.inference_request_id else a.visibility
        if _REACH.get(v, 0) < reach:
            out.append({
                "asset_id": a.public_id,
                "visibility": v,
                "request_id": a.inference_request.public_id if a.inference_request_id else None,
            })
    return out


class ArtifactListSerializer(serializers.ModelSerializer):
    block_count = serializers.SerializerMethodField()
    cover_url = serializers.SerializerMethodField()
    kinds = serializers.SerializerMethodField()

    class Meta:
        model = Artifact
        fields = [
            "public_id", "title", "summary", "visibility", "model", "block_count",
            "cover_url", "kinds", "created_on", "modified_on",
        ]

    def get_block_count(self, obj):
        return len(obj.blocks or [])

    def get_cover_url(self, obj):
        for b in obj.blocks or []:
            if b.get("type") == "image" and b.get("url"):
                return b["url"]
            if b.get("type") == "video" and b.get("poster"):
                return b["poster"]
        return None

    def get_kinds(self, obj):
        seen = []
        for b in obj.blocks or []:
            if b.get("type") not in seen:
                seen.append(b.get("type"))
        return seen


class ArtifactSerializer(serializers.ModelSerializer):
    owner = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    media_warnings = serializers.SerializerMethodField()

    class Meta:
        model = Artifact
        fields = [
            "public_id", "title", "summary", "blocks", "visibility", "model", "owner",
            "can_edit", "media_warnings", "created_on", "modified_on",
        ]
        read_only_fields = ["public_id", "owner", "can_edit", "media_warnings",
                            "created_on", "modified_on"]

    def _is_owner(self, obj) -> bool:
        user = getattr(self.context.get("request"), "user", None)
        return bool(user and user.is_authenticated and obj.user_id == user.id)

    def get_owner(self, obj):
        # The public handle only (PRD 08) — never an email or a real login
        # behind an alias.
        return getattr(obj.user, "handle", "") or ""

    def get_can_edit(self, obj):
        return self._is_owner(obj)

    def get_media_warnings(self, obj):
        return media_warnings(obj) if self._is_owner(obj) else []

    def validate_blocks(self, value):
        return clean_blocks(value)

    def validate_visibility(self, value):
        if value not in VISIBILITY_VALUES:
            raise serializers.ValidationError("unknown visibility")
        return value

    def validate_title(self, value):
        return (value or "").strip()[:200]


class ArtifactListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated]
    pagination_class = StandardResultsSetPagination

    def get_serializer_class(self):
        return ArtifactSerializer if self.request.method == "POST" else ArtifactListSerializer

    def get_queryset(self):
        return Artifact.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class ArtifactDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = ArtifactSerializer
    lookup_field = "public_id"

    def get_permissions(self):
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            return [AllowAny()]
        return [IsAuthenticated()]

    def get_object(self):
        obj = (
            Artifact.objects.select_related("user")
            .filter(public_id=self.kwargs["public_id"])
            .first()
        )
        user = self.request.user
        if obj is None or not obj.is_visible_to(user):
            raise Http404("no such artifact")
        if self.request.method not in ("GET", "HEAD", "OPTIONS") and obj.user_id != user.id:
            # Visible but not yours: say "not found" rather than reveal more.
            raise Http404("no such artifact")
        return obj

    def destroy(self, request, *args, **kwargs):
        self.get_object().delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
