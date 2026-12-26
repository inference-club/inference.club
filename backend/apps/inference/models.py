import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import BaseModel

from .endless_models import EndlessScene, EndlessStep, EndlessVideo  # noqa: F401  (PRD 26)

# How long after the last successful proxy / probe a provider stays "online"
# without any new evidence. Two minutes leaves room for occasional latency
# spikes without flapping the UI.
PROVIDER_LAST_SEEN_WINDOW = timedelta(seconds=120)


# --- Content visibility (see docs/prd/01-content-sharing.md) -----------------
# One axis shared by InferenceRequest and Collection. The owner always sees
# their own content regardless of level.
#
#   PUBLIC   — anyone (even logged-out); listed on the owner's public profile.
#   UNLISTED — anyone with the link (the unguessable share_token); NOT listed
#              on the public profile or in network listings.
#   PRIVATE  — any signed-in inference.club member; not listed publicly.
#   SECRET   — only the owner ("Only me").
VISIBILITY_PUBLIC = "PUBLIC"
VISIBILITY_UNLISTED = "UNLISTED"
VISIBILITY_PRIVATE = "PRIVATE"
VISIBILITY_SECRET = "SECRET"
VISIBILITY_CHOICES = (
    (VISIBILITY_PUBLIC, "Public"),
    (VISIBILITY_UNLISTED, "Unlisted"),
    (VISIBILITY_PRIVATE, "Members only"),
    (VISIBILITY_SECRET, "Only me"),
)
VISIBILITY_VALUES = {c[0] for c in VISIBILITY_CHOICES}
# New content defaults to unlisted unless the owner picked another default.
DEFAULT_VISIBILITY = VISIBILITY_UNLISTED
# Uploaded media (and any standalone MediaAsset not bound to a request) defaults
# to owner-only — "private by default" in the sense the user means it (see
# docs/prd/17-user-uploaded-media.md §4). SECRET, not PRIVATE, because PRIVATE in
# this vocabulary means "any full member"; an upload should start out visible to
# nobody but its owner.
DEFAULT_ASSET_VISIBILITY = VISIBILITY_SECRET


def generate_share_token() -> str:
    """An unguessable, URL-safe token used to resolve a request by link, so
    UNLISTED/PRIVATE content can't be enumerated via the sequential PK."""
    return secrets.token_urlsafe(16)


def generate_public_id() -> str:
    """Short, opaque, URL-safe public identifier shown in the UI/URLs instead
    of the sequential PK, so users never see "the Nth request". Unlike
    share_token this is *not* a capability — visibility is still enforced — it
    just hides the auto-increment ordering."""
    return secrets.token_urlsafe(8)


def _is_member_viewer(user) -> bool:
    """Authenticated full member. Guest/passcode accounts don't qualify for
    the PRIVATE ("members only") tier — they see what the public sees, plus
    their own content."""
    return bool(
        user is not None
        and getattr(user, "is_authenticated", False)
        and not getattr(user, "is_anonymous_account", False)
    )


def visible_list_q(user) -> Q:
    """A ``Q`` selecting requests that may appear in *listings* (the
    network-wide feed, profiles). UNLISTED and SECRET are deliberately
    excluded — they're reachable only by direct link/owner. Direct access
    (by token or PK) uses ``InferenceRequest.is_visible_to`` instead, which is
    more permissive for the link case."""
    if _is_member_viewer(user):
        return Q(user=user) | Q(
            visibility__in=[VISIBILITY_PUBLIC, VISIBILITY_PRIVATE]
        )
    if user is not None and getattr(user, "is_authenticated", False):
        # Anonymous account: own content + PUBLIC only.
        return Q(user=user) | Q(visibility=VISIBILITY_PUBLIC)
    return Q(visibility=VISIBILITY_PUBLIC)


# Access-policy values shared by Provider (machine-level) and ProviderService
# (service-level) gating. A non-owner must clear BOTH gates to route a request.
ACCESS_PRIVATE = "PRIVATE"  # only the owner
ACCESS_AUTHENTICATED = "AUTHENTICATED"  # any signed-in inference.club member
ACCESS_RESTRICTED = "RESTRICTED"  # an explicit GitHub-username allowlist
ACCESS_POLICY_CHOICES = (
    (ACCESS_PRIVATE, "Only me"),
    (ACCESS_AUTHENTICATED, "Any inference.club member"),
    (ACCESS_RESTRICTED, "Specific GitHub users"),
)


def policy_grants(policy, allowed_github_users, github_login) -> bool:
    """Evaluate an access policy for a *non-owner*. The owner-always-allowed
    check lives at each call site; this only judges the policy itself."""
    if policy == ACCESS_AUTHENTICATED:
        return True
    if policy == ACCESS_RESTRICTED:
        if not github_login:
            return False
        allowed = {u.strip().lower() for u in (allowed_github_users or [])}
        return github_login.strip().lower() in allowed
    return False  # PRIVATE


class Provider(BaseModel):
    """A user-owned agent reachable over the inference.club Tailscale network.

    The agent registers once via POST /api/inference/agent/register/, gets a
    Tailscale auth key, and joins the tailnet. The server reaches it by its
    tailnet hostname (e.g. ``club-host-17``) on ``agent_port``.
    """

    # Shared access-policy values, aliased onto the class for convenient
    # ``Provider.ACCESS_*`` references (mirrors ProviderService).
    ACCESS_PRIVATE = ACCESS_PRIVATE
    ACCESS_AUTHENTICATED = ACCESS_AUTHENTICATED
    ACCESS_RESTRICTED = ACCESS_RESTRICTED

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="providers",
    )
    name = models.CharField(max_length=128)
    tailnet_hostname = models.CharField(
        max_length=255,
        blank=True,
        help_text="Tailscale MagicDNS hostname inside the inference.club tailnet "
        "(e.g. 'club-host-17'). Empty until the agent has registered. Kept as a "
        "human-readable label; the dial target is tailnet_addr when set.",
    )
    tailnet_addr = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="The agent's actual tailnet IP, reported on its heartbeat once "
        "it has joined (e.g. '100.68.155.114'). Preferred dial target: it routes "
        "straight over WireGuard via the SOCKS proxy, so it's immune to MagicDNS "
        "hostname drift when a node rejoins and Tailscale uniquifies its name "
        "(club-host-1 → club-host-1-1). Falls back to tailnet_hostname when empty.",
    )
    agent_port = models.PositiveIntegerField(default=443)
    accepting_requests = models.BooleanField(
        default=True,
        help_text="Kill switch — when False the node is excluded from routing "
        "for everyone (including the owner), so it serves no inference.",
    )
    # Machine-level access gate. Independent of accepting_requests (the kill
    # switch that stops the node serving *anyone*, owner included): this decides
    # which OTHER members may route to this node at all. It's combined with each
    # service's own policy — a non-owner must clear both gates. Defaults to
    # AUTHENTICATED so the per-service policy stays the effective gate until the
    # owner deliberately tightens the whole machine.
    access_policy = models.CharField(
        max_length=16,
        choices=ACCESS_POLICY_CHOICES,
        default=ACCESS_AUTHENTICATED,
    )
    allowed_github_users = models.JSONField(
        default=list,
        blank=True,
        help_text="GitHub usernames allowed when access_policy is RESTRICTED.",
    )
    registered_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Bumped on every successful proxied request and every "
        "successful liveness probe.",
    )
    is_active = models.BooleanField(default=True)
    # --- Cluster control center (PRD 21) ---
    # Owner opt-in. When True, this provider's cluster is exposed in the control
    # center where the owner (and only the owner) can park/unpark (scale 0<->1)
    # its inference services. Default off — read-only telemetry is unaffected by
    # this flag; it gates the operational surface, not the viz.
    cluster_control_enabled = models.BooleanField(
        default=False,
        help_text="Owner opt-in: expose this cluster in the control center for "
        "park/unpark of inference services (PRD 21).",
    )
    # Shared secret presented to the agent (as a Bearer) to authorize park/unpark
    # (PRD 21). Must equal the agent's AGENT_CONTROL_TOKEN. Empty means this
    # instance can read the cluster but not actuate it — the safe default.
    agent_control_token = models.CharField(
        max_length=128,
        blank=True,
        default="",
        help_text="Bearer secret for the agent's scale endpoint; must match the "
        "agent's AGENT_CONTROL_TOKEN. Empty = read-only, no actuation (PRD 21).",
    )

    class Meta:
        ordering = ["-created_on"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "name"], name="unique_provider_name_per_user"
            )
        ]

    def __str__(self):
        return f"{self.user_id}:{self.name}"

    @property
    def dial_host(self) -> str:
        """The host the backend connects to over the tailnet SOCKS proxy.

        Prefers the agent-reported tailnet IP (``tailnet_addr``), which the
        SOCKS proxy routes straight over WireGuard — no MagicDNS lookup, so it
        survives Tailscale renaming the node on rejoin. Falls back to the short
        MagicDNS hostname for older agents that don't report their IP yet.

        We don't use the FQDN (``host.<tailnet>.ts.net``): there's no TLS to
        validate (the agent serves plain HTTP and WireGuard already encrypts the
        wire), and the userspace SOCKS5 resolver doesn't reliably resolve FQDNs.
        """
        return self.tailnet_addr or self.tailnet_hostname

    @property
    def tailnet_base_url(self) -> str:
        host = self.dial_host
        if not host:
            return ""
        return f"http://{host}:{self.agent_port}/v1"

    @property
    def healthz_url(self) -> str:
        host = self.dial_host
        if not host:
            return ""
        return f"http://{host}:{self.agent_port}/healthz"

    @property
    def is_online(self) -> bool:
        if not self.is_active or not self.dial_host:
            return False
        if self.last_seen_at is None:
            return False
        return timezone.now() - self.last_seen_at <= PROVIDER_LAST_SEEN_WINDOW

    def grants_access_to(self, user, github_login: str | None) -> bool:
        """Whether ``user`` may route to *any* service on this node, per the
        machine-level policy. The owner always can; otherwise the policy
        decides. (The accepting_requests kill switch is enforced separately, at
        the routing query level.)"""
        if self.user_id == getattr(user, "id", None):
            return True
        return policy_grants(self.access_policy, self.allowed_github_users, github_login)


