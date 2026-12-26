"""``/api/inference/fleet/`` — the caller's machines, what runs on each, how much
memory it takes, and the last things it made. Backs the machine map.

The control board (``ControlCenterView``) answers "what can I start or stop" for
GPU boxes. This answers "what have I got": every machine including CPU-only ones,
memory held by programs the club doesn't manage, and parked services with the
size they need. It joins the agent's live ``/cluster/state`` with the stored
manifest rows, and still returns the stored half when the agent is unreachable.
"""
import re

from django.core.cache import cache
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Host, InferenceRequest, Provider, ProviderService
from .openai_views import _model_slug

# What a service of each type leaves behind, newest first on the map.
RESULT_TYPES = {
    "llm": ["LLM"], "stt": ["STT"], "tts": ["TTS", "VOICE"], "image": ["IMAGE"],
    "mesh": ["MESH"], "music": ["MUSIC"], "video": ["VIDEO"], "scrape": ["SCRAPE"],
    "render": ["RENDER"], "audio-enhance": ["ENHANCE"],
}
LATEST = 4
GIB = 1024 ** 3

HARDWARE = {"tower", "slab", "laptop", "mini", "rack", "picture"}
PANELS = {"glass", "open", "solid"}
_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


# How long a machine keeps its last known picture after live readings stop.
RETRY_AFTER = 45  # seconds before dialing an unreachable agent again
LAST_STATE_TTL = 6 * 3600


def _gib(n):
    try:
        v = float(n)
    except (TypeError, ValueError):
        return None
    return round(v / GIB, 1) if v > 0 else None


def clean_appearance(raw) -> dict:
    """Keep only what the map can draw. Raises ValueError with a message."""
    if not isinstance(raw, dict):
        raise ValueError("appearance must be an object")
    out = {}
    if raw.get("model"):
        if raw["model"] not in HARDWARE:
            raise ValueError(f"model must be one of {', '.join(sorted(HARDWARE))}")
        out["model"] = raw["model"]
    if raw.get("panel"):
        if raw["panel"] not in PANELS:
            raise ValueError(f"panel must be one of {', '.join(sorted(PANELS))}")
        out["panel"] = raw["panel"]
    for key in ("color", "glow"):
        if raw.get(key):
            if not _COLOR.match(str(raw[key])):
                raise ValueError(f"{key} must look like #1a2b3c")
            out[key] = raw[key].lower()
    for key, limit in (("label", 40), ("caption", 80), ("attached_to", 255)):
        if raw.get(key):
            out[key] = str(raw[key]).strip()[:limit]
    return out


def _pod_label(name: str) -> str:
    """``milvus-standalone-5d7576d98c-j8mbz`` → ``milvus-standalone``."""
    return re.sub(r"-[a-z0-9]{8,10}-[a-z0-9]{5}$", "", name or "") or "unknown"


def _latest(user, service_type, models, request):
    types = RESULT_TYPES.get(service_type)
    if not types or not models:
        return []
    names = {n for pm in models for n in (pm.name, _model_slug(pm)) if n}
    rows = (
        InferenceRequest.objects.filter(
            user=user, inference_type__in=types, status="PROCESSED", model_name__in=names
        )
        .select_related("cover_request")
        .prefetch_related("assets", "cover_request__assets")
        .order_by("-id")[:LATEST]
    )
    return [_creation(r, request) for r in rows]


def _creation(req, request) -> dict:
    from .serializers import _asset_urls, _cover_image_url

    def first(kind):
        urls = _asset_urls(req, request, kind)
        return urls[0] if urls else None

    payload = req.payload if isinstance(req.payload, dict) else {}
    text = payload.get("prompt") or payload.get("input") or payload.get("text") or ""
    if not text and isinstance(payload.get("messages"), list):
        said = [m for m in payload["messages"] if isinstance(m, dict) and m.get("role") == "user"]
        content = said[-1].get("content") if said else ""
        if isinstance(content, list):
            content = next((p.get("text") for p in content
                            if isinstance(p, dict) and p.get("type") == "text"), "")
        text = content or ""
    return {
        "id": req.public_id or str(req.id),
        "request_id": req.id,
        "type": req.inference_type,
        "title": req.title or "",
        "text": str(text)[:240],
        "visibility": req.visibility,
        "created_on": req.created_on,
        "image_url": first("OUTPUT_IMAGE"),
        "video_url": first("OUTPUT_VIDEO"),
        "audio_url": first("OUTPUT_AUDIO"),
        "model_url": first("OUTPUT_MODEL"),
        "cover_url": _cover_image_url(req, request) or first("INPUT_IMAGE"),
    }


