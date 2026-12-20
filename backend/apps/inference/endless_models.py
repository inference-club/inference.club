"""Endless (PRD 26): a video that continues itself, one clip at a time.

Three tables, kept out of ``models.py`` so this feature touches the shared
model module with a single import line. The engine that fills them lives in
``endless.py``; the prompts in ``endless_prompts.py``.

This module imports nothing from ``models.py`` (foreign keys are by name) so it
can be imported from anywhere in that file without a circular import.
"""

import secrets

from django.conf import settings
from django.db import models

from apps.core.models import BaseModel


def _public_id() -> str:
    # Same shape as models.generate_public_id (kept local, see module doc).
    return secrets.token_urlsafe(8)


class EndlessVideo(BaseModel):
    """One run: a brief, a target number of scenes and everything it made.

    ``status`` is the run's place in the member's queue: one run per member is
    ``running`` at a time, the rest wait as ``queued`` in the order they were
    made. ``state`` holds the short event log, the error text and the count of
    failed scenes in a row; ``notes`` the steering notes in the order given.
    """

    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPED = "stopped"
    DONE = "done"
    ERROR = "error"
    STATUS_CHOICES = [
        (QUEUED, "Queued"),
        (RUNNING, "Running"),
        (PAUSED, "Paused"),
        (STOPPED, "Stopped"),
        (DONE, "Done"),
        (ERROR, "Error"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="endless_videos"
    )
    public_id = models.CharField(
        max_length=24, unique=True, null=True, blank=True, editable=False
    )
    title = models.CharField(max_length=200, blank=True, default="")
    brief = models.TextField()
    status = models.CharField(
        max_length=10, choices=STATUS_CHOICES, default=QUEUED, db_index=True
    )
    target_scenes = models.PositiveIntegerField(default=12)
    # 64-bit; every dice draw of every scene is derived from it.
    seed = models.BigIntegerField(default=0)
    settings = models.JSONField(default=dict, blank=True)
    prompt_version = models.CharField(max_length=32, blank=True, default="")
    notes = models.JSONField(default=list, blank=True)
    state = models.JSONField(default=dict, blank=True)
    film = models.ForeignKey(
        "inference.MediaAsset", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    cover = models.ForeignKey(
        "inference.MediaAsset", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    # Who may see the frames and the film this run makes (the run page itself
    # is owner-only). Validated against the shared visibility values in the API.
    visibility = models.CharField(max_length=12, blank=True, default="UNLISTED")
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = "inference"
        ordering = ["-created_on"]
        indexes = [
            models.Index(fields=["user", "status", "created_on"], name="endless_user_status_idx"),
        ]

    def __str__(self):
        return f"EndlessVideo {self.public_id} ({self.status})"

    def save(self, *args, **kwargs):
        if not self.public_id:
            self.public_id = _public_id()
        super().save(*args, **kwargs)


class EndlessScene(BaseModel):
    """One clip of a run and the trace of how it was decided."""

    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    STATUS_CHOICES = [
        (PENDING, "Pending"),
        (RUNNING, "Running"),
        (DONE, "Done"),
        (FAILED, "Failed"),
    ]

    video = models.ForeignKey(EndlessVideo, on_delete=models.CASCADE, related_name="scenes")
    index = models.PositiveIntegerField()
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default=PENDING)
    kind = models.CharField(max_length=10, blank=True, default="")
    boldness = models.CharField(max_length=8, blank=True, default="")
    cards = models.JSONField(default=list, blank=True)
    look = models.JSONField(default=dict, blank=True)
    options = models.JSONField(default=list, blank=True)
    picked = models.IntegerField(null=True, blank=True)
    draw = models.JSONField(default=dict, blank=True)
    beat = models.TextField(blank=True, default="")
    video_prompt = models.TextField(blank=True, default="")
    image_prompt = models.TextField(blank=True, default="")
    reference_scenes = models.JSONField(default=list, blank=True)
    start_frame = models.ForeignKey(
        "inference.MediaAsset", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    refreshed_from = models.ForeignKey(
        "inference.MediaAsset", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    clip = models.ForeignKey(
        "inference.MediaAsset", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    last_frame = models.ForeignKey(
        "inference.MediaAsset", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    frame_source = models.CharField(max_length=10, blank=True, default="")
    seconds = models.FloatField(null=True, blank=True)
    error = models.TextField(blank=True, default="")
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = "inference"
        ordering = ["index"]
        constraints = [
            models.UniqueConstraint(fields=["video", "index"], name="endless_scene_unique_index"),
        ]

    def __str__(self):
        return f"EndlessScene {self.video_id}#{self.index} ({self.status})"


class EndlessStep(BaseModel):
    """One piece of work inside a scene. Model calls carry their async job;
    the last-frame grab runs on the worker and has none."""

    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"

    scene = models.ForeignKey(EndlessScene, on_delete=models.CASCADE, related_name="steps")
    kind = models.CharField(max_length=12)
    attempt = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(max_length=8, default=RUNNING)
    job = models.ForeignKey(
        "inference.InferenceRequest", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="endless_steps",
    )
    detail = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = "inference"
        ordering = ["id"]

    def __str__(self):
        return f"EndlessStep {self.kind}#{self.attempt} ({self.status})"