class ServiceAction(BaseModel):
    """Audit row for one control-center actuation (PRD 21): who parked/unparked
    which Deployment, when, and whether it took. Append-only; the control center
    renders these as a live action feed, and it's the record of "who last touched
    this" alongside the annotation the agent stamps on the Deployment itself."""

    ACTION_PARK = "park"
    ACTION_UNPARK = "unpark"
    ACTION_CHOICES = ((ACTION_PARK, "Park"), (ACTION_UNPARK, "Unpark"))

    RESULT_OK = "ok"
    RESULT_FAILED = "failed"
    RESULT_CHOICES = ((RESULT_OK, "OK"), (RESULT_FAILED, "Failed"))

    provider = models.ForeignKey(
        Provider, on_delete=models.CASCADE, related_name="service_actions"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="service_actions",
    )
    deployment = models.CharField(max_length=255)
    service = models.CharField(max_length=255, blank=True, default="")
    box = models.CharField(max_length=64, blank=True, default="")
    action = models.CharField(max_length=16, choices=ACTION_CHOICES)
    replicas = models.PositiveSmallIntegerField()
    result = models.CharField(max_length=16, choices=RESULT_CHOICES)
    detail = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-created_on"]

    def __str__(self):
        return f"{self.action} {self.deployment} → {self.replicas} ({self.result})"


def host_picture_upload_to(instance, filename: str) -> str:
    """A machine's own picture. Shares the logos' public prefix: both are
    marks shown on cards, never private media."""
    import uuid

    safe = (filename or "machine").rsplit("/", 1)[-1][:120]
    return f"service_logo/{instance.provider_id}/{uuid.uuid4().hex}/{safe}"


class Host(BaseModel):
    """A physical machine (node) in a provider's home cluster — long-lived, like
    the PC it represents. Mirrored from the manifest's ``hosts[]`` and keyed by
    ``(provider, host_id)`` (the operator-chosen manifest id every request and
    service already references). Hosts removed from a later manifest are
    soft-deactivated (``is_active=False``) rather than deleted, so the
    generations that ran on them keep a stable, navigable home.
    """

    provider = models.ForeignKey(
        Provider, on_delete=models.CASCADE, related_name="hosts"
    )
    host_id = models.CharField(
        max_length=255,
        help_text="The manifest host id (e.g. 'a1', 'spark'); the join key that "
        "services and requests reference.",
    )
    hostname = models.CharField(max_length=255, blank=True, default="")
    address = models.CharField(max_length=255, blank=True, default="")
    notes = models.TextField(blank=True, default="")
    is_active = models.BooleanField(
        default=True,
        help_text="False once the host disappears from the latest manifest "
        "(kept for history rather than deleted).",
    )
    # How the machine map draws this machine: model, color, side panel, glow,
    # label (see fleet.clean_appearance). Set in the UI, so a manifest upload
    # never touches it. Empty = guessed from the GPU.
    appearance = models.JSONField(default=dict, blank=True)
    picture = models.ImageField(
        upload_to=host_picture_upload_to, max_length=512, blank=True, null=True,
        help_text="Optional picture, used when appearance.model is 'picture'.",
    )
    # Node-level access gate. Sits between the cluster (Provider) gate and the
    # per-service gate: locks a single physical machine (e.g. a DGX Spark) so a
    # non-owner can't route to ANY service on it, whatever that service's own
    # policy. Defaults to AUTHENTICATED so the node imposes no extra restriction
    # until the owner tightens it.
    access_policy = models.CharField(
        max_length=16,
        choices=ACCESS_POLICY_CHOICES,
        default=ACCESS_AUTHENTICATED,
    )
    allowed_github_users = models.JSONField(
        default=list,
        blank=True,
        help_text="GitHub usernames allowed when access_policy is RESTRICTED.",
    )

    # Shared access-policy values, aliased for convenient ``Host.ACCESS_*`` refs.
    ACCESS_PRIVATE = ACCESS_PRIVATE
    ACCESS_AUTHENTICATED = ACCESS_AUTHENTICATED
    ACCESS_RESTRICTED = ACCESS_RESTRICTED

    class Meta:
        ordering = ["host_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "host_id"], name="unique_host_per_provider"
            )
        ]

    def __str__(self):
        return f"{self.provider}/{self.host_id}"

    def grants_access_to(self, user, github_login: str | None) -> bool:
        """Whether ``user`` may route to any service on this physical node, per
        the node-level policy. The owner always can; otherwise the policy
        decides."""
        if self.provider.user_id == getattr(user, "id", None):
            return True
        return policy_grants(self.access_policy, self.allowed_github_users, github_login)


class Gpu(BaseModel):
    """One physical GPU on a Host. A node may have several (``index`` 0-based).
    Declared in the manifest as a host's ``gpu`` (singular, with ``count``) or a
    ``gpus[]`` list; a singular ``gpu{count:N}`` expands to N rows so each device
    is independently addressable and linkable.
    """

    host = models.ForeignKey(Host, on_delete=models.CASCADE, related_name="gpus")
    index = models.PositiveSmallIntegerField(
        default=0, help_text="0-based device index on the host."
    )
    vendor = models.CharField(max_length=32, blank=True, default="")
    model = models.CharField(
        max_length=255, blank=True, default="",
        help_text="GPU model name, e.g. 'NVIDIA GeForce RTX 4090'.",
    )
    vram_gb = models.FloatField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["index"]
        constraints = [
            models.UniqueConstraint(
                fields=["host", "index"], name="unique_gpu_index_per_host"
            )
        ]

    def __str__(self):
        return f"{self.host}/gpu{self.index}:{self.model or self.vendor or '?'}"


def service_logo_upload_to(instance, filename: str) -> str:
    """Storage key for a service's uploaded logo:
    ``service_logo/<provider_id>/<uuid>/<filename>``.

    The ``service_logo/`` prefix routes the object to the PUBLIC bucket (see
    ``backend.storage._public_prefixes``) so the logo serves directly to
    browsers like any other public media. The UUID segment makes every upload a
    fresh, immutable key (no overwrite races, long-lived cache)."""
    import uuid

    safe = (filename or "logo").rsplit("/", 1)[-1][:120]
    return f"service_logo/{instance.provider_id}/{uuid.uuid4().hex}/{safe}"