def _remember_size(svc, live_gb):
    """Keep the last measured size, so a parked service still has one to show."""
    if live_gb and (not svc.expected_vram_gb or abs(svc.expected_vram_gb - live_gb) > live_gb * 0.1):
        svc.expected_vram_gb = live_gb
        ProviderService.objects.filter(pk=svc.pk).update(expected_vram_gb=live_gb)


def build_fleet(provider, state, request) -> list[dict]:
    from .views import _service_logo_url

    state = state or {}
    nodes = {n.get("host_id") or n.get("name"): n for n in state.get("nodes") or []}
    hosts = {h.host_id: h for h in provider.hosts.prefetch_related("gpus")}
    # Inactive rows too: a parked service leaves the manifest, and its row is
    # the only record of what kind of model it is.
    rows = {
        s.name: s for s in provider.services.select_related("host")
        .prefetch_related("models__catalog_model")
    }

    # Pods know where a service really is, including when its Deployment names
    # no box (pinned some other way than the box label).
    pods = {}
    for p in state.get("pods") or []:
        box = p.get("host_id") or p.get("node")
        if p.get("service") and box and p.get("phase") == "Running":
            cur = pods.setdefault((p["service"], box), {"vram": None, "ram": None, "ready": False})
            cur["vram"] = cur["vram"] or _gib(p.get("gpu_vram_used_bytes"))
            cur["ram"] = cur["ram"] or _gib(p.get("memory_usage_bytes"))
            cur["ready"] = cur["ready"] or bool(p.get("ready"))
    box_of_pod = {}
    for (svc, box), info in pods.items():
        if info["ready"] or svc not in box_of_pod:
            box_of_pod[svc] = box

    # An external endpoint is its own manifest host; the owner can say which
    # machine it really lives on.
    def real_box(box):
        host = hosts.get(box)
        target = (host.appearance or {}).get("attached_to") if host else None
        return target if target and target != box and (target in hosts or target in nodes) else box

    entries: dict[str, list] = {}
    covered = set()

    def add(box, name, deployment, st, info):
        svc = rows.get(name)
        models = []
        if svc:
            pms = list(svc.models.all())
            models = [m for m in pms if m.is_active] or (pms[:1] if st == "parked" else [])
        gpu_gb, ram_gb = (info or {}).get("vram"), (info or {}).get("ram")
        if svc and st == "running":
            _remember_size(svc, gpu_gb)
        expected = svc.expected_vram_gb if svc else None
        covered.add(name)
        entries.setdefault(real_box(box), []).append({
            "id": svc.id if svc else None,
            "name": name,
            "deployment": deployment,
            "type": svc.service_type if svc else "",
            "engine": (svc.engine if svc else "") or "",
            "logo_url": _service_logo_url(svc, request) if svc else None,
            "state": st,
            "memory_gb": gpu_gb or expected,
            # measured now / remembered or typed in / nothing known
            "memory_source": "live" if gpu_gb else ("estimate" if expected else None),
            "ram_gb": ram_gb,
            "models": [
                {"id": _model_slug(m), "name": (m.catalog_model.display_name
                                               if m.catalog_model_id else "") or m.name}
                for m in models
            ],
            "latest": _latest(provider.user, svc.service_type, models, request) if svc else [],
        })

    for dep in state.get("deployments") or []:
        name = dep.get("service") or dep.get("name") or ""
        svc = rows.get(name)
        box = (dep.get("box") or box_of_pod.get(name)
               or (svc.manifest_host_id if svc else "") or "")
        if not box:
            continue
        if int(dep.get("desired_replicas") or 0) <= 0:
            st = "parked"
        else:
            st = "running" if int(dep.get("ready_replicas") or 0) > 0 else "starting"
        node = nodes.get(box)
        if st != "parked" and node is not None and not node.get("ready"):
            st = "offline"
        add(box, name, dep.get("name"), st, pods.get((name, box)))

    for name, svc in rows.items():
        # Manifest-only: external endpoints, or no live state at all.
        if name in covered or not svc.is_active or not svc.manifest_host_id:
            continue
        add(svc.manifest_host_id, name, None,
            "external" if state else ("running" if provider.is_online else "offline"), None)

    machines = []
    for box in sorted(set(nodes) | {h for h, row in hosts.items() if row.is_active}):
        if real_box(box) != box:
            continue
        node, host = nodes.get(box) or {}, hosts.get(box)
        gpus = list(host.gpus.all()) if host else []
        ngpu = node.get("gpu") or {}
        devices = ngpu.get("devices") or []
        services = sorted(
            entries.get(box, []),
            key=lambda s: (s["state"] == "parked", -(s["memory_gb"] or 0), s["name"]),
        )
        total = _gib(ngpu.get("vram_total_bytes")) or (
            round(sum(g.vram_gb or 0 for g in gpus), 1) or None)
        has_gpu = bool(total)
        used = _gib(ngpu.get("vram_used_bytes"))
        measured = used is not None or bool(ngpu.get("vram_total_bytes"))
        mem = node.get("memory") or {}
        if not has_gpu:
            total, used = _gib(mem.get("capacity_bytes")), _gib(mem.get("usage_bytes"))
            measured = used is not None
        elif not measured:
            known = [s["memory_gb"] for s in services
                     if s["state"] == "running" and s["memory_gb"]]
            used = round(sum(known), 1) if known else None

        other = {}
        for proc in ngpu.get("processes") or []:
            gb = _gib(proc.get("used_bytes"))
            if proc.get("service") or not gb:
                continue
            label = _pod_label(proc.get("pod")) if proc.get("pod") else (
                (proc.get("process_name") or "unknown").rsplit("/", 1)[-1])
            other[label] = round(other.get(label, 0) + gb, 1)

        free = round(max(total - (used or 0), 0), 1) if total and used is not None else None
        for s in services:
            s["fits"] = (
                s["memory_gb"] <= free
                if s["state"] == "parked" and s["memory_gb"] and free is not None and has_gpu
                else None
            )
        machines.append({
            "id": box,
            "provider_id": provider.id,
            "online": bool(node.get("ready")) if node else (not state and provider.is_online),
            "arch": node.get("architecture") or "",
            "gpu": ({
                "model": (gpus[0].model if gpus else "") or (devices[0].get("model") if devices else "") or "GPU",
                "unified": bool(ngpu.get("unified")),
                "utilization_pct": ngpu.get("util_percent"),
            } if has_gpu else None),
            "memory": {"kind": "gpu" if has_gpu else "ram", "total_gb": total,
                       "used_gb": used, "free_gb": free, "measured": measured},
            "appearance": {
                **((host.appearance or {}) if host else {}),
                **({"picture_url": host.picture.url} if host and host.picture else {}),
            },
            "services": services,
            "other": [{"name": k, "memory_gb": v}
                      for k, v in sorted(other.items(), key=lambda kv: -kv[1])],
        })
    return machines


