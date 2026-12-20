#!/usr/bin/env python3
"""Write build metadata + changelog to backend/build_info.json.

Run from anywhere inside the repo *before* ``docker build ./backend``: the
backend image's build context is ./backend, so .git is not available inside
the image. This script captures what the running app needs to answer "exactly
which version am I looking at?" (GET /api/meta/) and the changelog
(GET /api/meta/changelog/).

Stdlib only. Never records author names or emails (the repo is public).

    python3 scripts/build_info.py                # writes backend/build_info.json
    python3 scripts/build_info.py --limit 300 --output /tmp/x.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = REPO / "backend" / "build_info.json"

# `type(scope)!: description` (conventional commits). Scope and ! are optional.
CONVENTIONAL = re.compile(r"^(?P<type>[a-z]+)(?:\((?P<scope>[^)]*)\))?(?P<bang>!)?:\s*(?P<desc>.+)$")
SKIP_CI = re.compile(r"\s*\[skip ci\]\s*", re.IGNORECASE)
# Unit/record separators: cannot appear in commit subjects.
US, RS = "\x1f", "\x1e"


def utc(iso: str) -> str:
    """Normalise a git ISO date to UTC 'Z' (no committer timezone in a public file)."""
    # git prints a bare 'Z' for UTC commits; Python < 3.11 cannot parse that.
    dt = datetime.fromisoformat(iso.strip().replace('Z', '+00:00')).astimezone(timezone.utc).replace(microsecond=0)
    return dt.isoformat().replace("+00:00", "Z")


def git(*args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(REPO), *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def branch_name() -> str:
    # CI checks out a detached HEAD; the runner names the branch in env.
    for var in ("GITHUB_REF_NAME", "CI_COMMIT_BRANCH"):
        if os.environ.get(var):
            return os.environ[var]
    try:
        name = git("rev-parse", "--abbrev-ref", "HEAD")
    except subprocess.CalledProcessError:
        return ""
    return "" if name == "HEAD" else name


def parse_subject(subject: str) -> dict:
    m = CONVENTIONAL.match(subject)
    if not m:
        return {"type": "", "scope": "", "breaking": False, "description": subject}
    return {
        "type": m["type"],
        "scope": (m["scope"] or "").strip(),
        "breaking": bool(m["bang"]),
        "description": m["desc"].strip(),
    }


def changelog(limit: int) -> list[dict]:
    # %h short sha, %cI committer date (strict ISO), %s subject. --no-merges
    # drops merge commits; deploy bumps are filtered below.
    raw = git("log", "--no-merges", f"-{limit * 2}", f"--format=%h{US}%cI{US}%s{RS}")
    entries: list[dict] = []
    seen: set[str] = set()
    for record in raw.split(RS):
        record = record.strip("\n")
        if not record:
            continue
        sha, date, subject = record.split(US, 2)
        date = utc(date)
        if subject.startswith("deploy:") and "[skip ci]" in subject.lower():
            continue
        subject = SKIP_CI.sub(" ", subject).strip()
        # The same change is sometimes cherry-picked onto two lines of history
        # (e.g. forgejo main vs. local integration); show it once.
        key = f"{date[:10]}|{subject}"
        if key in seen:
            continue
        seen.add(key)
        entries.append({"sha": sha, "date": date, "subject": subject, **parse_subject(subject)})
        if len(entries) >= limit:
            break
    return entries


def build_info(limit: int) -> dict:
    sha = git("rev-parse", "HEAD")
    commit_date = utc(git("log", "-1", "--format=%cI"))
    try:
        # Only release-shaped tags (v1.2.3), not ad-hoc backup/bookmark tags.
        tag = git("describe", "--tags", "--abbrev=0", "--match", "v[0-9]*")
    except subprocess.CalledProcessError:
        tag = ""
    # A human version: the latest tag if the repo has one, else calendar
    # version from the commit date (the hash disambiguates same-day builds).
    version = tag or commit_date[:10].replace("-", ".")
    return {
        "version": version,
        "git_sha": sha,
        "git_sha_short": sha[:7],
        "commit_date": commit_date,
        "commit_subject": SKIP_CI.sub(" ", git("log", "-1", "--format=%s")).strip(),
        "branch": branch_name(),
        "built_at": utc(datetime.now(timezone.utc).isoformat()),
        "changelog": changelog(limit),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--limit", type=int, default=300, help="changelog entries to keep")
    args = parser.parse_args()
    try:
        info = build_info(args.limit)
    except Exception as exc:  # noqa: BLE001 - metadata must never break a build
        print(f"build_info: nothing written ({type(exc).__name__}: {exc})", file=sys.stderr)
        return 1
    args.output.write_text(json.dumps(info, indent=1) + "\n")
    print(
        f"build_info: {info['version']} {info['git_sha_short']} "
        f"({len(info['changelog'])} changelog entries) -> {args.output}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