class ProviderService(BaseModel):
    """One OpenAI-compatible service exposed by a provider's agent (e.g. a
    vLLM or LM Studio instance), mirrored from the uploaded manifest's
    ``hosts[].services[]``. Services are the unit of access control: an
    operator decides, per service, who in inference.club may route to it.

    Keyed by ``(provider, name)`` — the manifest guarantees service ``name``
    is unique within an agent. Re-uploading a manifest upserts by name and
    *preserves* the operator's access settings.
    """

    # What kind of inference the service provides — the *what*, orthogonal to
    # ``engine`` (the *how*). Drives which /v1 endpoint a request may route to:
    # an STT (transcription) request never lands on an LLM service and vice
    # versa. Declared in the manifest as ``services[].type``; defaults to
    # ``llm`` so every existing manifest stays valid.
    TYPE_LLM = "llm"
    TYPE_STT = "stt"
    TYPE_TTS = "tts"
    TYPE_IMAGE = "image"
    TYPE_MESH = "mesh"
    TYPE_MUSIC = "music"
    TYPE_VIDEO = "video"
    # --- media pipeline service types (PRD 12) ---
    # Authorable + routable today; a provider serves them by declaring the type
    # in its manifest. Until one does, steps using them queue (like any modality
    # with no provider). Runners are deferred — the agent-side handlers are the
    # remaining work.
    TYPE_SCRAPE = "scrape"  # URL → document (Firecrawl), `scrape` node
    TYPE_RENDER = "render"  # images+audio+subs → video (FFmpeg), `compose` node
    TYPE_AUDIO_ENHANCE = "audio-enhance"  # denoise/clean (StudioVoice), `clean` node
    SERVICE_TYPE_CHOICES = (
        (TYPE_LLM, "Language model"),
        (TYPE_STT, "Speech to text"),
        (TYPE_TTS, "Text to speech"),
        (TYPE_IMAGE, "Image generation"),
        (TYPE_MESH, "Image to 3D"),
        (TYPE_MUSIC, "Music generation"),
        (TYPE_VIDEO, "Video generation"),
        (TYPE_SCRAPE, "Web scrape"),
        (TYPE_RENDER, "Video compose"),
        (TYPE_AUDIO_ENHANCE, "Audio enhancement"),
    )

    # Who may route inference requests to this service. The values are shared
    # with Provider (machine-level gating); aliased here so the existing
    # ``ProviderService.ACCESS_*`` references keep working.
    ACCESS_PRIVATE = ACCESS_PRIVATE  # only the owner (default; preserves prior behavior)
    ACCESS_AUTHENTICATED = ACCESS_AUTHENTICATED  # any signed-in inference.club member
    ACCESS_RESTRICTED = ACCESS_RESTRICTED  # an explicit GitHub-username allowlist
    ACCESS_POLICY_CHOICES = ACCESS_POLICY_CHOICES

    provider = models.ForeignKey(
        Provider, on_delete=models.CASCADE, related_name="services"
    )
    name = models.CharField(max_length=255)
    # The raw manifest host id (the join key). Kept as the manifest-truth string;
    # the normalized link is `host` below, resolved from it at sync time.
    manifest_host_id = models.CharField(
        max_length=255, blank=True, help_text="Manifest host id (the join key)."
    )
    host = models.ForeignKey(
        "Host", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="services",
    )
    engine = models.CharField(max_length=64, blank=True)
    service_type = models.CharField(
        max_length=16, choices=SERVICE_TYPE_CHOICES, default=TYPE_LLM
    )
    declared_features = models.JSONField(
        default=list,
        blank=True,
        help_text="Operator-declared capabilities of THIS deployment, from the "
        "manifest's services[].features (e.g. ['timestamps'] when an STT "
        "service is served with a ForcedAligner so verbose_json returns word "
        "timings). Per-deployment because the same model may or may not expose "
        "a feature depending on how it was launched.",
    )
    is_active = models.BooleanField(
        default=True,
        help_text="False when the service is no longer present in the latest manifest.",
    )
    access_policy = models.CharField(
        max_length=16, choices=ACCESS_POLICY_CHOICES, default=ACCESS_PRIVATE
    )
    allowed_github_users = models.JSONField(
        default=list,
        blank=True,
        help_text="GitHub usernames allowed when access_policy is RESTRICTED.",
    )
    # --- Async queue capacity (see docs/prd/10-async-jobs-and-workflows.md) ---
    # How many *queued* (async) jobs this service may run at once. Declared in
    # the manifest as services[].max_concurrent; defaults to 1 (safe for a
    # single-GPU box). Does not gate synchronous, user-blocking requests.
    max_concurrent = models.PositiveIntegerField(default=1)
    # Optional named pool this service draws slots from. Services sharing a
    # resource_group within one provider contend for a single ResourceGroup
    # slot budget — this is how "two services on one GPU, only one at a time"
    # is expressed (declared in the manifest's services[].resource_group).
    resource_group = models.CharField(max_length=64, blank=True, default="")
    # --- Cluster control center (PRD 21) ---
    # Expected GPU memory (GiB) this service consumes when running. Powers the
    # "will it fit?" preflight while the service is PARKED — a parked service
    # runs no pod and reports 0 live VRAM, so the fleet needs an estimate to
    # decide whether unparking it onto a box will land. Manually settable;
    # auto-learned from observed peak over time (V3). Null until known.
    expected_vram_gb = models.FloatField(
        null=True,
        blank=True,
        help_text="Expected GPU memory (GiB) when running; drives the fit "
        "preflight while parked. Auto-learned from observed peak (PRD 21).",
    )
    # Manifest box ids this service is allowed to run on (e.g. ['a2', 'a3']).
    # Empty means "home box only" (its current nodeSelector box). Bounded in
    # reality by architecture (spark arm64 vs a1-a3 amd64) and where the model
    # weights live (node-local hostPath cache vs replicated Longhorn RWX — which
    # is why dia can run on both a2 and a3). Declared for now; auto-derived from
    # arch + weight availability later (PRD 21 V2).
    candidate_boxes = models.JSONField(
        default=list,
        blank=True,
        help_text="Manifest box ids this service can run on (arch + weight "
        "availability). Empty = home box only (PRD 21).",
    )
    # Operator-uploaded brand logo for this service, shown on machine cards and
    # the cluster scene in place of the engine-derived glyph. Set via the
    # dashboard (not the manifest), so the manifest re-upsert in
    # ``sync_provider_models_from_manifest`` deliberately leaves it untouched —
    # uploading a logo survives every subsequent manifest upload.
    logo = models.ImageField(
        upload_to=service_logo_upload_to,
        max_length=512,
        blank=True,
        null=True,
        help_text="Optional custom logo; falls back to the engine glyph.",
    )

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "name"], name="unique_service_name_per_provider"
            )
        ]

    def __str__(self):
        return f"{self.provider}/{self.name}"

    def grants_access_to(self, user, github_login: str | None) -> bool:
        """Whether ``user`` (whose GitHub handle is ``github_login``) may route
        to this service. The owner always can; otherwise the request must clear
        every gate in turn: the cluster (Provider), the physical node (Host, if
        the service is linked to one), and finally this service's own policy."""
        if self.provider.user_id == getattr(user, "id", None):
            return True
        if not self.is_active:
            return False
        # Cluster gate, then node gate, then the service-level policy.
        if not self.provider.grants_access_to(user, github_login):
            return False
        if self.host_id and not self.host.grants_access_to(user, github_login):
            return False
        return policy_grants(self.access_policy, self.allowed_github_users, github_login)


def slugify_model_id(value: str) -> str:
    """Normalize an HF repo id or served model name into the public, poolable
    model slug. Lowercasing is what collapses the *same* model served by many
    providers (and case variants of one id) into a single catalog entry, e.g.
    ``Qwen/Qwen3-30B-A3B`` → ``qwen/qwen3-30b-a3b``."""
    return (value or "").strip().lower()


class CatalogModel(BaseModel):
    """A logical model in the network catalog, identified by its HuggingFace
    repo id (or, for custom fine-tunes, a provider-declared name).

    Many ``ProviderModel`` deployments — across different providers, with
    different context windows / configs — point at one ``CatalogModel``. That
    pooling is what lets "the same model" aggregate into shared capacity
    instead of fragmenting into one catalog entry per provider.

    ``slug`` is the public model id callers pass to ``/v1`` (the lowercased HF
    id). Richer metadata (modalities, native context, recommended serving
    profile) is filled in by later phases; Phase 0 establishes identity +
    pooling only.
    """

    slug = models.CharField(max_length=255, unique=True)
    hf_repo_id = models.CharField(max_length=255, blank=True)
    display_name = models.CharField(max_length=255, blank=True)
    is_custom = models.BooleanField(
        default=False,
        help_text="True for models with no HuggingFace repo "
        "(custom fine-tunes / local-only weights).",
    )
    # --- Capabilities, declared by the operator in the agent manifest --------
    # (modalities default from the service type when a model omits them). The
    # native context length is the declared ceiling; the live-probed
    # ProviderModel.served_context_len takes precedence when present.
    native_context_length = models.PositiveIntegerField(
        null=True, blank=True, help_text="Declared context-window ceiling."
    )
    input_modalities = models.JSONField(default=list, blank=True)
    output_modalities = models.JSONField(default=list, blank=True)
    supported_features = models.JSONField(
        default=list, blank=True, help_text="e.g. ['reasoning', 'tools']."
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Operator-declared extras (e.g. recommended serving profile).",
    )

    class Meta:
        ordering = ["slug"]

    def __str__(self):
        return self.slug

    @property
    def hf_url(self) -> str:
        return f"https://huggingface.co/{self.hf_repo_id}" if self.hf_repo_id else ""


class ProviderModel(BaseModel):
    """An LLM model an agent reports it can serve — i.e. one *deployment* of a
    CatalogModel by a specific provider."""

    provider = models.ForeignKey(
        Provider, on_delete=models.CASCADE, related_name="models"
    )
    service = models.ForeignKey(
        ProviderService,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="models",
        help_text="The service that serves this model, when known from the "
        "manifest. Models discovered only via live /v1/models stay unlinked "
        "and remain owner-only.",
    )
    # ``name`` is the *served* id — the exact string this provider's backend
    # answers to (and what we forward upstream). It stays the per-provider key.
    name = models.CharField(max_length=255)
    hf_repo_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="The HuggingFace repo id this deployment serves, when "
        "declared (e.g. 'Qwen/Qwen3-30B-A3B'). Drives the catalog slug / "
        "pooling. Blank for live-discovered or custom models.",
    )
    catalog_model = models.ForeignKey(
        "CatalogModel",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="deployments",
        help_text="The logical catalog model this deployment serves. Many "
        "providers' deployments share one CatalogModel — that pooling is what "
        "aggregates capacity for a model across the network.",
    )
    context_window = models.PositiveIntegerField(null=True, blank=True)
    # The served context window (vLLM's max_model_len), probed live from the
    # running server by the agent and reported via /v1/models. This is the
    # *real* per-deployment limit; surfaces ahead of the catalog's HF-derived
    # native length, and falls back to it (then blank) when unknown.
    served_context_len = models.PositiveIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Operator-set overrides for the OpenRouter-style model "
        "catalog (e.g. name, quantization, context_length, max_output_length, "
        "input/output_modalities, supported_features, "
        "supported_sampling_parameters). The linked catalog model + defaults "
        "fill the rest.",
    )

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "name"], name="unique_model_name_per_provider"
            )
        ]

    def __str__(self):
        return f"{self.provider}/{self.name}"


def link_catalog_model(pm) -> "CatalogModel":
    """Point ``pm`` (a ProviderModel) at the right CatalogModel, creating or
    upgrading it from the declared HF id (preferred) or the served name.

    Sets ``pm.catalog_model`` but does NOT save ``pm`` — the caller persists.
    Returns the catalog model.
    """
    hf = (pm.hf_repo_id or "").strip()
    slug = slugify_model_id(hf or pm.name)
    catalog, _created = CatalogModel.objects.get_or_create(
        slug=slug,
        defaults={
            "hf_repo_id": hf,
            "display_name": hf or pm.name,
            "is_custom": not hf,
        },
    )
    # Upgrade a previously-custom entry once we learn its HF id.
    if hf and (catalog.is_custom or not catalog.hf_repo_id):
        catalog.hf_repo_id = hf
        catalog.is_custom = False
        if not catalog.display_name:
            catalog.display_name = hf
        catalog.save(
            update_fields=["hf_repo_id", "is_custom", "display_name", "modified_on"]
        )
    pm.catalog_model = catalog
    return catalog


class ServiceManifest(BaseModel):
    """The operator's description of their home network — hosts, GPUs, and
    LLM services running on each host.

    Uploaded by the agent via PUT /api/inference/agent/manifest/. Bound
    OneToOne to a Provider, looked up by ``(user, agent.name)``. Both the
    raw YAML and the parsed JSON are stored: parsed is what the UI renders,
    raw is what the operator wrote (so the dashboard can show it back to
    them verbatim).

    Manifests that fail server-side validation are still persisted with
    ``is_valid=False`` and a list of errors, so the dashboard can show
    "your manifest is broken, here's why" instead of "no manifest yet."
    """

    provider = models.OneToOneField(
        "Provider",
        on_delete=models.CASCADE,
        related_name="manifest",
    )
    schema_version = models.PositiveSmallIntegerField(default=1)
    raw_yaml = models.TextField(
        help_text="The YAML the operator wrote, stored verbatim for re-display."
    )
    parsed = models.JSONField(
        help_text="Validated structured form. UI renders from this; "
        "no YAML parser runs in the browser."
    )
    uploaded_at = models.DateTimeField(auto_now=True)
    is_valid = models.BooleanField(default=True)
    validation_errors = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self):
        return f"manifest for {self.provider}"


