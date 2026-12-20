"""HTTP API for Endless (PRD 26) under ``/v1/endless``.

Token or session auth, full members only, owner-only: anyone else's run is a
404. The engine is ``endless.py``; these views validate, call it, and shape
the run for the page (the summary for lists, the whole trace for one run).
"""

from django.db.models import Count, Q, Sum
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.permissions import IsFullMember

from . import endless, jobs
from .endless_models import EndlessScene, EndlessStep, EndlessVideo


def _err(message, code=400, kind="invalid_request"):
    return Response({"error": {"message": message, "type": kind}}, status=code)


def _async_off():
    return _err("Async processing is not enabled.", status.HTTP_503_SERVICE_UNAVAILABLE,
                "async_disabled")


def _iso(dt):
    return dt.isoformat() if dt else None


def _asset(a, request):
    if a is None:
        return None
    from .serializers import asset_url

    return {"id": a.public_id, "url": asset_url(a, request)}


def _url(a, request):
    if a is None:
        return None
    from .serializers import asset_url

    return asset_url(a, request)


def _seconds(start, end):
    if not start or not end:
        return None
    return round((end - start).total_seconds(), 2)


def run_summary(run, request, *, scenes_done=None, seconds=None):
    if scenes_done is None:
        agg = run.scenes.filter(status=EndlessScene.DONE).aggregate(n=Count("id"), s=Sum("seconds"))
        scenes_done, seconds = agg["n"], agg["s"]
    st = run.state or {}
    return {
        "id": run.public_id,
        "title": run.title,
        "brief": run.brief,
        "status": run.status,
        "target_scenes": run.target_scenes,
        "scenes_done": scenes_done or 0,
        "seconds": round(float(seconds or 0), 2),
        "cover_url": _url(run.cover, request),
        "film_url": _url(run.film, request),
        "created": _iso(run.created_on),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
        "error": st.get("error") or "",
        "current": endless.current(run),
        "visibility": run.visibility,
        "prompt_version": run.prompt_version,
        "assembling": bool(st.get("assembling")),
    }


def _step(s):
    job = s.job
    return {
        "kind": s.kind,
        "attempt": s.attempt,
        "status": s.status,
        "started_at": _iso(s.started_at),
        "finished_at": _iso(s.finished_at),
        "seconds": _seconds(s.started_at, s.finished_at),
        "request": {"id": job.public_id, "model": job.model_name,
                    "inference_type": job.inference_type, "status": job.status} if job else None,
        "detail": s.detail or {},
    }


def _scene(sc, request):
    return {
        "index": sc.index,
        "status": sc.status,
        "kind": sc.kind or None,
        "boldness": sc.boldness or None,
        "cards": sc.cards or [],
        "look": sc.look or None,
        "options": sc.options or [],
        "picked": sc.picked,
        "draw": sc.draw or None,
        "beat": sc.beat,
        "video_prompt": sc.video_prompt,
        "image_prompt": sc.image_prompt,
        "reference_scenes": sc.reference_scenes or [],
        "start_frame": _asset(sc.start_frame, request),
        "refreshed_from": _asset(sc.refreshed_from, request),
        "clip": _asset(sc.clip, request),
        "last_frame": _asset(sc.last_frame, request),
        "frame_source": sc.frame_source or None,
        "seconds": sc.seconds,
        "error": sc.error,
        "started_at": _iso(sc.started_at),
        "finished_at": _iso(sc.finished_at),
        "created": _iso(sc.created_on),
        "modified": _iso(sc.modified_on),
        "steps": [_step(s) for s in sc.steps.all()],
    }


def run_detail(run, request):
    from django.db.models import Prefetch

    rel = ("start_frame__inference_request", "refreshed_from__inference_request",
           "clip__inference_request", "last_frame__inference_request")
    scenes = list(
        run.scenes.select_related(*rel)
        .prefetch_related(Prefetch("steps", queryset=EndlessStep.objects.select_related("job")))
        .order_by("index")
    )
    done = [s for s in scenes if s.status == EndlessScene.DONE]
    out = run_summary(run, request, scenes_done=len(done),
                      seconds=sum(s.seconds or 0 for s in done))
    st = run.state or {}
    out.update({
        "seed": str(run.seed),
        "settings": run.settings or endless.default_settings(),
        "notes": run.notes or [],
        "events": st.get("events") or [],
        "assembled": st.get("assembled"),
        "assemble_error": st.get("assemble_error") or "",
        "scenes": [_scene(s, request) for s in scenes],
    })
    return out


def _own(request):
    return EndlessVideo.objects.filter(user=request.user).select_related(
        "cover__inference_request", "film__inference_request")


def _get(request, id):
    return _own(request).filter(public_id=id).first()