def _owned_providers(user):
    return Provider.objects.filter(user=user, is_active=True).order_by("id")


class FleetView(APIView):
    """GET the machine map's data. Owner-only: it lists private creations."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .views import _fetch_cluster_state

        out, live = [], True
        for provider in _owned_providers(request.user):
            manifest = getattr(provider, "manifest", None)
            parsed = manifest.parsed if manifest is not None and manifest.is_valid else {}
            state = None
            if (parsed or {}).get("discovery") == "kubernetes":
                key = f"fleet:last-state:{provider.id}"
                missed = f"fleet:unreachable:{provider.id}"
                if not cache.get(missed):
                    state = _fetch_cluster_state(provider)
                if state:
                    cache.set(key, state, LAST_STATE_TTL)
                else:
                    # One missed poll must not turn every machine off on the
                    # map: keep the last picture and say it isn't live.
                    # Dialing a dead agent takes seconds, so don't on every load.
                    cache.add(missed, True, RETRY_AFTER)
                    state, live = cache.get(key), False
            for m in build_fleet(provider, state, request):
                m["can_control"] = bool(
                    provider.cluster_control_enabled and provider.agent_control_token)
                out.append(m)
        return Response({"generated_at": timezone.now(), "live": live, "machines": out})


def _host_for_edit(provider, host_id):
    """The stored row for a machine, made if the manifest never named it (a
    node with no club service is known only from live state)."""
    host = Host.objects.filter(provider=provider, host_id=host_id).first()
    if host is None:
        from .views import _fetch_cluster_state

        known = {n.get("host_id") or n.get("name")
                 for n in ((_fetch_cluster_state(provider) or {}).get("nodes") or [])}
        if host_id not in known:
            return None
        # Inactive: it serves nothing, so it must not join routing or listings.
        host = Host.objects.create(provider=provider, host_id=host_id, is_active=False)
    return host


class FleetMachineView(APIView):
    """PATCH how a machine is drawn; POST/DELETE its own picture."""

    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def _host(self, request, provider_id, host_id):
        provider = get_object_or_404(_owned_providers(request.user), pk=provider_id)
        return _host_for_edit(provider, host_id)

    def patch(self, request, provider_id, host_id):
        host = self._host(request, provider_id, host_id)
        if host is None:
            return Response({"detail": "Unknown machine."}, status=404)
        try:
            host.appearance = clean_appearance(request.data.get("appearance"))
        except ValueError as e:
            return Response({"detail": str(e)}, status=400)
        host.save(update_fields=["appearance", "modified_on"])
        return Response({"appearance": host.appearance})

    def post(self, request, provider_id, host_id):
        from .views import SERVICE_LOGO_MAX_BYTES

        host = self._host(request, provider_id, host_id)
        if host is None:
            return Response({"detail": "Unknown machine."}, status=404)
        upload = request.FILES.get("picture")
        # Raster only: an SVG is served from our own origin and can carry script.
        if upload is None or upload.content_type not in ("image/png", "image/webp", "image/jpeg"):
            return Response({"detail": "Send a PNG, WebP or JPEG as `picture`."}, status=400)
        if upload.size > SERVICE_LOGO_MAX_BYTES:
            return Response({"detail": "Picture too large (max 2 MB)."},
                            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
        if host.picture:
            host.picture.delete(save=False)
        host.picture.save(upload.name, upload, save=False)
        host.appearance = {**(host.appearance or {}), "model": "picture"}
        host.save(update_fields=["picture", "appearance", "modified_on"])
        return Response({"picture_url": host.picture.url, "appearance": host.appearance})

    def delete(self, request, provider_id, host_id):
        host = self._host(request, provider_id, host_id)
        if host is not None and host.picture:
            host.picture.delete(save=False)
            host.picture = None
            host.save(update_fields=["picture", "modified_on"])
        return Response(status=204)


class FleetSetupView(APIView):
    """The look of the map as one JSON file: GET it from one deployment, PUT it
    to another. Machines and services are matched by name, so a file from one
    copy of the club fits any other copy that serves the same cluster."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        machines, sizes = {}, {}
        for p in _owned_providers(request.user):
            for h in p.hosts.all():
                if h.appearance:
                    machines[h.host_id] = h.appearance
            for s in p.services.all():
                if s.expected_vram_gb:
                    sizes[s.name] = s.expected_vram_gb
        return Response({"version": 1, "machines": machines, "expected_memory_gb": sizes})

    def put(self, request):
        machines = request.data.get("machines") or {}
        sizes = request.data.get("expected_memory_gb") or {}
        if not isinstance(machines, dict) or not isinstance(sizes, dict):
            return Response({"detail": "machines and expected_memory_gb must be objects"}, status=400)
        try:
            looks = {k: clean_appearance(v) for k, v in machines.items()}
            sizes = {k: float(v) for k, v in sizes.items()}
            if any(not 0 < v < 10000 for v in sizes.values()):
                raise ValueError("a memory size must be between 0 and 10000 GB")
        except (TypeError, ValueError) as e:
            return Response({"detail": str(e)}, status=400)
        applied, skipped = [], []
        with transaction.atomic():
            providers = list(_owned_providers(request.user))
            for host_id, look in looks.items():
                hits = [h for h in (_host_for_edit(p, host_id) for p in providers) if h]
                for h in hits:
                    h.appearance = look
                    h.save(update_fields=["appearance", "modified_on"])
                (applied if hits else skipped).append(host_id)
            for name, gb in sizes.items():
                n = ProviderService.objects.filter(
                    provider__in=providers, name=name).update(expected_vram_gb=gb)
                (applied if n else skipped).append(name)
        return Response({"applied": applied, "skipped": skipped})