class ManifestRevision(BaseModel):
    """Append-only history of a provider's valid manifests (PRD 07 V3,
    story mode). ServiceManifest is OneToOne — only the latest survives — so
    time-scrubbing needs its own table. A revision is recorded on every
    accepted upload whose ``parsed`` differs from the previous revision (the
    agent re-pushes on restart; identical bodies would just be noise).

    Only valid manifests are recorded: history is "what the cluster looked
    like", not "what the operator mistyped".
    """

    provider = models.ForeignKey(
        Provider,
        on_delete=models.CASCADE,
        related_name="manifest_revisions",
    )
    schema_version = models.PositiveSmallIntegerField(default=1)
    parsed = models.JSONField()
    uploaded_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["uploaded_at"]

    def __str__(self):
        return f"manifest revision {self.id} for {self.provider}"

    @classmethod
    def record(cls, provider, parsed, schema_version=1):
        """Append a revision unless it matches the provider's latest one.
        Returns the revision or None when skipped as a duplicate."""
        latest = cls.objects.filter(provider=provider).order_by("-uploaded_at").first()
        if latest is not None and latest.parsed == parsed:
            return None
        return cls.objects.create(
            provider=provider, parsed=parsed, schema_version=schema_version
        )


class InferenceRequest(BaseModel):
    INFERENCE_TYPES = (
        ("LLM", "Language Model"),
        ("STT", "Speech to Text"),
        ("IMAGE", "Image Generation"),
        ("VIDEO", "Video Generation"),
        ("TTS", "Text to Speech"),
        ("MESH", "Image to 3D"),
        ("MUSIC", "Music Generation"),
        ("VOICE", "Voice Cloning"),
        # --- media pipeline (PRD 12); runners deferred to the agent ---
        ("SCRAPE", "Web Scrape"),
        ("RENDER", "Video Compose"),
        ("ENHANCE", "Audio Enhancement"),
        ("EFFECT", "Audio Effect"),  # pedalboard chain over audio, on the API's CPU
    )

    STATUS_CHOICES = (
        ("REQUESTED", "Requested"),
        ("QUEUED", "Queued"),
        ("PROCESSING", "Processing"),
        ("PROCESSED", "Processed"),
        ("FAILED", "Failed"),
        ("CANCELED", "Canceled"),
        ("SAVED", "Saved"),
    )
    # Terminal states an async job can't leave (the dispatcher ignores them).
    TERMINAL_STATUSES = ("PROCESSED", "FAILED", "CANCELED")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="inference_requests",
    )
    provider = models.ForeignKey(
        Provider,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="inference_requests",
    )
    # Where it ran, snapshotted at dispatch — the durable replacement for
    # resolving host/GPU from dispatch_meta + manifest JSON at serialize time.
    # Both SET_NULL so soft-deactivating a host never deletes its generations.
    host = models.ForeignKey(
        "Host", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="inference_requests",
    )
    gpu = models.ForeignKey(
        "Gpu", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="inference_requests",
    )
    model_name = models.CharField(max_length=255, blank=True, default="")
    inference_type = models.CharField(max_length=32, choices=INFERENCE_TYPES)
    payload = models.JSONField()
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default="REQUESTED"
    )
    results = models.JSONField(null=True, blank=True)
    latency_ms = models.PositiveIntegerField(null=True, blank=True)
    # Time to first token (streamed requests only) — an OpenRouter-style
    # performance signal. Throughput is derived from completion_tokens and
    # (latency_ms - ttft_ms).
    ttft_ms = models.PositiveIntegerField(null=True, blank=True)
    # Token usage, mirrored from the response's `usage` for cheap aggregation
    # (leaderboard, quotas) without parsing the results JSON. Null when the
    # provider didn't report usage (e.g. streamed without stream_options).
    prompt_tokens = models.PositiveIntegerField(null=True, blank=True)
    completion_tokens = models.PositiveIntegerField(null=True, blank=True)
    total_tokens = models.PositiveIntegerField(null=True, blank=True)
    # Audio metering for non-text modalities (STT, later TTS) — the analogue of
    # token counts for audio. Mirrored from the response's ``usage.seconds`` (or
    # the probed input-audio duration) for cheap aggregation without parsing
    # the results JSON. Null for LLM requests.
    audio_seconds = models.FloatField(null=True, blank=True)
    # Image metering — how many images this request produced. The analogue of
    # tokens/seconds for image generation; null for non-image requests.
    image_count = models.PositiveIntegerField(null=True, blank=True)

    # --- Async queue / jobs (see docs/prd/10-async-jobs-and-workflows.md) ----
    # An async job IS an InferenceRequest created in QUEUED state and run later
    # by a worker when a capacity slot frees up — same row, same finalization
    # as a synchronous request. These fields are inert for sync requests
    # (is_async=False), so the live inference path is unchanged.
    is_async = models.BooleanField(default=False, db_index=True)
    # The routing service type the dispatcher resolves a provider against
    # (e.g. "image"); blank means the LLM path (no restriction).
    job_service_type = models.CharField(max_length=16, blank=True, default="")
    queued_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    # The dispatcher skips the job until this time — used for retry backoff.
    run_after = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=3)
    # Higher priority dispatches first; ties broken by queued_at (FIFO).
    priority = models.SmallIntegerField(default=0)
    # Optional per-user idempotency key: a duplicate submit returns the
    # existing job instead of creating a second (safe agent resubmits).
    idempotency_key = models.CharField(max_length=128, blank=True, default="")
    # Structured last-failure detail (message + classification), distinct from
    # `results` which holds the upstream body.
    error = models.JSONField(null=True, blank=True)
    canceled_at = models.DateTimeField(null=True, blank=True)
    # Internal scheduling breadcrumbs (resolved served name, service id, etc.).
    dispatch_meta = models.JSONField(default=dict, blank=True)
    # Grouping: a job may belong to a Batch (submitted together) and/or a
    # workflow step (a node in a DAG). Both null for a standalone job.
    batch = models.ForeignKey(
        "Batch", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="jobs",
    )
    step_run = models.ForeignKey(
        "WorkflowStepRun", null=True, blank=True, on_delete=models.CASCADE,
        related_name="jobs",
    )

    # --- Sharing & curation (see docs/prd/01-content-sharing.md) ------------
    # Who may see this request. Left blank on the model so save() can fill it
    # from the owner's account default; the data migration backfills existing
    # rows to PUBLIC (preserving the prior all-public-profile behavior).
    visibility = models.CharField(
        max_length=12, choices=VISIBILITY_CHOICES, blank=True, db_index=True
    )
    # Unguessable handle for link-based access (so UNLISTED/PRIVATE content
    # isn't enumerable via the sequential id). Set on create, rotatable.
    # unique=True already creates the lookup index; adding db_index=True too
    # makes postgres build a duplicate varchar_pattern_ops "_like" index whose
    # name collides during the add→alter migration step, so keep just unique.
    share_token = models.CharField(max_length=32, unique=True, editable=False)
    # Opaque public id shown in URLs instead of the sequential PK. Nullable +
    # unique so the add migration can backfill existing rows (Postgres allows
    # many NULLs under a unique constraint); always populated on save.
    public_id = models.CharField(
        max_length=24, unique=True, null=True, blank=True, editable=False
    )
    # Denormalized star total, for cheap "most popular" sorting.
    star_count = models.PositiveIntegerField(default=0, db_index=True)
    # A human name for the result ("Rain Window"). Supplied by the client, or
    # written by an LLM when a song finishes (see covers.py). Blank means the
    # UI falls back to the prompt.
    title = models.CharField(max_length=160, blank=True, default="")
    # Optional cover art — a linked IMAGE request whose output renders as this
    # request's square artwork (MUSIC tracks, Spotify-style). SET_NULL so
    # deleting the art request only clears the cover, never the track.
    cover_request = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    # Staff curation for the public home page: set = featured (when it was
    # featured), null = not. The showcase pulls the most recently featured
    # PUBLIC request per inference_type; only staff may toggle it.
    featured_at = models.DateTimeField(null=True, blank=True, db_index=True)
    # Lowercase ``facet:value`` labels (music: kind/family/style/region/
    # instrument/mood/meter). Validated in music_tags.normalize_tags; a GIN
    # index backs the ``tags__contains`` filter behind tag pages.
    tags = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-created_on"]
        indexes = [
            GinIndex(fields=["tags"], name="ir_tags_gin"),
            models.Index(fields=["user", "status", "created_on"]),
            # Powers the leaderboard's time-windowed token aggregation.
            models.Index(fields=["created_on"], name="ir_created_on_idx"),
            # Powers the dispatcher's "next queued job" scan.
            models.Index(
                fields=["is_async", "status", "priority", "queued_at"],
                name="ir_dispatch_idx",
            ),
        ]
        constraints = [
            # One job per (user, idempotency_key) — a resubmit returns the
            # existing job rather than creating a duplicate. Partial: blank
            # keys (every sync/non-idempotent request) are unconstrained.
            models.UniqueConstraint(
                fields=["user", "idempotency_key"],
                condition=~models.Q(idempotency_key=""),
                name="unique_idempotency_key_per_user",
            )
        ]

    def __str__(self):
        return f"{self.inference_type} request by {self.user.username} ({self.status})"

    def _account_default_visibility(self) -> str:
        """The owner's chosen default visibility for new requests, falling back
        to the global default. Read off the already-loaded ``user`` so create
        paths (which pass ``user=...``) incur no extra query."""
        return (
            getattr(self.user, "default_request_visibility", "") or DEFAULT_VISIBILITY
        )

    def save(self, *args, **kwargs):
        if self._state.adding:
            if not self.visibility:
                self.visibility = self._account_default_visibility()
            # Anonymous accounts can never publish publicly — clamp at the
            # model so every create path (proxy, playground, API) is covered.
            if self.visibility == VISIBILITY_PUBLIC and getattr(
                self.user, "is_anonymous_account", False
            ):
                self.visibility = VISIBILITY_UNLISTED
            if not self.share_token:
                self.share_token = generate_share_token()
        if not self.public_id:
            self.public_id = generate_public_id()
        self._resolve_host_gpu(kwargs)
        super().save(*args, **kwargs)

    def _resolve_host_gpu(self, save_kwargs):
        """Populate the durable ``host``/``gpu`` FKs from the ``dispatch_meta``
        snapshot, once, the first time a request carries a dispatched host.
        Idempotent: returns immediately once ``host`` is set, so it costs a
        query only on the save that records the dispatch. GPU is attributed only
        when the host has exactly one (we don't snapshot a device index)."""
        if self.host_id is not None or not self.provider_id:
            return
        hid = (self.dispatch_meta or {}).get("host_id")
        if not hid:
            return
        host = Host.objects.filter(provider_id=self.provider_id, host_id=hid).first()
        if host is None:
            return
        self.host = host
        gpus = list(host.gpus.filter(is_active=True))
        if len(gpus) == 1:
            self.gpu = gpus[0]
        # Honor update_fields-limited saves (the async dispatcher uses them).
        uf = save_kwargs.get("update_fields")
        if uf is not None:
            save_kwargs["update_fields"] = list(set(uf) | {"host", "gpu"})

    def is_visible_to(self, user) -> bool:
        """Whether ``user`` may *directly access* this request (by share link or
        PK). More permissive than ``visible_list_q`` for the UNLISTED link case:
        anyone holding the link/id may open an UNLISTED request."""
        if (
            user is not None
            and getattr(user, "is_authenticated", False)
            and self.user_id == user.id
        ):
            return True  # the owner always can
        if self.visibility in (VISIBILITY_PUBLIC, VISIBILITY_UNLISTED):
            return True
        if self.visibility == VISIBILITY_PRIVATE:
            # "Members only" means full members — guest/passcode accounts
            # count as the public here.
            return _is_member_viewer(user)
        return False  # SECRET — owner only

    def recount_stars(self) -> int:
        """Recompute and persist ``star_count`` from the Star rows."""
        self.star_count = self.stars.count()
        type(self).objects.filter(pk=self.pk).update(star_count=self.star_count)
        return self.star_count


