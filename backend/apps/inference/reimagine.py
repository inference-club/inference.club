"""Lost in Description: describe an image, paint it again from the words.

The page runs the model calls itself through /v1 (so the description can
stream in), and saves each stage here. Rounds are private to their owner.
"""

import re

from django.db.models import Count
from rest_framework import generics, serializers
from rest_framework.permissions import IsAuthenticated

from .models import Reimagining

_URL = re.compile(r"^(https?://|/)")
_KEEP_KEYS = ("kept", "lost")
_TIMING_KEYS = ("describe", "paint", "judge")


def _clean_url(value):
    value = (value or "").strip()
    if value and not _URL.match(value):
        raise serializers.ValidationError("Use an http(s) or site-relative URL.")
    return value


class ReimaginingSerializer(serializers.ModelSerializer):
    parent = serializers.SlugRelatedField(
        slug_field="public_id",
        queryset=Reimagining.objects.all(),
        required=False,
        allow_null=True,
    )
    children = serializers.IntegerField(source="child_count", read_only=True, default=0)

    class Meta:
        model = Reimagining
        fields = [
            "public_id",
            "parent",
            "round",
            "children",
            "status",
            "error",
            "source_url",
            "source_asset_id",
            "source_width",
            "source_height",
            "describer",
            "title",
            "description",
            "prompt",
            "painter",
            "width",
            "height",
            "seed",
            "output_url",
            "output_asset_id",
            "score",
            "judge",
            "timings",
            "created_on",
            "modified_on",
        ]
        read_only_fields = ["public_id", "round", "children", "created_on", "modified_on"]
        extra_kwargs = {
            "description": {"max_length": 20000},
            "prompt": {"max_length": 6000},
            "error": {"max_length": 2000},
        }

    def validate_source_url(self, value):
        value = _clean_url(value)
        if not value:
            raise serializers.ValidationError("A source image is required.")
        return value

    def validate_output_url(self, value):
        return _clean_url(value)

    def validate_score(self, value):
        if value is not None and value > 100:
            raise serializers.ValidationError("Score is 0 to 100.")
        return value

    def validate_parent(self, value):
        request = self.context["request"]
        if value is not None and value.user_id != request.user.id:
            raise serializers.ValidationError("Not found.")
        if self.instance is not None and value != self.instance.parent:
            raise serializers.ValidationError("A round's parent can't change.")
        return value

    def validate_judge(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Expected an object.")
        out = {}
        for key in _KEEP_KEYS:
            items = value.get(key) or []
            if not isinstance(items, list):
                raise serializers.ValidationError(f"{key} must be a list.")
            out[key] = [str(i)[:200] for i in items[:8]]
        out["verdict"] = str(value.get("verdict") or "")[:500]
        return out

    def validate_timings(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("Expected an object.")
        out = {}
        for key in _TIMING_KEYS:
            v = value.get(key)
            if v is None:
                continue
            try:
                out[key] = round(max(0.0, float(v)), 1)
            except (TypeError, ValueError):
                raise serializers.ValidationError(f"{key} must be a number.")
        return out

    def create(self, validated_data):
        parent = validated_data.get("parent")
        validated_data["round"] = (parent.round + 1) if parent else 1
        return super().create(validated_data)


def _own(user):
    # Explicit order: Meta.ordering is dropped from GROUP BY (annotated) queries.
    return (
        Reimagining.objects.filter(user=user)
        .annotate(child_count=Count("children"))
        .order_by("-created_on")
    )


class ReimaginingListCreateView(generics.ListCreateAPIView):
    """GET your rounds, newest first (``?limit=``, default 60); POST a new one."""

    serializer_class = ReimaginingSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        try:
            limit = max(1, min(200, int(self.request.query_params.get("limit", 60))))
        except ValueError:
            limit = 60
        return _own(self.request.user).select_related("parent")[:limit]

    def perform_create(self, serializer):
        serializer.save(user=self.request.user)


class ReimaginingDetailView(generics.RetrieveUpdateDestroyAPIView):
    """Owner-only; anyone else gets 404."""

    serializer_class = ReimaginingSerializer
    permission_classes = [IsAuthenticated]
    lookup_field = "public_id"
    http_method_names = ["get", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return _own(self.request.user).select_related("parent")
