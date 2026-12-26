"""The machine map: /api/inference/fleet/ joins live state with stored rows."""
import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from apps.inference.fleet import clean_appearance
from apps.inference.models import (
    Gpu, Host, InferenceRequest, Provider, ProviderModel, ProviderService, ServiceManifest,
)

pytestmark = pytest.mark.django_db
GIB = 1024 ** 3
URL = "/api/inference/fleet/"

STATE = {
    "nodes": [
        {"name": "tower", "ready": True, "architecture": "amd64",
         "memory": {"capacity_bytes": 64 * GIB, "usage_bytes": 20 * GIB},
         "gpu": {"vram_total_bytes": 24 * GIB, "vram_used_bytes": 14 * GIB, "util_percent": 3,
                 "processes": [
                     {"used_bytes": 10 * GIB, "service": "pics", "pod": "pics-1"},
                     {"used_bytes": 4 * GIB, "pod": "vector-db-5d7576d98c-j8mbz"}]}},
        {"name": "spare", "ready": True,
         "memory": {"capacity_bytes": 8 * GIB, "usage_bytes": 2 * GIB}},
        {"name": "dark", "ready": False, "memory": {"capacity_bytes": 8 * GIB}},
    ],
    "pods": [
        {"service": "pics", "host_id": "tower", "phase": "Running", "ready": True,
         "gpu_vram_used_bytes": 10 * GIB},
        {"service": "talk", "host_id": "spare", "phase": "Running", "ready": True,
         "memory_usage_bytes": GIB},
        {"service": "hush", "host_id": "dark", "phase": "Running", "ready": False},
    ],
    "deployments": [
        {"name": "pics", "service": "pics", "box": "tower", "desired_replicas": 1, "ready_replicas": 1},
        {"name": "songs", "service": "songs", "box": "tower", "desired_replicas": 0},
        {"name": "big", "service": "big", "box": "tower", "desired_replicas": 0},
        # Pinned without the box label: only its pod says where it runs.
        {"name": "talk", "service": "talk", "desired_replicas": 1, "ready_replicas": 1},
        {"name": "hush", "service": "hush", "desired_replicas": 1, "ready_replicas": 0},
    ],
}


@pytest.fixture
def owner(django_user_model):
    return django_user_model.objects.create_user(email="fleet@example.com", password="x")


@pytest.fixture
def provider(owner):
    p = Provider.objects.create(
        user=owner, name="lab", tailnet_hostname="lab", is_active=True)
    ServiceManifest.objects.create(
        provider=p, raw_yaml="", parsed={"discovery": "kubernetes", "hosts": []}, is_valid=True)
    tower = Host.objects.create(provider=p, host_id="tower")
    Gpu.objects.create(host=tower, index=0, model="RTX", vram_gb=24)

    def svc(name, kind, model, **kw):
        s = ProviderService.objects.create(
            provider=p, name=name, service_type=kind, manifest_host_id=kw.pop("box", "tower"), **kw)
        ProviderModel.objects.create(
            provider=p, service=s, name=model, is_active=s.is_active)

    svc("pics", "image", "pics-1")
    svc("songs", "music", "songs-1", is_active=False, expected_vram_gb=8)
    svc("big", "llm", "big-1", is_active=False, expected_vram_gb=20)
    svc("talk", "tts", "talk-1", box="")
    svc("clips", "video", "clips-1", box="external-clips")
    cache.set(f"cluster_state:{p.id}", STATE, 60)
    return p


@pytest.fixture
def client(owner):
    c = APIClient()
    c.force_authenticate(owner)
    return c


def machines(client):
    return {m["id"]: m for m in client.get(URL).json()["machines"]}


def test_needs_sign_in():
    assert APIClient().get(URL).status_code in (401, 403)


def test_other_members_see_none_of_it(provider, django_user_model):
    c = APIClient()
    c.force_authenticate(django_user_model.objects.create_user(email="o@example.com", password="x"))
    assert c.get(URL).json()["machines"] == []


def test_memory_parked_services_and_unmanaged_programs(client, provider):
    tower = machines(client)["tower"]
    assert tower["memory"] == {
        "kind": "gpu", "total_gb": 24.0, "used_gb": 14.0, "free_gb": 10.0, "measured": True}
    by = {s["name"]: s for s in tower["services"]}
    assert (by["pics"]["state"], by["pics"]["memory_gb"], by["pics"]["memory_source"]) == (
        "running", 10.0, "live")
    # Parked services keep their type and size, and say whether they fit.
    assert (by["songs"]["state"], by["songs"]["type"], by["songs"]["fits"]) == ("parked", "music", True)
    assert by["big"]["fits"] is False
    assert tower["other"] == [{"name": "vector-db", "memory_gb": 4.0}]