class ChatThread(BaseModel):
    """A saved playground conversation (ChatGPT/Claude-style history).

    Stores the full message list as JSON — including per-token ``logprobs``
    when the user had that turned on — plus denormalized counters so the list
    view never has to load the (potentially large) messages blob. Private to
    its owner; deliberately outside the shared-content/visibility system.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="chat_threads",
    )
    # Which surface produced this thread, so the unified Chats history can badge
    # it and route "Continue" back to the right page (plain chat / tool-using
    # agent / hands-free voice agent).
    class Source(models.TextChoices):
        CHAT = "chat", "Chat"
        AGENT = "agent", "Agent"
        VOICE = "voice", "Voice"

    source = models.CharField(
        max_length=16, choices=Source.choices, default=Source.CHAT
    )
    # AI-generated once the first exchange lands; blank until then (the UI shows
    # the first user message as a placeholder).
    title = models.CharField(max_length=200, blank=True, default="")
    # The model id the conversation primarily used (the latest turn's model).
    model = models.CharField(max_length=255, blank=True, default="")
    # The conversation: a list of {role, content, reasoning, usage, logprobs,
    # model} dicts, mirroring the playground's message shape.
    messages = models.JSONField(default=list, blank=True)
    # Denormalized from ``messages`` on every save so the list view stays cheap.
    message_count = models.PositiveIntegerField(default=0)
    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)
    total_tokens = models.PositiveIntegerField(default=0)
    has_logprobs = models.BooleanField(default=False)
    # Set once the async title task has run (success or give-up), so the UI can
    # tell "no title yet" from "title intentionally empty".
    title_generated = models.BooleanField(default=False)
    # Opaque public id shown in URLs instead of the sequential PK. Created with
    # the table so no backfill is needed; nullable+unique mirrors the
    # InferenceRequest pattern. Always populated on save.
    public_id = models.CharField(
        max_length=24, unique=True, null=True, blank=True, editable=False
    )

    class Meta:
        ordering = ["-modified_on"]
        indexes = [
            models.Index(fields=["user", "modified_on"], name="chatthread_user_mod_idx"),
        ]

    def __str__(self):
        return f"ChatThread {self.public_id} ({self.title or 'untitled'})"

    def recompute_stats(self):
        """Derive the denormalized counters from ``messages`` so the list view
        and usage display stay consistent without re-parsing the JSON."""
        msgs = self.messages if isinstance(self.messages, list) else []
        self.message_count = len(msgs)
        self.has_logprobs = any(
            isinstance(m, dict) and m.get("logprobs") for m in msgs
        )
        asst = [
            m for m in msgs
            if isinstance(m, dict)
            and m.get("role") == "assistant"
            and isinstance(m.get("usage"), dict)
        ]
        # Output tokens accumulate across turns; the prompt count is the latest
        # turn's context size (summing prompts would wildly overcount a long
        # chat, since each turn re-sends the whole history).
        self.completion_tokens = sum(
            int(m["usage"].get("completion_tokens") or 0) for m in asst
        )
        self.prompt_tokens = (
            int(asst[-1]["usage"].get("prompt_tokens") or 0) if asst else 0
        )
        self.total_tokens = self.prompt_tokens + self.completion_tokens

    def save(self, *args, **kwargs):
        self.recompute_stats()
        if not self.public_id:
            self.public_id = generate_public_id()
        super().save(*args, **kwargs)


def media_asset_upload_to(instance, filename: str) -> str:
    """Storage key for a media asset: ``<kind>/<user_id>/<uuid>/<filename>``.

    Namespaced by kind + user so a single bucket cleanly holds input audio
    (STT), and later generated audio (TTS) and images, without collisions.
    """
    import uuid

    safe = (filename or "asset").rsplit("/", 1)[-1][:120]
    return f"{instance.kind.lower()}/{instance.user_id}/{uuid.uuid4().hex}/{safe}"


class MediaAsset(BaseModel):
    """A binary blob stored in object storage (S3/MinIO in prod, local FS in
    dev) tied to a user and, usually, an inference request.

    Built generic on purpose: STT stores the uploaded ``INPUT_AUDIO`` here so
    the playground/profile can replay it, and the next modalities reuse the
    same model — TTS writes ``OUTPUT_AUDIO`` and image generation
    ``OUTPUT_IMAGE``. The ``file`` field routes through Django's default
    storage backend, so swapping FS ↔ S3 is a settings change, not a code one.
    """

    INPUT_AUDIO = "INPUT_AUDIO"
    OUTPUT_AUDIO = "OUTPUT_AUDIO"
    INPUT_IMAGE = "INPUT_IMAGE"
    OUTPUT_IMAGE = "OUTPUT_IMAGE"
    INPUT_VIDEO = "INPUT_VIDEO"  # user-uploaded video (PRD 17), e.g. to transcribe
    OUTPUT_MODEL = "OUTPUT_MODEL"  # generated 3D mesh (GLB), image-to-3D
    OUTPUT_VIDEO = "OUTPUT_VIDEO"  # generated video (MP4), text/image-to-video
    # --- media pipeline (PRD 12) ---
    INPUT_DOC = "INPUT_DOC"  # scraped source document (markdown), `scrape` node
    OUTPUT_DOC = "OUTPUT_DOC"  # generated text/script (e.g. [S1]/[S2] dialog)
    OUTPUT_SUBTITLE = "OUTPUT_SUBTITLE"  # ASS/VTT subtitle track, `subtitle` node
    KIND_CHOICES = (
        (INPUT_AUDIO, "Input audio"),
        (OUTPUT_AUDIO, "Output audio"),
        (INPUT_IMAGE, "Input image"),
        (OUTPUT_IMAGE, "Output image"),
        (INPUT_VIDEO, "Input video"),
        (OUTPUT_MODEL, "Output 3D model"),
        (OUTPUT_VIDEO, "Output video"),
        (INPUT_DOC, "Input document"),
        (OUTPUT_DOC, "Output document"),
        (OUTPUT_SUBTITLE, "Output subtitle"),
    )
    # Kinds served publicly (by URL, no auth) so generated images/audio/3D
    # models/videos/subtitles embed in <img>/<audio>/<model-viewer>/<video>/
    # <track> tags and show on profiles. Generated output is open by default;
    # uploaded input audio (STT) and source/output documents stay
    # owner-gated/private.
    PUBLIC_KINDS = {
        INPUT_IMAGE, OUTPUT_IMAGE, OUTPUT_AUDIO, OUTPUT_MODEL, OUTPUT_VIDEO,
        OUTPUT_SUBTITLE,
    }

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="media_assets",
    )
    inference_request = models.ForeignKey(
        InferenceRequest,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assets",
    )
    # Opaque, unguessable public identifier used in every external URL/reference
    # (``/api/inference/assets/<public_id>/``) instead of the sequential PK, so
    # assets can't be enumerated. Mirrors InferenceRequest.public_id.
    public_id = models.CharField(
        max_length=64, unique=True, null=True, blank=True
    )
    # The asset's own audience, consulted only when it is NOT bound to a request
    # (a standalone upload / library item). When bound, the parent request's
    # visibility governs instead — see ``is_visible_to``. Defaults to owner-only.
    visibility = models.CharField(
        max_length=12,
        choices=VISIBILITY_CHOICES,
        default=DEFAULT_ASSET_VISIBILITY,
        db_index=True,
    )
    kind = models.CharField(max_length=16, choices=KIND_CHOICES)
    file = models.FileField(upload_to=media_asset_upload_to, max_length=512)
    content_type = models.CharField(max_length=128, blank=True, default="")
    size_bytes = models.BigIntegerField(null=True, blank=True)
    duration_seconds = models.FloatField(
        null=True, blank=True, help_text="Audio/video duration, when known."
    )
    metadata = models.JSONField(default=dict, blank=True)
    # --- provenance (PRD 12 §5.1) ---
    # The upstream asset(s) this one was produced from — an OUTPUT_VIDEO derives
    # from its images + audio + subtitle; an image-to-image frame from its
    # parent. Combined with ``inference_request`` (which job + prompt/params
    # made it), this lets any artifact be traced back to its component parts.
    derived_from = models.ManyToManyField(
        "self", symmetrical=False, related_name="derivatives", blank=True,
    )

    class Meta:
        ordering = ["-created_on"]
        indexes = [
            models.Index(fields=["user", "kind", "created_on"]),
        ]

    def __str__(self):
        return f"{self.kind} asset {self.pk} for {self.user_id}"

    def save(self, *args, **kwargs):
        if not self.public_id:
            self.public_id = generate_public_id()
        super().save(*args, **kwargs)

    def record_derivation(self, sources) -> None:
        """Record that this asset was produced from ``sources`` (MediaAsset
        instances or ids). Idempotent; ignores self-links and falsy ids."""
        ids = [getattr(s, "pk", s) for s in (sources or [])]
        ids = [i for i in ids if i and i != self.pk]
        if ids:
            self.derived_from.add(*ids)

    def is_visible_to(self, user) -> bool:
        """Whether ``user`` may access this asset's bytes/metadata — the single
        audience rule for all media (docs/prd/17-user-uploaded-media.md §4.1):

        1. the owner always can;
        2. an asset bound to an inference request **follows that request's**
           visibility (share the request → its media follows);
        3. a standalone asset is governed by its own ``visibility``, defaulting
           to owner-only.
        """
        if (
            user is not None
            and getattr(user, "is_authenticated", False)
            and self.user_id == user.id
        ):
            return True  # owner always
        if self.inference_request_id is not None:
            return self.inference_request.is_visible_to(user)
        # Standalone: evaluate its own visibility with the shared tier semantics.
        # The opaque public_id is the unguessable capability for UNLISTED, the
        # same role share_token plays for requests.
        if self.visibility in (VISIBILITY_PUBLIC, VISIBILITY_UNLISTED):
            return True
        if self.visibility == VISIBILITY_PRIVATE:
            return _is_member_viewer(user)
        return False  # SECRET — owner only

    @property
    def is_world_public(self) -> bool:
        """True when the *bytes* may be served from a world-readable URL (the
        public bucket / cacheable CDN) — i.e. the effective audience includes
        anonymous, link-holding visitors. PUBLIC and UNLISTED qualify; PRIVATE
        (members-only) and SECRET do not, so their bytes must never leave the
        owner-gated path."""
        v = (
            self.inference_request.visibility
            if self.inference_request_id is not None
            else self.visibility
        )
        return v in (VISIBILITY_PUBLIC, VISIBILITY_UNLISTED)


class VoiceSample(BaseModel):
    """A user-owned reference voice for cloning with Dia (see
    docs/prd/09-voice-cloning.md).

    A "speaker" isn't its own table — it's the set of samples sharing
    ``(user, speaker_name)``. Each speaker has exactly one **default** sample
    (``is_default``) plus zero or more **variations**. Cloning needs *both* the
    audio and its transcript, so ``transcript`` is filled in — auto via our own
    STT, or by hand. Private by design: the clip is an ``INPUT_AUDIO``
    ``MediaAsset`` (owner-gated, never in ``PUBLIC_KINDS``), so a voice print is
    never served publicly in V1.
    """

    SOURCE_STT = "stt"
    SOURCE_MANUAL = "manual"
    SOURCE_EDITED = "edited"
    TRANSCRIPT_SOURCES = (
        (SOURCE_STT, "Auto (speech-to-text)"),
        (SOURCE_MANUAL, "Manual"),
        (SOURCE_EDITED, "Edited"),
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="voice_samples",
    )
    speaker_name = models.CharField(max_length=120)
    # A short variation name ("warm", "fast"); blank for the default sample.
    label = models.CharField(max_length=120, blank=True, default="")
    is_default = models.BooleanField(default=False)
    # CASCADE: deleting the sample drops its private audio blob with it.
    audio = models.ForeignKey(
        MediaAsset, on_delete=models.CASCADE, related_name="voice_samples"
    )
    transcript = models.TextField(blank=True, default="")
    transcript_source = models.CharField(
        max_length=8, choices=TRANSCRIPT_SOURCES, default=SOURCE_MANUAL
    )
    language = models.CharField(max_length=16, blank=True, default="")
    duration_seconds = models.FloatField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["speaker_name", "-is_default", "-created_on"]
        constraints = [
            # At most one default sample per (user, speaker). Promoting a new
            # default clears the old one in the same transaction (see the view).
            models.UniqueConstraint(
                fields=["user", "speaker_name"],
                condition=models.Q(is_default=True),
                name="one_default_voice_sample_per_speaker",
            )
        ]
        indexes = [
            models.Index(fields=["user", "speaker_name", "created_on"]),
        ]

    def __str__(self):
        return f"voice {self.speaker_name!r} sample {self.pk} for {self.user_id}"


class Star(BaseModel):
    """A user "starred" (liked) a request. The like signal + popularity stat;
    we expose aggregate counts only, never *who* starred."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="stars"
    )
    request = models.ForeignKey(
        InferenceRequest, on_delete=models.CASCADE, related_name="stars"
    )

    class Meta:
        ordering = ["-created_on"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "request"], name="unique_star_per_user_request"
            )
        ]

    def __str__(self):
        return f"star u{self.user_id}->r{self.request_id}"


