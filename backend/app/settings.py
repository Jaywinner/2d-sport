"""Runtime configuration.

Everything is environment driven so the same image can run locally and in the cloud.
No secret ever has a usable default.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:  # pragma: no cover - configuration error
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def _env_list(name: str, default: list[str]) -> list[str]:
    raw = _env(name)
    if raw is None:
        return default
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass
class GeminiConfig:
    """Gemini API configuration.

    Defaults are the current generally available model identifiers for the REST
    ``generateContent`` API. Google renames and retires models regularly, so
    every name is overridable through the environment and must be re-verified
    against the current documentation before a production deployment.
    """

    api_key: str | None = field(default_factory=lambda: _env("GEMINI_API_KEY"))
    base_url: str = field(
        default_factory=lambda: _env("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com")
        or ""
    )
    api_version: str = field(default_factory=lambda: _env("GEMINI_API_VERSION", "v1beta") or "v1beta")
    # The lite model is the default because the free tier meters requests per model
    # per day: the full flash models allow 20, which one episode can exhaust while
    # the lite tier leaves room for a whole production. Set GEMINI_TEXT_MODEL to a
    # full flash or pro model when you are paying for quota.
    text_model: str = field(
        default_factory=lambda: _env("GEMINI_TEXT_MODEL", "gemini-3.5-flash-lite") or ""
    )
    vision_model: str = field(
        default_factory=lambda: _env("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite") or ""
    )
    image_model: str = field(
        default_factory=lambda: _env("GEMINI_IMAGE_MODEL", "gemini-3.1-flash-image") or ""
    )
    tts_model: str = field(
        default_factory=lambda: _env("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts") or ""
    )
    tts_voice: str = field(default_factory=lambda: _env("GEMINI_TTS_VOICE", "Kore") or "Kore")
    # Gemini 3+ reasons before answering unless told otherwise, which spends output
    # tokens and can empty a short reply. 2.5 models use a numeric budget instead.
    thinking_level: str = field(
        default_factory=lambda: _env("GEMINI_THINKING_LEVEL", "low") or "low"
    )
    thinking_budget: int = field(
        default_factory=lambda: _env_int("GEMINI_THINKING_BUDGET", 0)
    )
    transport_attempts: int = field(
        # Five attempts covers a 503 demand spike, which often lasts a minute or two,
        # without turning a stuck provider into an hour-long hold.
        default_factory=lambda: max(1, _env_int("GEMINI_TRANSPORT_ATTEMPTS", 5))
    )
    request_timeout: int = field(default_factory=lambda: _env_int("GEMINI_REQUEST_TIMEOUT", 300))

    @property
    def configured(self) -> bool:
        return bool(self.api_key)


@dataclass
class CloudflareImageConfig:
    """Cloudflare Workers AI image generation.

    Workers AI is billed in Neurons against a daily free allowance (10,000/day on
    the Workers Free plan), so this is the free-tier illustration provider. Model
    names are overridable because Cloudflare adds and retires them regularly.
    """

    account_id: str | None = field(default_factory=lambda: _env("CLOUDFLARE_ACCOUNT_ID"))
    api_token: str | None = field(default_factory=lambda: _env("CLOUDFLARE_API_TOKEN"))
    model: str = field(
        default_factory=lambda: _env(
            # Flux 2 Klein draws a composed 16:9 frame; flux-1-schnell is square only
            # and four steps of distillation, which is what made early episodes look
            # washed out and cropped.
            "CLOUDFLARE_IMAGE_MODEL", "@cf/black-forest-labs/flux-2-klein-9b"
        )
        or "@cf/black-forest-labs/flux-1-schnell"
    )
    # Measured on this account: mistral-small writes a 320-word script section set
    # in 8 s as valid JSON; gpt-oss spends its whole budget on reasoning and returns
    # empty content; llama-3.3-70b-fp8-fast truncates to `{"sections":[{"}`.
    text_model: str = field(
        default_factory=lambda: _env(
            "CLOUDFLARE_TEXT_MODEL", "@cf/mistralai/mistral-small-3.1-24b-instruct"
        )
        or "@cf/mistralai/mistral-small-3.1-24b-instruct"
    )
    # Vision needs a model that accepts image parts. llama-4-scout does and has no
    # licence gate; Meta's llama-3.2 vision model does, and accepting an agreement
    # is the operator's decision, so it is not the default.
    vision_model: str = field(
        default_factory=lambda: _env(
            "CLOUDFLARE_VISION_MODEL", "@cf/meta/llama-4-scout-17b-16e-instruct"
        )
        or "@cf/meta/llama-4-scout-17b-16e-instruct"
    )
    base_url: str = field(
        default_factory=lambda: _env("CLOUDFLARE_AI_BASE_URL", "https://api.cloudflare.com/client/v4")
        or "https://api.cloudflare.com/client/v4"
    )
    steps: int = field(default_factory=lambda: _env_int("CLOUDFLARE_IMAGE_STEPS", 4))
    # Long-form generation (a ten-minute script) is a single slow call, so the read
    # timeout has to outlast it; a hung image request still fails eventually.
    timeout: int = field(default_factory=lambda: _env_int("CLOUDFLARE_TIMEOUT", 300))

    @property
    def configured(self) -> bool:
        return bool(self.account_id and self.api_token)


@dataclass
class PollinationsConfig:
    """Free, keyless text and image generation (pollinations.ai).

    No account and no key: this is what lets a live episode be produced while a
    keyed free tier is spent. Limits are per IP and unpublished, so the budget
    ledger still applies and a 429 parks the job rather than switching vendor.
    """

    token: str | None = field(default_factory=lambda: _env("POLLINATIONS_TOKEN"))
    text_model: str = field(
        default_factory=lambda: _env("POLLINATIONS_TEXT_MODEL", "") or ""
    )
    image_model: str = field(
        default_factory=lambda: _env("POLLINATIONS_IMAGE_MODEL", "flux") or "flux"
    )
    text_url: str = field(
        default_factory=lambda: _env(
            "POLLINATIONS_TEXT_URL", "https://text.pollinations.ai/openai"
        )
        or "https://text.pollinations.ai/openai"
    )
    image_url: str = field(
        default_factory=lambda: _env(
            "POLLINATIONS_IMAGE_URL", "https://image.pollinations.ai/prompt"
        )
        or "https://image.pollinations.ai/prompt"
    )
    timeout: int = field(default_factory=lambda: _env_int("POLLINATIONS_TIMEOUT", 180))


@dataclass
class LocalLLMConfig:
    """A quantised GGUF model on the CPU: free, offline, no quota.

    Used for research, script and storyboard when keyed free tiers are spent or the
    machine has no network. Slower and blunter than Gemini, but it cannot run out.
    """

    model_path: Path = field(
        default_factory=lambda: Path(
            _env(
                "LOCAL_LLM_MODEL",
                str(BASE_DIR / "var" / "models" / "qwen2.5-3b-instruct-q4_k_m.gguf"),
            )
            or str(BASE_DIR / "var" / "models" / "qwen2.5-3b-instruct-q4_k_m.gguf")
        )
    )
    n_ctx: int = field(default_factory=lambda: _env_int("LOCAL_LLM_CTX", 12288))
    n_threads: int = field(default_factory=lambda: _env_int("LOCAL_LLM_THREADS", 4))
    max_tokens: int = field(default_factory=lambda: _env_int("LOCAL_LLM_MAX_TOKENS", 3072))
    temperature: float = field(
        default_factory=lambda: float(_env("LOCAL_LLM_TEMPERATURE", "0.4") or 0.4)
    )

    @property
    def available(self) -> bool:
        return self.model_path.exists()


@dataclass
class PiperConfig:
    """Local neural narration: a voice file, no quota, no network."""

    model_path: Path = field(
        default_factory=lambda: Path(
            _env(
                "PIPER_VOICE_MODEL",
                str(BASE_DIR / "var" / "voices" / "en_GB-alan-medium.onnx"),
            )
            or str(BASE_DIR / "var" / "voices" / "en_GB-alan-medium.onnx")
        )
    )
    voice: str = field(
        default_factory=lambda: _env("PIPER_VOICE", "en_GB-alan-medium") or "en_GB-alan-medium"
    )
    sample_rate: int = field(default_factory=lambda: _env_int("PIPER_SAMPLE_RATE", 22050))

    @property
    def available(self) -> bool:
        return self.model_path.exists()


@dataclass
class R2Config:
    account_id: str | None = field(default_factory=lambda: _env("R2_ACCOUNT_ID"))
    access_key_id: str | None = field(default_factory=lambda: _env("R2_ACCESS_KEY_ID"))
    secret_access_key: str | None = field(default_factory=lambda: _env("R2_SECRET_ACCESS_KEY"))
    bucket: str | None = field(default_factory=lambda: _env("R2_BUCKET"))
    endpoint: str | None = field(default_factory=lambda: _env("R2_ENDPOINT"))
    # Free-plan guard rails. R2's published free allowance is 10 GB-month of storage;
    # we stop accepting new jobs well before the hard limit.
    quota_bytes: int = field(default_factory=lambda: _env_int("R2_QUOTA_BYTES", 8 * 1024**3))

    @property
    def configured(self) -> bool:
        return all([self.account_id, self.access_key_id, self.secret_access_key, self.bucket])


@dataclass
class Settings:
    env: str = field(default_factory=lambda: _env("APP_ENV", "development") or "development")
    app_name: str = "Football Story Studio"
    database_path: Path = field(
        default_factory=lambda: Path(_env("DATABASE_PATH", str(BASE_DIR / "var" / "studio.db")))
    )
    storage_dir: Path = field(
        default_factory=lambda: Path(_env("STORAGE_DIR", str(BASE_DIR / "var" / "storage")))
    )
    public_base_url: str = field(
        default_factory=lambda: _env("PUBLIC_BASE_URL", "http://127.0.0.1:8000") or ""
    )

    # --- auth -----------------------------------------------------------------
    admin_email: str = field(
        default_factory=lambda: _env("ADMIN_EMAIL", "studio@localhost") or "studio@localhost"
    )
    admin_password: str | None = field(default_factory=lambda: _env("ADMIN_PASSWORD"))
    admin_password_hash: str | None = field(default_factory=lambda: _env("ADMIN_PASSWORD_HASH"))
    api_token: str | None = field(default_factory=lambda: _env("BACKEND_API_TOKEN"))
    session_ttl_hours: int = field(default_factory=lambda: _env_int("SESSION_TTL_HOURS", 24 * 14))
    login_max_attempts: int = field(default_factory=lambda: _env_int("LOGIN_MAX_ATTEMPTS", 8))
    login_window_seconds: int = field(
        default_factory=lambda: _env_int("LOGIN_WINDOW_SECONDS", 900)
    )
    media_url_ttl_seconds: int = field(
        default_factory=lambda: _env_int("MEDIA_URL_TTL_SECONDS", 900)
    )

    # --- providers ------------------------------------------------------------
    # "gemini" = real Gemini calls, "offline" = deterministic local providers used
    # for development, CI and quota-exhausted dry runs. Always surfaced in the UI.
    provider_mode: str = field(default_factory=lambda: _env("PROVIDER_MODE", "offline") or "offline")
    gemini: GeminiConfig = field(default_factory=GeminiConfig)
    cloudflare: CloudflareImageConfig = field(default_factory=CloudflareImageConfig)
    pollinations: PollinationsConfig = field(default_factory=PollinationsConfig)
    piper: PiperConfig = field(default_factory=PiperConfig)
    local_llm: LocalLLMConfig = field(default_factory=LocalLLMConfig)
    # Capabilities can be split across vendors: ``PROVIDER_MODE=gemini`` with
    # ``IMAGE_PROVIDER=cloudflare`` narrates with Gemini TTS and draws with
    # Workers AI. An empty value means "follow PROVIDER_MODE". The same override
    # exists per capability, which is what makes a partly exhausted quota usable:
    # Gemini's free tier meters text per day, so illustrations and narration can
    # still be real while research falls back to the offline provider.
    image_provider: str = field(default_factory=lambda: _env("IMAGE_PROVIDER", "") or "")
    text_provider: str = field(default_factory=lambda: _env("TEXT_PROVIDER", "") or "")
    vision_provider: str = field(default_factory=lambda: _env("VISION_PROVIDER", "") or "")
    tts_provider: str = field(default_factory=lambda: _env("TTS_PROVIDER", "") or "")

    # --- storage --------------------------------------------------------------
    storage_backend: str = field(default_factory=lambda: _env("STORAGE_BACKEND", "local") or "local")
    r2: R2Config = field(default_factory=R2Config)

    # --- retention ------------------------------------------------------------
    retention_days: int = field(default_factory=lambda: _env_int("RETENTION_DAYS", 7))
    failed_retention_hours: int = field(default_factory=lambda: _env_int("FAILED_RETENTION_HOURS", 48))
    cleanup_interval_seconds: int = field(
        default_factory=lambda: _env_int("CLEANUP_INTERVAL_SECONDS", 900)
    )
    cleanup_max_delete_attempts: int = field(
        default_factory=lambda: _env_int("CLEANUP_MAX_DELETE_ATTEMPTS", 5)
    )

    # --- quality gates --------------------------------------------------------
    image_score_threshold: float = field(
        default_factory=lambda: float(_env("IMAGE_SCORE_THRESHOLD", "90"))
    )
    max_image_attempts: int = field(default_factory=lambda: _env_int("MAX_IMAGE_ATTEMPTS", 3))
    # "editorial" is the flat vector house style; "ink" is the engraved two-colour
    # plate. The choice reaches the illustrator's prompt and the renderer's type,
    # so both halves of the look change together.
    art_style: str = field(default_factory=lambda: _env("ART_STYLE", "editorial") or "editorial")
    max_video_corrections: int = field(default_factory=lambda: _env_int("MAX_VIDEO_CORRECTIONS", 3))
    allow_manual_image_override: bool = field(
        default_factory=lambda: _env_bool("ALLOW_MANUAL_IMAGE_OVERRIDE", True)
    )

    # --- daily AI budget ------------------------------------------------------
    # Free tiers are metered per day. A call that would break the cap is refused
    # locally and the job waits for the reset, so an episode finishes over two days
    # instead of dying halfway with the allowance spent. 0 means "no local cap" and
    # leaves the vendor's own limit as the only guard.
    quota_text_per_day: int = field(default_factory=lambda: _env_int("QUOTA_TEXT_PER_DAY", 20))
    quota_vision_per_day: int = field(default_factory=lambda: _env_int("QUOTA_VISION_PER_DAY", 24))
    quota_image_per_day: int = field(default_factory=lambda: _env_int("QUOTA_IMAGE_PER_DAY", 16))
    quota_tts_per_day: int = field(default_factory=lambda: _env_int("QUOTA_TTS_PER_DAY", 3))

    # --- render ---------------------------------------------------------------
    remotion_dir: Path = field(
        default_factory=lambda: Path(_env("REMOTION_DIR", str(BASE_DIR.parent / "remotion")) or "")
    )
    node_binary: str = field(default_factory=lambda: _env("NODE_BINARY", "node") or "node")
    npx_binary: str = field(default_factory=lambda: _env("NPX_BINARY", "npx") or "npx")
    ffmpeg_binary: str = field(default_factory=lambda: _env("FFMPEG_BINARY", "ffmpeg") or "ffmpeg")
    ffprobe_binary: str = field(default_factory=lambda: _env("FFPROBE_BINARY", "ffprobe") or "ffprobe")
    render_timeout_seconds: int = field(
        default_factory=lambda: _env_int("RENDER_TIMEOUT_SECONDS", 3600)
    )
    render_concurrency: int = field(default_factory=lambda: _env_int("RENDER_CONCURRENCY", 2))
    video_width: int = field(default_factory=lambda: _env_int("VIDEO_WIDTH", 1920))
    video_height: int = field(default_factory=lambda: _env_int("VIDEO_HEIGHT", 1080))
    video_fps: int = field(default_factory=lambda: _env_int("VIDEO_FPS", 30))

    # --- worker ---------------------------------------------------------------
    worker_poll_seconds: float = field(
        default_factory=lambda: float(_env("WORKER_POLL_SECONDS", "2"))
    )
    job_lease_seconds: int = field(default_factory=lambda: _env_int("JOB_LEASE_SECONDS", 600))
    job_max_attempts: int = field(default_factory=lambda: _env_int("JOB_MAX_ATTEMPTS", 4))

    def ai_caps(self) -> dict[str, int]:
        return {
            "text": self.quota_text_per_day,
            "vision": self.quota_vision_per_day,
            "image": self.quota_image_per_day,
            "tts": self.quota_tts_per_day,
        }

    # --- narration ------------------------------------------------------------
    # Gemini TTS allows ten requests a day on the free tier, so narration is
    # requested in takes of roughly this many characters and cut apart at the pauses.
    narration_batch_chars: int = field(
        default_factory=lambda: max(200, _env_int("NARRATION_BATCH_CHARS", 1800))
    )
    narration_speed: float = field(default_factory=lambda: float(_env("NARRATION_SPEED", "1.0")))
    narration_style: str = field(
        default_factory=lambda: _env(
            "NARRATION_STYLE",
            "Measured, warm football documentary narration. Clear and unhurried, "
            "confident but never shouty. Slight emphasis on key names and numbers.",
        )
    )

    # --- youtube --------------------------------------------------------------
    youtube_client_secret_path: str | None = field(
        default_factory=lambda: _env("YOUTUBE_CLIENT_SECRET_PATH")
    )
    youtube_default_privacy: str = field(
        default_factory=lambda: _env("YOUTUBE_DEFAULT_PRIVACY", "private") or "private"
    )

    cors_origins: list[str] = field(
        default_factory=lambda: _env_list(
            "CORS_ORIGINS", ["http://localhost:3000", "http://127.0.0.1:3000"]
        )
    )

    def validate(self) -> list[str]:
        """Return a list of human readable configuration warnings."""
        warnings: list[str] = []
        if self.provider_mode == "gemini" and not self.gemini.configured:
            warnings.append(
                "PROVIDER_MODE=gemini but GEMINI_API_KEY is not set; the worker will "
                "block jobs instead of falling back to a paid or simulated provider."
            )
        if self.provider_mode not in {"gemini", "offline", "free"}:
            warnings.append(
                f"Unknown PROVIDER_MODE {self.provider_mode!r}; expected gemini, free or offline."
            )
        for name, value in (
            ("IMAGE_PROVIDER", self.image_provider),
            ("TEXT_PROVIDER", self.text_provider),
            ("VISION_PROVIDER", self.vision_provider),
            ("TTS_PROVIDER", self.tts_provider),
        ):
            allowed = {"gemini", "offline"} | (
                {"cloudflare", "vector"} if name == "IMAGE_PROVIDER" else set()
            )
            if value and value not in allowed:
                warnings.append(
                    f"Unknown {name} {value!r}; expected one of {', '.join(sorted(allowed))}."
                )
        if self.image_provider == "cloudflare" and not self.cloudflare.configured:
            warnings.append(
                "IMAGE_PROVIDER=cloudflare but CLOUDFLARE_ACCOUNT_ID/CLOUDFLARE_API_TOKEN are "
                "incomplete; illustration jobs will block rather than fall back to another vendor."
            )
        if self.provider_mode == "offline" and any(
            value in {"gemini", "cloudflare"}
            for value in (self.image_provider, self.text_provider, self.vision_provider, self.tts_provider)
        ):
            warnings.append(
                "PROVIDER_MODE=offline with a live capability override: the capabilities you "
                "overrode are real, the rest stay simulated and are labelled as such."
            )
        if self.storage_backend == "r2" and not self.r2.configured:
            warnings.append(
                "STORAGE_BACKEND=r2 but R2 credentials are incomplete; uploads will fail "
                "rather than silently writing to local disk."
            )
        if self.env == "production" and not self.admin_password and not self.admin_password_hash:
            warnings.append("No ADMIN_PASSWORD/ADMIN_PASSWORD_HASH set: dashboard login is disabled.")
        if self.env == "production" and not self.api_token:
            warnings.append("BACKEND_API_TOKEN is not set: the frontend BFF cannot authenticate.")
        return warnings


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
        _settings.database_path.parent.mkdir(parents=True, exist_ok=True)
        _settings.storage_dir.mkdir(parents=True, exist_ok=True)
    return _settings


def reset_settings_cache() -> None:
    """Used by tests that mutate environment variables."""
    global _settings
    _settings = None