def test_cpu_only_and_offline_machines_are_listed(client, provider):
    m = machines(client)
    assert m["spare"]["gpu"] is None and m["spare"]["memory"]["kind"] == "ram"
    assert m["spare"]["services"][0]["name"] == "talk"
    assert m["dark"]["online"] is False
    assert m["dark"]["services"][0]["state"] == "offline"


def test_measured_size_is_remembered(client, provider):
    machines(client)
    assert provider.services.get(name="pics").expected_vram_gb == 10.0


def test_latest_results_are_the_owners_own(client, provider, owner, django_user_model):
    other = django_user_model.objects.create_user(email="x@example.com", password="x")
    for user, prompt in ((owner, "a boat"), (other, "a secret")):
        InferenceRequest.objects.create(
            user=user, provider=provider, model_name="pics-1", inference_type="IMAGE",
            status="PROCESSED", payload={"prompt": prompt})
    pics = next(s for s in machines(client)["tower"]["services"] if s["name"] == "pics")
    assert [c["text"] for c in pics["latest"]] == ["a boat"]


def test_external_endpoint_can_live_on_a_machine(client, provider):
    assert "external-clips" not in machines(client)  # no such host row yet
    Host.objects.create(provider=provider, host_id="external-clips",
                        appearance={"attached_to": "tower"})
    m = machines(client)
    assert "external-clips" not in m
    assert next(s for s in m["tower"]["services"] if s["name"] == "clips")["state"] == "external"


def test_edit_a_machine(client, provider):
    url = f"/api/inference/fleet/machines/{provider.id}/tower/"
    look = {"model": "tower", "panel": "open", "color": "#101014", "junk": 1}
    r = client.patch(url, {"appearance": look}, format="json")
    assert r.json()["appearance"] == {"model": "tower", "panel": "open", "color": "#101014"}
    assert client.patch(url, {"appearance": {"color": "red"}}, format="json").status_code == 400
    # A machine known only from live state gets a row that serves nothing.
    ok = client.patch(url.replace("tower", "spare"), {"appearance": {"model": "laptop"}}, format="json")
    assert ok.status_code == 200 and not Host.objects.get(host_id="spare").is_active
    assert client.patch(url.replace("tower", "nope"), {"appearance": {}}, format="json").status_code == 404


def test_cannot_edit_someone_elses_machine(provider, django_user_model):
    c = APIClient()
    c.force_authenticate(django_user_model.objects.create_user(email="o@example.com", password="x"))
    r = c.patch(f"/api/inference/fleet/machines/{provider.id}/tower/", {"appearance": {}}, format="json")
    assert r.status_code == 404


def test_setup_round_trip(client, provider):
    setup = {"machines": {"tower": {"model": "tower", "panel": "glass"}, "gone": {"model": "mini"}},
             "expected_memory_gb": {"songs": 12.5}}
    r = client.put(URL + "setup/", setup, format="json").json()
    assert sorted(r["applied"]) == ["songs", "tower"] and r["skipped"] == ["gone"]
    got = client.get(URL + "setup/").json()
    assert got["machines"] == {"tower": {"model": "tower", "panel": "glass"}}
    assert got["expected_memory_gb"]["songs"] == 12.5


def test_appearance_must_be_an_object():
    with pytest.raises(ValueError):
        clean_appearance("tower")


def test_a_missed_reading_keeps_the_last_picture(client, provider):
    assert client.get(URL).json()["live"] is True
    cache.delete(f"cluster_state:{provider.id}")
    data = client.get(URL).json()
    assert data["live"] is False
    tower = next(m for m in data["machines"] if m["id"] == "tower")
    assert tower["online"] and tower["memory"]["used_gb"] == 14


def test_unreachable_agent_is_not_dialed_on_every_load(client, provider, monkeypatch):
    calls = []
    cache.delete(f"cluster_state:{provider.id}")
    monkeypatch.setattr("apps.inference.views._fetch_cluster_state", lambda p: calls.append(p.id))
    assert client.get(URL).json()["live"] is False
    assert client.get(URL).json()["live"] is False
    assert len(calls) == 1