class Bookmark(BaseModel):
    """A user saved a request to surface on their public profile. Distinct from
    a Star: a curation choice ("show this on my profile"), not a like."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bookmarks"
    )
    request = models.ForeignKey(
        InferenceRequest, on_delete=models.CASCADE, related_name="bookmarks"
    )

    class Meta:
        ordering = ["-created_on"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "request"], name="unique_bookmark_per_user_request"
            )
        ]

    def __str__(self):
        return f"bookmark u{self.user_id}->r{self.request_id}"


class Collection(BaseModel):
    """A user-named group of inference requests. A request may live in zero,
    one, or many collections; ``visibility`` controls who sees the collection
    itself (items inside still enforce their own visibility)."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="collections",
    )
    # What the collection is, for the media libraries: an ``album`` is a set
    # made together (one generation batch, e.g. one family of the rhythm
    # atlas); a ``playlist`` is curated by hand; ``collection`` is the
    # untyped default every older collection (and every image set) keeps.
    KIND_COLLECTION = "collection"
    KIND_ALBUM = "album"
    KIND_PLAYLIST = "playlist"
    KIND_CHOICES = (
        (KIND_COLLECTION, "Collection"),
        (KIND_ALBUM, "Album"),
        (KIND_PLAYLIST, "Playlist"),
    )

    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140)
    description = models.TextField(blank=True, default="")
    kind = models.CharField(
        max_length=12, choices=KIND_CHOICES, default=KIND_COLLECTION, db_index=True
    )
    visibility = models.CharField(
        max_length=12, choices=VISIBILITY_CHOICES, default=DEFAULT_VISIBILITY
    )
    # Optional cover; SET_NULL (not CASCADE) so deleting the request just clears
    # the cover rather than the whole collection.
    cover_request = models.ForeignKey(
        InferenceRequest,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    # Unguessable token behind the collection's share link (/c/<token>), the
    # same role share_token plays for a request. Null only until first save.
    share_token = models.CharField(
        max_length=32, unique=True, null=True, blank=True, editable=False
    )

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "slug"], name="unique_collection_slug_per_user"
            )
        ]

    def __str__(self):
        return f"{self.user_id}:{self.slug}"

    def save(self, *args, **kwargs):
        if not self.share_token:
            self.share_token = generate_share_token()
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "share_token"}
        super().save(*args, **kwargs)

    def is_shareable(self) -> bool:
        """A link to this collection opens for people other than the owner."""
        return self.visibility in (VISIBILITY_PUBLIC, VISIBILITY_UNLISTED)

    def unshareable_items(self):
        """Member requests a link holder would not see: anything that is not
        PUBLIC or UNLISTED."""
        return InferenceRequest.objects.filter(
            collection_items__collection=self
        ).exclude(visibility__in=(VISIBILITY_PUBLIC, VISIBILITY_UNLISTED))


class CollectionItem(BaseModel):
    """Membership of a request in a collection (the M2M through-model)."""

    collection = models.ForeignKey(
        Collection, on_delete=models.CASCADE, related_name="items"
    )
    request = models.ForeignKey(
        InferenceRequest, on_delete=models.CASCADE, related_name="collection_items"
    )
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["position", "-created_on"]
        constraints = [
            models.UniqueConstraint(
                fields=["collection", "request"], name="unique_request_per_collection"
            )
        ]

    def __str__(self):
        return f"c{self.collection_id}<-r{self.request_id}"


# --- Content moderation ------------------------------------------------------
# Members can flag an inference request for inappropriate content; staff triage
# the queue from the in-app admin surface. See the staff_views module.
REPORT_REASON_CHOICES = (
    ("SEXUAL", "Sexual or explicit content"),
    ("VIOLENCE", "Violence or gore"),
    ("HATE", "Hate or harassment"),
    ("ILLEGAL", "Illegal or dangerous"),
    ("CSAM", "Child sexual abuse material"),
    ("SPAM", "Spam or misleading"),
    ("OTHER", "Other"),
)