class EndlessListCreateView(APIView):
    """``GET /v1/endless`` — your runs, newest first (``?limit=``, ``?offset=``).
    ``POST`` — start one (it waits its turn behind your running run)."""

    permission_classes = [IsFullMember]

    def get(self, request):
        try:
            limit = max(1, min(200, int(request.query_params.get("limit", 60))))
            offset = max(0, int(request.query_params.get("offset", 0)))
        except ValueError:
            limit, offset = 60, 0
        qs = _own(request).annotate(
            n_done=Count("scenes", filter=Q(scenes__status=EndlessScene.DONE)),
            s_done=Sum("scenes__seconds", filter=Q(scenes__status=EndlessScene.DONE)),
        ).order_by("-created_on", "-id")
        total = qs.count()
        rows = list(qs[offset:offset + limit])
        data = [run_summary(r, request, scenes_done=r.n_done, seconds=r.s_done) for r in rows]
        nxt = offset + limit if offset + limit < total else None
        return Response({"data": data, "count": total, "next_offset": nxt})

    def post(self, request):
        if not jobs.async_enabled():
            return _async_off()
        body = request.data if isinstance(request.data, dict) else {}
        try:
            run = endless.start(
                request.user, brief=body.get("brief"), title=body.get("title") or "",
                scenes=body.get("scenes", 12), start_image=body.get("start_image") or "",
                seed=body.get("seed"), settings=body.get("settings"),
            )
        except endless.EndlessError as e:
            return _err(str(e))
        run = _get(request, run.public_id)
        return Response(run_detail(run, request), status=status.HTTP_201_CREATED)


class EndlessDefaultsView(APIView):
    """``GET /v1/endless/defaults`` — default settings, dice weights, deck size
    and the models a run would use for you right now."""

    permission_classes = [IsFullMember]

    def get(self, request):
        return Response(endless.defaults_for(request.user))


class EndlessDetailView(APIView):
    """``GET`` the run with its whole trace; ``PATCH`` title / visibility;
    ``DELETE`` stops and deletes it (its requests and media stay)."""

    permission_classes = [IsFullMember]

    def get(self, request, id):
        run = _get(request, id)
        if run is None:
            return _err("Not found.", 404, "not_found")
        return Response(run_detail(run, request))

    def patch(self, request, id):
        from .models import VISIBILITY_VALUES

        run = _get(request, id)
        if run is None:
            return _err("Not found.", 404, "not_found")
        body = request.data if isinstance(request.data, dict) else {}
        unknown = set(body) - {"title", "visibility"}
        if unknown:
            return _err(f"Only title and visibility can be changed (not {', '.join(sorted(unknown))}).")
        if "title" in body:
            title = body.get("title")
            if not isinstance(title, str) or not title.strip() or len(title) > 200:
                return _err("`title` must be 1 to 200 characters.")
            run.title = title.strip()
            run.save(update_fields=["title", "modified_on"])
        if "visibility" in body:
            vis = body.get("visibility")
            if vis not in VISIBILITY_VALUES:
                return _err(f"`visibility` must be one of {', '.join(sorted(VISIBILITY_VALUES))}.")
            if vis == "PUBLIC" and getattr(request.user, "is_anonymous_account", False):
                vis = "UNLISTED"
            endless.set_visibility(run, vis)
        return Response(run_detail(_get(request, id), request))

    def delete(self, request, id):
        run = _get(request, id)
        if run is None:
            return _err("Not found.", 404, "not_found")
        endless.delete(run)
        return Response(status=status.HTTP_204_NO_CONTENT)


class EndlessActionView(APIView):
    """``POST /v1/endless/{id}/<action>`` for extend, steer, pause, resume, stop
    and assemble. Answers with the run (``assemble``: 202)."""

    permission_classes = [IsFullMember]
    action = ""

    def post(self, request, id, action=None):
        action = action or self.action
        run = _get(request, id)
        if run is None:
            return _err("Not found.", 404, "not_found")
        body = request.data if isinstance(request.data, dict) else {}
        if action in ("extend", "resume", "assemble") and not jobs.async_enabled():
            return _async_off()
        try:
            if action == "extend":
                if "scenes" not in body:
                    return _err("`scenes` is required.")
                endless.extend(run, body.get("scenes"))
            elif action == "steer":
                endless.steer(run, body.get("text"))
            elif action == "pause":
                endless.pause(run)
            elif action == "resume":
                endless.resume(run)
            elif action == "stop":
                endless.stop(run)
            elif action == "assemble":
                endless.request_assemble(run, body.get("music") or "")
                return Response(run_detail(_get(request, id), request),
                                status=status.HTTP_202_ACCEPTED)
            else:
                return _err("Unknown action.", 404, "not_found")
        except endless.EndlessError as e:
            conflict = action in ("pause", "resume", "stop") or "no finished clips" in str(e)
            return _err(str(e), 409 if conflict else 400, "conflict" if conflict else "invalid_request")
        return Response(run_detail(_get(request, id), request))
