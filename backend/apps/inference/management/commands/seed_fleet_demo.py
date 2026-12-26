"""Give the design-test user a believable fleet for the machine map (dev-only).

    manage.py seed_design_data && manage.py seed_fleet_demo

Four desktops and laptops, one unified-memory box, one machine that is off:
running, parked, external and unmanaged programs, with recent results taken
from what ``seed_design_data`` made. Safe to run again.
"""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError

from apps.inference.fleet import RESULT_TYPES
from apps.inference.models import (
    Gpu, Host, InferenceRequest, Provider, ProviderModel, ProviderService, ServiceManifest,
)

from .seed_design_data import DESIGNBOT_EMAIL

GIB = 1024 ** 3
# host: (total GB, gpu model or None, look, services, other programs)
# service: (name, type, model, GB, running)
MACHINES = {
    "oak": (24, "NVIDIA GeForce RTX 4090", {"model": "tower", "color": "#1d2027", "panel": "open"}, [
        ("flux", "image", "black-forest-labs/flux-3-klein", 19.5, True)], []),
    "elm": (24, "NVIDIA GeForce RTX 4090", {"model": "tower", "color": "#1d2027", "panel": "glass"}, [
        ("trellis", "mesh", "microsoft/trellis.2-4b", 16, False)],
        [("rag-embed", 4.6), ("rag-rerank", 3.9), ("milvus", 1.4)]),
    "ash": (24, "NVIDIA GeForce RTX 4090", {"model": "tower", "color": "#f2f3f5", "panel": "glass"}, [
        ("dia", "tts", "nari-labs/dia-1.6b", 9.7, True), ("ltx", "video", "lightricks/ltx-2.5", 22, False)], []),
    "ember": (121.7, "NVIDIA GB10", {"model": "slab"}, [
        ("mistral", "llm", "mistralai/mistral-5-nano", 76.1, True),
        ("nemotron-asr", "stt", "nvidia/nemotron-asr-streaming", 4.1, True),
        ("ace-step", "music", "ace-step/ace-step-1.5", 24, False),
        ("qwen-image", "image", "qwen/qwen-image-2.1", 32, False)], [("embedding-encoder", 14.2)]),
    "swift": (24.5, "NVIDIA GeForce RTX 5090 Laptop GPU", {"model": "laptop"}, [
        ("magpie", "tts", "nvidia/magpie-tts-multilingual", 13.4, True)], []),
    "wren": (16, None, {"model": "laptop"}, [("piper", "tts", "rhasspy/piper", 0.6, True)], []),
    "moss": (8, None, {"model": "laptop"}, [("nano-tts", "tts", "nano-edge-tts", 0.4, True)], []),
}
OFF = {"moss"}


class Command(BaseCommand):
    help = __doc__

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Design fixtures are for development only.")
        user = get_user_model().objects.filter(email=DESIGNBOT_EMAIL).first()
        if not user:
            raise CommandError("Run seed_design_data first.")
        provider, _ = Provider.objects.update_or_create(
            user=user, name="demo-fleet", defaults={"tailnet_hostname": "demo-fleet", "is_active": True})
        ServiceManifest.objects.update_or_create(
            provider=provider, defaults={"raw_yaml": "", "is_valid": True,
                                         "parsed": {"discovery": "kubernetes", "hosts": []}})
        state = {"nodes": [], "pods": [], "deployments": []}
        for name, (total, gpu, look, services, other) in MACHINES.items():
            up = name not in OFF
            host, _ = Host.objects.update_or_create(
                provider=provider, host_id=name, defaults={"appearance": look})
            if gpu:
                Gpu.objects.update_or_create(host=host, index=0, defaults={"model": gpu, "vram_gb": total})
            used = 0.8
            procs = [{"used_bytes": int(gb * GIB), "pod": f"{n}-5d7576d98c-j8mbz"} for n, gb in other]
            for svc, kind, model, gb, on in services:
                row, _ = ProviderService.objects.update_or_create(
                    provider=provider, name=svc,
                    defaults={"service_type": kind, "manifest_host_id": name, "is_active": on,
                              "expected_vram_gb": gb})
                pm, _ = ProviderModel.objects.update_or_create(
                    provider=provider, name=model, defaults={"service": row, "is_active": on})
                state["deployments"].append({"name": svc, "service": svc, "box": name,
                                             "desired_replicas": int(on), "ready_replicas": int(on and up)})
                self.borrow(user, kind, model)
                if not on:
                    continue
                used += gb
                key = "gpu_vram_used_bytes" if gpu else "memory_usage_bytes"
                state["pods"].append({"service": svc, "host_id": name, "phase": "Running",
                                      "ready": up, key: int(gb * GIB)})
                procs.append({"used_bytes": int(gb * GIB), "service": svc, "pod": f"{svc}-0"})
            used += sum(gb for _, gb in other)
            node = {"name": name, "ready": up, "memory": {
                "capacity_bytes": int(total * GIB), "usage_bytes": int((used if not gpu else 9) * GIB)}}
            if gpu and up:
                node["gpu"] = {"vram_total_bytes": int(total * GIB), "vram_used_bytes": int(used * GIB),
                               "util_percent": 4, "processes": procs}
            state["nodes"].append(node)
        cache.set(f"cluster_state:{provider.id}", state, 30 * 86400)
        self.stdout.write(self.style.SUCCESS(f"Seeded {len(MACHINES)} machines."))

    def borrow(self, user, kind, model):
        """Point some of this type's seeded results at the demo model."""
        rows = InferenceRequest.objects.filter(
            user=user, inference_type__in=RESULT_TYPES.get(kind, []), status="PROCESSED")
        if not rows.filter(model_name=model).exists():
            ids = rows.exclude(model_name__in=self.demo_models()).order_by(
                "-created_on").values_list("id", flat=True)[:3]
            InferenceRequest.objects.filter(id__in=list(ids)).update(model_name=model)

    @staticmethod
    def demo_models():
        return [svc[2] for m in MACHINES.values() for svc in m[3]]