REPORT_STATUS_OPEN = "OPEN"
REPORT_STATUS_REVIEWING = "REVIEWING"
REPORT_STATUS_RESOLVED = "RESOLVED"
REPORT_STATUS_DISMISSED = "DISMISSED"
REPORT_STATUS_CHOICES = (
    (REPORT_STATUS_OPEN, "Open"),
    (REPORT_STATUS_REVIEWING, "Reviewing"),
    (REPORT_STATUS_RESOLVED, "Resolved"),
    (REPORT_STATUS_DISMISSED, "Dismissed"),
)
# Statuses that still need staff attention (drive the moderation queue badge).
REPORT_OPEN_STATUSES = (REPORT_STATUS_OPEN, REPORT_STATUS_REVIEWING)


class ContentReport(BaseModel):
    """A member's report that an inference request contains inappropriate
    content. One open report per (reporter, request) — re-reporting is a no-op.

    Reports are never auto-deleted with their reporter (SET_NULL): the moderation
    record should outlive an account removal. They *are* deleted with the
    request (CASCADE) — once the content is gone there's nothing left to moderate.
    """

    request = models.ForeignKey(
        InferenceRequest,
        on_delete=models.CASCADE,
        related_name="reports",
    )
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="filed_reports",
    )
    reason = models.CharField(max_length=16, choices=REPORT_REASON_CHOICES)
    details = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=16,
        choices=REPORT_STATUS_CHOICES,
        default=REPORT_STATUS_OPEN,
        db_index=True,
    )
    # Staff triage outcome.
    resolution_note = models.TextField(blank=True, default="")
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="resolved_reports",
    )
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_on"]
        constraints = [
            models.UniqueConstraint(
                fields=["reporter", "request"],
                name="unique_report_per_reporter_request",
            )
        ]
        indexes = [
            models.Index(fields=["status", "created_on"]),
        ]

    def __str__(self):
        return f"report#{self.pk} r{self.request_id} [{self.status}]"


# --- Async jobs, batches & workflows -----------------------------------------
# See docs/prd/10-async-jobs-and-workflows.md. A "job" is just an
# InferenceRequest with is_async=True (above). Batches group jobs submitted
# together; workflows arrange jobs into a dependency graph.


class ResourceGroup(BaseModel):
    """A named slot pool on one provider. Services that declare the same
    ``resource_group`` contend for this group's ``max_concurrent`` budget — the
    way "two services on one GPU, only one at a time" is modeled. Mirrored from
    the manifest's top-level ``resource_groups`` on every accepted upload.
    """

    provider = models.ForeignKey(
        Provider, on_delete=models.CASCADE, related_name="resource_groups"
    )
    name = models.CharField(max_length=64)
    max_concurrent = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "name"], name="unique_resource_group_per_provider"
            )
        ]

    def __str__(self):
        return f"{self.provider}/group:{self.name}"


class Batch(BaseModel):
    """A set of jobs submitted together in one ``POST /v1/batches`` call. The
    batch has no status column of its own — it's derived from its member jobs
    (see ``aggregate_status``) so it can never drift out of sync."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="batches"
    )
    label = models.CharField(max_length=160, blank=True, default="")

    class Meta:
        ordering = ["-created_on"]

    def __str__(self):
        return f"batch#{self.pk} ({self.label or 'unlabeled'})"

    def aggregate_status(self) -> str:
        """Roll the member jobs' statuses up into one batch status."""
        statuses = list(self.jobs.values_list("status", flat=True))
        if not statuses:
            return "EMPTY"
        if any(s in ("QUEUED", "PROCESSING") for s in statuses):
            return "RUNNING"
        done = sum(1 for s in statuses if s == "PROCESSED")
        failed = any(s in ("FAILED", "CANCELED") for s in statuses)
        if done == len(statuses):
            return "DONE"
        if done == 0 and failed:
            return "FAILED"
        return "PARTIAL"


# Workflow run / step lifecycle states. Steps and runs share most labels so the
# DAG viewer can color them uniformly.
WF_PENDING = "PENDING"        # not yet eligible (deps unmet) / not started
WF_RUNNING = "RUNNING"        # jobs dispatched / in flight
WF_AWAITING = "AWAITING"      # a human gate is blocking
WF_DONE = "DONE"
WF_FAILED = "FAILED"
WF_CANCELED = "CANCELED"
WF_SKIPPED = "SKIPPED"        # an upstream failure pruned this branch
WF_STATUS_CHOICES = (
    (WF_PENDING, "Pending"),
    (WF_RUNNING, "Running"),
    (WF_AWAITING, "Awaiting input"),
    (WF_DONE, "Done"),
    (WF_FAILED, "Failed"),
    (WF_CANCELED, "Canceled"),
    (WF_SKIPPED, "Skipped"),
)

# Step kinds (see the workflow engine). inference → one job; map → one job per
# item of an upstream list; transform/collect → pure data steps run inline;
# gate → pause for human approval.
STEP_INFERENCE = "inference"
STEP_MAP = "map"
STEP_TRANSFORM = "transform"
STEP_COLLECT = "collect"
STEP_GATE = "gate"
STEP_KIND_CHOICES = (
    (STEP_INFERENCE, "Inference"),
    (STEP_MAP, "Map (fan-out)"),
    (STEP_TRANSFORM, "Transform"),
    (STEP_COLLECT, "Collect"),
    (STEP_GATE, "Human gate"),
)


