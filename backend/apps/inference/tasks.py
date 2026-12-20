"""Celery tasks for the async job queue (PRD 10).

Thin wrappers around ``apps.inference.jobs`` / ``apps.inference.workflows``:
- ``dispatch_queued`` — the beat tick that claims due jobs and starts a worker
  task for each, and advances any workflow runs that are ready.
- ``run_job`` — runs one claimed job (the worker).
- ``reap_stuck_jobs`` — reclaims jobs stranded by a dead worker.

All scheduling state lives in Postgres, so a worker/broker restart loses no
work; these tasks just move it forward.
"""
import logging

from celery import shared_task

logger = logging.getLogger("django")


@shared_task(name="apps.inference.tasks.run_job")
def run_job(ir_id):
    from . import jobs
    jobs.run_job(ir_id)


@shared_task(name="apps.inference.tasks.generate_chat_title")
def generate_chat_title(thread_id):
    """Generate an AI title for a saved chat thread (off the request path)."""
    from . import chat_threads
    try:
        chat_threads.generate_thread_title(thread_id)
    except Exception:
        logger.exception("generate_chat_title failed for thread %s", thread_id)


@shared_task(name="apps.inference.tasks.name_song")
def name_song(song_id):
    """Title a finished song (client-supplied title, else one LLM call)."""
    from . import covers
    try:
        covers.name_song(song_id)
    except Exception:
        logger.exception("name_song failed for %s", song_id)


@shared_task(name="apps.inference.tasks.dispatch_queued")
def dispatch_queued(limit=50):
    """Claim queued jobs that can start now and fan a ``run_job`` task out for
    each, then nudge workflow runs whose steps are newly ready."""
    from . import jobs, workflows

    claimed = jobs.dispatch_due_jobs(limit=limit)
    for ir_id in claimed:
        run_job.delay(ir_id)
    workflows.advance_ready_runs()
    return len(claimed)


@shared_task(name="apps.inference.tasks.reap_stuck_jobs")
def reap_stuck_jobs():
    from . import jobs
    return jobs.reap_stuck_jobs()


# --- Endless (PRD 26) ----------------------------------------------------------


@shared_task(name="apps.inference.tasks.advance_endless")
def advance_endless(run_id):
    """Do the next small things for one Endless run (never waits on a GPU)."""
    from . import endless
    endless.advance(run_id)


@shared_task(name="apps.inference.tasks.endless_tick")
def endless_tick():
    """Beat safety net: start queued runs whose turn came, re-advance quiet ones."""
    from . import endless
    return endless.tick()


@shared_task(name="apps.inference.tasks.assemble_endless")
def assemble_endless(run_id, music_asset_id=None):
    """Join an Endless run's clips into one film (optionally over a song)."""
    from . import endless
    endless.assemble(run_id, music_asset_id)


@shared_task(name="apps.inference.tasks.process_segment")
def process_segment(segment_id):
    """Run the narration pipeline (clean → ASR → trim → grade) on one segment's
    selected take, off the request path (PRD 12 V3)."""
    from . import narration
    from .models import Segment

    seg = Segment.objects.filter(id=segment_id).select_related("episode").first()
    if seg is not None:
        try:
            narration.process_segment(seg)
        except Exception:
            logger.exception("process_segment task failed for segment %s", segment_id)
            seg.status = Segment.STATUS_ERROR
            seg.save(update_fields=["status", "modified_on"])


@shared_task(name="apps.inference.tasks.regenerate_segment")
def regenerate_segment(segment_id, text_override=None, seed=None):
    """Generate a fresh take for a segment and run the full pipeline on it."""
    from . import narration
    from .models import Segment

    seg = Segment.objects.filter(id=segment_id).select_related("episode").first()
    if seg is not None:
        try:
            narration.regenerate_segment(seg, text_override=text_override, seed=seed)
        except Exception:
            logger.exception("regenerate_segment task failed for segment %s", segment_id)
            seg.status = Segment.STATUS_ERROR
            seg.save(update_fields=["status", "modified_on"])


@shared_task(name="apps.inference.tasks.produce_episode")
def produce_episode(episode_id, force=False, attempts=None, accept=None):
    """Narration autopilot for a whole episode (take -> clean -> ASR -> trim ->
    grade -> retake while the grade is poor)."""
    from . import narration
    from .models import Episode

    ep = Episode.objects.filter(id=episode_id).first()
    if ep is not None:
        narration.produce_episode(ep, force=force, attempts=attempts, accept=accept)


@shared_task(name="apps.inference.tasks.produce_segment")
def produce_segment(segment_id, attempts=None, accept=None, explore=False, seeds=None):
    """Autopilot for one segment, or (``explore``) audition several seeds."""
    from . import narration
    from .models import Segment

    seg = Segment.objects.filter(id=segment_id).select_related("episode").first()
    if seg is not None:
        try:
            narration.produce_segment(seg, attempts=attempts, accept=accept,
                                      explore=explore, seeds=seeds)
        except Exception:
            logger.exception("produce_segment task failed for segment %s", segment_id)
            seg.status = Segment.STATUS_ERROR
            seg.save(update_fields=["status", "modified_on"])


@shared_task(name="apps.inference.tasks.narrate_episode")
def narrate_episode(episode_id):
    """"Narrate this" from start to finish (read, plan, voice, mix)."""
    from . import narrate
    from .models import Episode

    ep = Episode.objects.filter(id=episode_id).select_related("user", "voice_sample").first()
    if ep is not None:
        narrate.run(ep)
