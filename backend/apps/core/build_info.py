"""Build metadata + changelog, read back from ``build_info.json``.

CI runs ``scripts/build_info.py`` in the repo before ``docker build ./backend``,
which writes ``backend/build_info.json`` into the build context (.git is not in
the image). Locally compose bind-mounts ./backend, so running the script once
makes the same data show up in dev.

When the file is missing we try ``git`` (works for bare checkouts with git on
PATH; not inside the compose container, where .git isn't mounted) and
otherwise return what we have. Cheap: the JSON is parsed once and re-read only
when its mtime changes, so regenerating it in dev needs no restart.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings

# When this process started. With one deploy = one rollout of fresh pods this
# is "when this replica came up", which is not necessarily when the build was
# deployed (pods restart, nodes reboot). The UI therefore treats built_at —
# the moment CI produced the image, i.e. right before the rollout — as the
# "deployed" time, and only falls back to started_at when there is no build
# metadata (local dev without build_info.json).
STARTED_AT = datetime.now(timezone.utc).replace(microsecond=0)

_lock = threading.Lock()
_cache: dict = {"key": None, "data": None}


def _path() -> Path:
    return Path(settings.BUILD_INFO_PATH)


def _from_git() -> dict:
    """Best-effort fallback when there is no build_info.json."""
    try:
        out = subprocess.run(
            ["git", "-C", str(settings.BASE_DIR), "log", "-1", "--format=%H%x1f%cI"],
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return {}
    if not out:
        return {}
    sha, date = out.split("\x1f", 1)
    try:
        date = datetime.fromisoformat(date).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except ValueError:
        pass
    return {"git_sha": sha, "git_sha_short": sha[:7], "commit_date": date}


def load() -> dict:
    """The parsed build metadata (possibly empty). Never raises."""
    path = _path()
    try:
        key = (str(path), os.stat(path).st_mtime_ns)
    except OSError:
        key = (str(path), None)
    with _lock:
        if _cache["key"] == key and _cache["data"] is not None:
            return _cache["data"]
        data: dict = {}
        if key[1] is not None:
            try:
                data = json.loads(path.read_text())
                if not isinstance(data, dict):
                    data = {}
            except (OSError, ValueError):
                data = {}
        if not data:
            data = _from_git()
        _cache["key"], _cache["data"] = key, data
        return data


def clear_cache() -> None:
    with _lock:
        _cache["key"], _cache["data"] = None, None


def changelog() -> list[dict]:
    entries = load().get("changelog") or []
    return entries if isinstance(entries, list) else []