class Workflow(BaseModel):
    """A reusable DAG definition (a ``spec``) authored by a human or an agent.
    A run snapshots the spec, so editing a Workflow never mutates history."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="workflows"
    )
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True, default="")
    spec = models.JSONField(default=dict)

    class Meta:
        ordering = ["-modified_on"]

    def __str__(self):
        return f"workflow {self.name!r} (u{self.user_id})"


class WorkflowRun(BaseModel):
    """One execution of a workflow spec. ``context`` accumulates each step's
    output so later steps can template against it; the DAG viewer polls this."""

    workflow = models.ForeignKey(
        Workflow, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="runs",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="workflow_runs"
    )
    name = models.CharField(max_length=160, blank=True, default="")
    # The spec actually run (snapshot, so it's immutable for this run).
    spec = models.JSONField(default=dict)
    inputs = models.JSONField(default=dict, blank=True)
    # {"inputs": {...}, "steps": {step_id: <output>}} — the templating scope.
    context = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=12, choices=WF_STATUS_CHOICES, default=WF_PENDING, db_index=True
    )
    error = models.JSONField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_on"]

    def __str__(self):
        return f"run#{self.pk} of {self.name or 'workflow'} [{self.status}]"


class WorkflowStepRun(BaseModel):
    """One node in a run's DAG. Edges are the ``depends_on`` step ids. The jobs
    a step spawns point back via ``InferenceRequest.step_run``."""

    run = models.ForeignKey(
        WorkflowRun, on_delete=models.CASCADE, related_name="steps"
    )
    step_id = models.CharField(max_length=64)
    kind = models.CharField(max_length=16, choices=STEP_KIND_CHOICES)
    title = models.CharField(max_length=160, blank=True, default="")
    depends_on = models.JSONField(default=list, blank=True)
    # The step definition from the spec (endpoint, body template, over, op, …).
    spec = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=12, choices=WF_STATUS_CHOICES, default=WF_PENDING, db_index=True
    )
    # The step's produced value, merged into the run context under this step id.
    output = models.JSONField(null=True, blank=True)
    error = models.JSONField(null=True, blank=True)
    position = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["run", "step_id"], name="unique_step_id_per_run"
            )
        ]

    def __str__(self):
        return f"step {self.step_id!r} of run#{self.run_id} [{self.status}]"


class WorkflowPromptSuggestion(models.Model):
    """LLM-generated high-level prompts for workflow templates.

    Populated by the ``generate_workflow_prompts`` management command, which
    calls a local chat model once and bulk-inserts the results. The API
    endpoint samples N rows at random so the gallery always shows fresh ideas.
    """

    template_key = models.CharField(max_length=64, db_index=True)
    text = models.TextField()
    created_on = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.template_key}: {self.text[:60]}"


# --- Narration Studio (PRD 12 §5.3/§5.4) -------------------------------------


class Episode(BaseModel):
    """A narration project: an ordered list of ``Segment``s a user voices,
    reviews and polishes in the Studio. Born either from a media-pipeline
    ``WorkflowRun`` (Track A) or created by hand (Track B) — same model, two
    front doors."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="episodes"
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    # The run that seeded this episode, if any (Track A).
    workflow_run = models.ForeignKey(
        WorkflowRun, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="episodes",
    )
    # Default voice for the whole episode. ``voice_model`` is the chosen TTS /
    # voice model name ("" = auto-pick the first reachable voice-cloning model);
    # ``voice_sample`` is the Dia reference clip to clone (ignored by plain TTS).
    # A Segment may still override the sample via its own ``voice_sample``.
    voice_model = models.CharField(max_length=200, blank=True, default="")
    voice_sample = models.ForeignKey(
        "VoiceSample", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="episodes",
    )
    # Production knobs for the whole episode (see narration.DEFAULT_EPISODE_SETTINGS):
    # pronunciation lexicon, Dia sampling, retake policy, trim + loudness targets.
    # Stored sparse; ``narration.episode_settings`` merges in the defaults.
    settings = models.JSONField(default=dict, blank=True)
    # Where the text came from when the episode was made by "narrate this"
    # (see narrate.py): {url, source_url, title, author, published, site, via,
    # words}. Empty for episodes typed into the Studio.
    source = models.JSONField(default=dict, blank=True)
    # The narration run's state, for showing progress: {stage, error, started,
    # finished, models: {...}, events: [...], kinds: {segment_id: kind},
    # mix: {signature, seconds, offsets, at}}. See narrate.py.
    production = models.JSONField(default=dict, blank=True)
    # The whole narration as one file (selected takes joined in order).
    audio = models.ForeignKey(
        "MediaAsset", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    # Title image, generated alongside the narration.
    cover_request = models.ForeignKey(
        InferenceRequest, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )

    class Meta:
        ordering = ["-modified_on"]

    def __str__(self):
        return f"episode {self.title!r} (u{self.user_id})"


class Segment(BaseModel):
    """One narration unit in an Episode — the text to speak plus its takes
    (``Variant``s). The active take is ``selected_variant``; regenerating adds a
    new Variant (non-destructive retakes, à la inference-club-studio)."""

    STATUS_PENDING = "pending"
    STATUS_QUEUED = "queued"     # dispatched, waiting for the device (per-device serialized)
    STATUS_GENERATING = "generating"
    STATUS_READY = "ready"
    STATUS_FLAGGED = "flagged"   # audio produced, but grading flagged the take
    STATUS_ERROR = "error"
    STATUS_CHOICES = (
        (STATUS_PENDING, "Pending"),
        (STATUS_QUEUED, "Queued"),
        (STATUS_GENERATING, "Generating"),
        (STATUS_READY, "Ready"),
        (STATUS_FLAGGED, "Flagged"),
        (STATUS_ERROR, "Error"),
    )

    episode = models.ForeignKey(
        Episode, on_delete=models.CASCADE, related_name="segments"
    )
    position = models.PositiveIntegerField(default=0)
    text = models.TextField()
    # Pre-edit text, so an edit can be undone (the Studio shows this).
    original_text = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=12, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    # The take currently used for playback/export.
    selected_variant = models.ForeignKey(
        "Variant", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    # Per-segment Dia voice override (PRD 09); blank = the episode/account default.
    voice_sample = models.ForeignKey(
        VoiceSample, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return f"segment #{self.position} of episode#{self.episode_id}"


class Variant(BaseModel):
    """One take of a ``Segment`` — a generated audio clip plus its provenance
    (the job that made it), word timestamps, and an optional StudioVoice-cleaned
    copy kept *separate* from the original so cleaning is never destructive."""

    CLEAN_NOT = "not_cleaned"
    CLEAN_DONE = "cleaned"
    CLEAN_UNAVAILABLE = "unavailable"
    CLEAN_ERROR = "error"
    CLEAN_CHOICES = (
        (CLEAN_NOT, "Not cleaned"),
        (CLEAN_DONE, "Cleaned"),
        (CLEAN_UNAVAILABLE, "Unavailable"),
        (CLEAN_ERROR, "Error"),
    )

    segment = models.ForeignKey(
        Segment, on_delete=models.CASCADE, related_name="variants"
    )
    # The text actually voiced for this take (may differ once the segment is
    # edited and regenerated).
    text = models.TextField(blank=True, default="")
    audio = models.ForeignKey(
        MediaAsset, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    inference_request = models.ForeignKey(
        InferenceRequest, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    duration_seconds = models.FloatField(null=True, blank=True)
    # Word-level timestamps aligned to the processed audio: [{word, start, end}].
    words = models.JSONField(default=list, blank=True)
    # The processed audio (StudioVoice-cleaned + silence/pause-trimmed), kept
    # beside the untouched original (``audio``) so cleaning is never destructive.
    cleaned_audio = models.ForeignKey(
        MediaAsset, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    # The StudioVoice-cleaned audio *before* trimming — the canonical timeline the
    # Studio waveform editor draws and places trim regions against. ``cleaned_audio``
    # is this minus ``trim_intervals``; keeping both lets the editor show the diff
    # (what was clipped) and re-cut from scratch on a manual re-trim.
    enhanced_audio = models.ForeignKey(
        MediaAsset, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="+",
    )
    # Word timestamps on the *enhanced* (untrimmed) timeline: [{word, start, end}].
    enhanced_words = models.JSONField(default=list, blank=True)
    # Keep-ranges [[start, end], …] (seconds, on the enhanced timeline) that were
    # kept to produce ``cleaned_audio``. The removed regions are the gaps between
    # them — that's the trim "diff" the editor renders and the user can edit.
    trim_intervals = models.JSONField(default=list, blank=True)
    clean_status = models.CharField(
        max_length=12, choices=CLEAN_CHOICES, default=CLEAN_NOT
    )
    # The ASR transcript of the processed audio (for the quality grade + editor).
    transcript = models.TextField(blank=True, default="")
    # Quality grade comparing the transcript to the intended text:
    # {score, should_regenerate, reason, method}. See narration.grade_transcription.
    grade = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ["-created_on"]

    def __str__(self):
        return f"variant {self.pk} of segment#{self.segment_id}"


class PinnedModel(BaseModel):
    """A model a user pinned from an external LLM provider (OpenRouter / NVIDIA /
    Groq) — see docs/prd/19-external-llm-providers.md §5.

    External providers expose hundreds of models; rather than flood the picker,
    a user pins the handful they want and only those appear. ``model_id`` is the
    provider's upstream id (e.g. ``anthropic/claude-3.7-sonnet``); the id used
    everywhere in inference.club is the namespaced ``{provider}:{model_id}``,
    which the routing resolver splits back apart. Capabilities are snapshotted
    from the provider catalog at pin time so the picker can badge them without a
    live fetch.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="pinned_models",
    )
    # External provider slug from external_keys (openrouter / nvidia / groq).
    provider = models.CharField(max_length=32, db_index=True)
    # The provider's upstream model id (may contain '/').
    model_id = models.CharField(max_length=200)
    display_name = models.CharField(max_length=200, blank=True, default="")
    context_length = models.IntegerField(null=True, blank=True)
    input_modalities = models.JSONField(default=list, blank=True)
    supported_features = models.JSONField(default=list, blank=True)
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["provider", "model_id"]
        unique_together = [("user", "provider", "model_id")]
        indexes = [models.Index(fields=["user", "provider"])]

    def __str__(self):
        return f"{self.public_id} (user {self.user_id})"

    @property
    def public_id(self) -> str:
        """The namespaced id used as the model id throughout inference.club."""
        return f"{self.provider}:{self.model_id}"


class Artifact(BaseModel):
    """An article made with the club's models: Markdown, generated images,
    video and audio, and live HTML experiences, as an ordered list of blocks.
    See docs/prd/24-artifacts.md.

    Media blocks point at generations by URL rather than owning the bytes, so an
    artifact is a light document over media that already lives in MediaAsset.
    HTML blocks hold model-written code that only ever runs in a sandboxed,
    opaque-origin iframe on the client.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="artifacts",
    )
    public_id = models.CharField(
        max_length=24, unique=True, null=True, blank=True, editable=False
    )
    title = models.CharField(max_length=200, blank=True, default="")
    summary = models.CharField(max_length=500, blank=True, default="")
    blocks = models.JSONField(default=list, blank=True)
    # Owner-only until shared; the public_id is the capability for UNLISTED.
    visibility = models.CharField(
        max_length=12,
        choices=VISIBILITY_CHOICES,
        default=VISIBILITY_SECRET,
        db_index=True,
    )
    # The LLM last used to write it, so the editor starts with the same one.
    model = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-modified_on"]
        indexes = [
            models.Index(fields=["user", "modified_on"], name="artifact_user_mod_idx"),
        ]

    def __str__(self):
        return f"Artifact {self.public_id} ({self.title or 'untitled'})"

    def save(self, *args, **kwargs):
        if not self.public_id:
            self.public_id = generate_public_id()
        super().save(*args, **kwargs)

    def is_visible_to(self, user) -> bool:
        if (
            user is not None
            and getattr(user, "is_authenticated", False)
            and self.user_id == user.id
        ):
            return True
        if self.visibility in (VISIBILITY_PUBLIC, VISIBILITY_UNLISTED):
            return True
        if self.visibility == VISIBILITY_PRIVATE:
            return _is_member_viewer(user)
        return False


class Reimagining(BaseModel):
    """One round of "Lost in Description": a vision model describes an image
    in words, an image model paints a new picture from those words alone, and
    the vision model scores how close it came.

    The page drives the model calls through /v1 and saves each stage here, so
    a round survives a reload and the history can be browsed. ``parent`` chains
    rounds when the painted image is passed on to be described again, like a
    game of telephone.
    """

    STATUS_DESCRIBING = "describing"
    STATUS_PAINTING = "painting"
    STATUS_JUDGING = "judging"
    STATUS_DONE = "done"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_DESCRIBING, "Describing"),
        (STATUS_PAINTING, "Painting"),
        (STATUS_JUDGING, "Judging"),
        (STATUS_DONE, "Done"),
        (STATUS_FAILED, "Failed"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reimaginings",
    )
    public_id = models.CharField(
        max_length=24, unique=True, null=True, blank=True, editable=False
    )
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="children",
    )
    round = models.PositiveSmallIntegerField(default=1)
    status = models.CharField(
        max_length=12, choices=STATUS_CHOICES, default=STATUS_DESCRIBING
    )
    error = models.TextField(blank=True, default="")

    # What was looked at.
    source_url = models.CharField(max_length=1000)
    source_asset_id = models.CharField(max_length=24, blank=True, default="")
    source_width = models.PositiveIntegerField(null=True, blank=True)
    source_height = models.PositiveIntegerField(null=True, blank=True)

    # What the vision model saw: the full multi-angle Markdown, and the prompt
    # paragraph taken from it that the painter actually received.
    describer = models.CharField(max_length=255, blank=True, default="")
    title = models.CharField(max_length=200, blank=True, default="")
    description = models.TextField(blank=True, default="")
    prompt = models.TextField(blank=True, default="")

    # What was painted from the words.
    painter = models.CharField(max_length=255, blank=True, default="")
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    seed = models.BigIntegerField(null=True, blank=True)
    output_url = models.CharField(max_length=1000, blank=True, default="")
    output_asset_id = models.CharField(max_length=24, blank=True, default="")

    # How close it came: {"kept": [...], "lost": [...], "verdict": "..."}.
    score = models.PositiveSmallIntegerField(null=True, blank=True)
    judge = models.JSONField(default=dict, blank=True)
    # Seconds per stage: {"describe": 21.4, "paint": 17.1, "judge": 5.2}.
    timings = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_on"]
        indexes = [
            models.Index(fields=["user", "created_on"], name="reimagine_user_created_idx"),
        ]

    def __str__(self):
        return f"Reimagining {self.public_id} ({self.title or 'untitled'})"

    def save(self, *args, **kwargs):
        if not self.public_id:
            self.public_id = generate_public_id()
        super().save(*args, **kwargs)
