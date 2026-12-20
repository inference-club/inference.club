"""/api/meta/ and /api/meta/changelog/ read build_info.json (apps.core.build_info)."""

import json
import os

import pytest

from apps.core import build_info

SAMPLE = {
    "version": "2026.12.20",
    "git_sha": "e4f7435ee2ce6747eaed8dc4190f542caff44269",
    "git_sha_short": "e4f7435",
    "commit_date": "2026-12-20T12:27:41Z",
    "commit_subject": "feat(core): build metadata",
    "branch": "main",
    "built_at": "2026-12-20T15:00:00Z",
    "changelog": [
        {"sha": "aaaaaaa", "date": "2026-12-20T10:00:00Z", "subject": "feat(ui): a",
         "type": "feat", "scope": "ui", "breaking": False, "description": "a"},
        {"sha": "bbbbbbb", "date": "2026-12-19T10:00:00Z", "subject": "fix: b",
         "type": "fix", "scope": "", "breaking": False, "description": "b"},
        {"sha": "ccccccc", "date": "2026-12-18T10:00:00Z", "subject": "docs(api): c",
         "type": "docs", "scope": "api", "breaking": False, "description": "c"},
    ],
}


@pytest.fixture
def info_file(tmp_path, settings):
    path = tmp_path / "build_info.json"
    path.write_text(json.dumps(SAMPLE))
    settings.BUILD_INFO_PATH = str(path)
    build_info.clear_cache()
    yield path
    build_info.clear_cache()


@pytest.fixture
def no_info_file(tmp_path, settings, monkeypatch):
    settings.BUILD_INFO_PATH = str(tmp_path / "missing.json")
    settings.APP_VERSION = "dev"
    settings.GIT_SHA = ""
    # No git either (as inside the compose container).
    monkeypatch.setattr(build_info, "_from_git", lambda: {})
    build_info.clear_cache()
    yield
    build_info.clear_cache()


def test_meta_reads_build_info(client, info_file, settings):
    settings.APP_VERSION = "e4f7435ee2ce"
    settings.DEPLOY_ENV = "homelab"
    body = client.get("/api/meta/").json()
    assert body["version"] == "2026.12.20"
    assert body["image_tag"] == "e4f7435ee2ce"
    assert body["git_sha"] == "e4f7435"
    assert body["git_sha_full"] == SAMPLE["git_sha"]
    assert body["commit_date"] == SAMPLE["commit_date"]
    assert body["built_at"] == SAMPLE["built_at"]
    assert body["branch"] == "main"
    assert body["env"] == "homelab"
    assert body["started_at"].endswith("Z")


def test_meta_without_build_info_falls_back(client, no_info_file):
    resp = client.get("/api/meta/")
    assert resp.status_code == 200
    body = resp.json()
    assert body["version"] == "dev"
    assert body["image_tag"] == ""
    assert body["git_sha"] == ""
    assert body["commit_date"] is None
    assert body["built_at"] is None
    assert body["started_at"]


def test_meta_uses_git_fallback(client, tmp_path, settings, monkeypatch):
    settings.BUILD_INFO_PATH = str(tmp_path / "missing.json")
    settings.APP_VERSION = "dev"
    monkeypatch.setattr(
        build_info, "_from_git",
        lambda: {"git_sha": "f" * 40, "git_sha_short": "fffffff", "commit_date": "2026-12-01T00:00:00Z"},
    )
    build_info.clear_cache()
    body = client.get("/api/meta/").json()
    build_info.clear_cache()
    assert body["git_sha"] == "fffffff"
    assert body["commit_date"] == "2026-12-01T00:00:00Z"


def test_changelog_lists_entries(client, info_file):
    body = client.get("/api/meta/changelog/").json()
    assert body["git_sha"] == "e4f7435"
    assert body["count"] == 3
    assert [e["sha"] for e in body["entries"]] == ["aaaaaaa", "bbbbbbb", "ccccccc"]


def test_changelog_limit_and_type(client, info_file):
    assert client.get("/api/meta/changelog/?limit=1").json()["count"] == 1
    assert client.get("/api/meta/changelog/?limit=junk").json()["count"] == 3
    assert client.get("/api/meta/changelog/?limit=0").json()["count"] == 1
    body = client.get("/api/meta/changelog/?type=feat,docs").json()
    assert [e["type"] for e in body["entries"]] == ["feat", "docs"]
    assert body["total"] == 2


def test_changelog_empty_without_build_info(client, no_info_file):
    body = client.get("/api/meta/changelog/").json()
    assert body == {"git_sha": "", "count": 0, "total": 0, "entries": []}


def test_reload_on_file_change(client, info_file):
    assert client.get("/api/meta/").json()["git_sha"] == "e4f7435"
    data = dict(SAMPLE, git_sha_short="1234567", git_sha="1234567" + "0" * 33)
    info_file.write_text(json.dumps(data))
    # Force a distinct mtime even on coarse-resolution filesystems.
    st = os.stat(info_file)
    os.utime(info_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    assert client.get("/api/meta/").json()["git_sha"] == "1234567"
