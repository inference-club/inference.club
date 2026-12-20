"""Cross-cutting operational endpoints: liveness and build/version metadata.

These are deliberately dependency-light and unauthenticated so they can back
container health probes (k8s liveness) and let the frontend display which
build/environment it's talking to (the git-tag / image-tag surfaced per the
home-lab deploy work). Values come from build_info.json (written in CI
before the image build) and env vars set at deploy time.
"""

from django.conf import settings
from django.db import connections
from django.db.utils import Error as DBError
from django.http import JsonResponse

from . import build_info


def healthz(request):
    """Liveness probe. Intentionally does NO I/O (no DB/cache/network) so it
    stays green whenever the process is up and can serve requests — readiness
    of downstream deps is a separate concern (see readyz)."""
    return JsonResponse({"status": "ok"})


def readyz(request):
    """Readiness probe: can this replica actually serve traffic? Checks the
    database is reachable. k8s should route to the pod only when this is 200;
    a 503 here (DB down / not yet migrated) sheds traffic without killing the
    pod the way a failed liveness probe would."""
    checks = {}
    ok = True
    try:
        with connections["default"].cursor() as cursor:
            cursor.execute("SELECT 1")
        checks["database"] = "ok"
    except DBError:
        checks["database"] = "error"
        ok = False
    return JsonResponse(
        {"status": "ready" if ok else "not-ready", "checks": checks},
        status=200 if ok else 503,
    )


def meta(request):
    """Public build/version metadata. Powers the version chip in the UI and
    answers "exactly which build am I looking at?".

    Build fields come from build_info.json (written by scripts/build_info.py
    in CI before the image build; see apps/core/build_info.py), with the
    deploy-time env vars as fallbacks:

    - ``version``: latest ``v*`` tag, else calendar version of the commit
      (``2026.12.20``); falls back to APP_VERSION ("dev" locally).
    - ``image_tag``: APP_VERSION as set by the deploy pipeline, if any.
    - ``git_sha`` / ``git_sha_full``: the built commit (short / full).
    - ``commit_date``, ``commit_subject``, ``branch``: about that commit.
    - ``built_at``: when CI built the image. We use this as the "deployed"
      time: images are built immediately before the rollout and nothing
      records the rollout itself.
    - ``started_at``: when this backend process started (a restart moves it,
      so it is not the deploy time; useful to spot a stale/restarted pod).
    - ``env``: which deployment this is (local / homelab / cloud).
    """
    info = build_info.load()
    full_sha = info.get("git_sha") or settings.GIT_SHA
    image_tag = settings.APP_VERSION if settings.APP_VERSION != "dev" else ""
    return JsonResponse(
        {
            "name": "inference.club",
            "version": info.get("version") or settings.APP_VERSION,
            "image_tag": image_tag,
            "git_sha": (info.get("git_sha_short") or full_sha)[:7],
            "git_sha_full": full_sha,
            "commit_date": info.get("commit_date") or None,
            "commit_subject": info.get("commit_subject") or "",
            "branch": info.get("branch") or "",
            "built_at": info.get("built_at") or None,
            "started_at": build_info.STARTED_AT.isoformat().replace("+00:00", "Z"),
            "env": settings.DEPLOY_ENV,
        }
    )


CHANGELOG_DEFAULT_LIMIT = 300
CHANGELOG_MAX_LIMIT = 1000


def changelog(request):
    """Public changelog: recent commits of the running build, newest first.

    ``?limit=N`` caps the number of entries (default 300, max 1000);
    ``?type=feat`` (repeatable or comma-separated) keeps only those types.
    """
    try:
        limit = int(request.GET.get("limit", CHANGELOG_DEFAULT_LIMIT))
    except (TypeError, ValueError):
        limit = CHANGELOG_DEFAULT_LIMIT
    limit = max(1, min(limit, CHANGELOG_MAX_LIMIT))

    entries = build_info.changelog()
    types = {t for v in request.GET.getlist("type") for t in v.split(",") if t}
    if types:
        entries = [e for e in entries if e.get("type") in types]

    info = build_info.load()
    return JsonResponse(
        {
            "git_sha": (info.get("git_sha_short") or info.get("git_sha") or settings.GIT_SHA)[:7],
            "count": len(entries[:limit]),
            "total": len(entries),
            "entries": entries[:limit],
        }
    )
