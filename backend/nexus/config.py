"""Environment-driven settings shared by every service."""
from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://nexus:nexus@localhost:5432/nexus"
    redis_url: str = "redis://localhost:6379/0"
    db_pool_size: int = 15
    # For databases that suspend when idle and have a monthly compute allowance, such as Neon's free plan.
    # Background jobs then stay quiet without traffic, and connections are checked before use.
    allow_db_sleep: bool = False

    @field_validator("database_url")
    @classmethod
    def _asyncpg_url(cls, v: str) -> str:
        """Accepts the address exactly as a hosted PostgreSQL shows it."""
        u = urlsplit(v.strip().replace("postgres://", "postgresql://", 1))
        if u.scheme == "postgresql+asyncpg":
            return v
        opts = dict(parse_qsl(u.query))
        if mode := opts.pop("sslmode", None):
            opts["ssl"] = mode
        opts.pop("channel_binding", None)
        # A transaction pooler breaks asyncpg's prepared statements, and this service keeps its own pool.
        host = u.netloc.replace("-pooler.", ".", 1)
        return f"postgresql+asyncpg://{host}{u.path}" + (f"?{urlencode(opts)}" if opts else "")

    # Secrets. The process refuses to start in production with development values.
    environment: str = "development"
    key_pepper: str = "dev-only-pepper"
    jwt_secret: str = "dev-only-jwt-secret-change-me-please"
    admin_email: str = "admin@tomato.local"
    admin_password: str = "dev-only-admin"
    internal_api_key: str = "tmt_sys_dev-only-internal-key"
    demo_api_key: str = "tmt_sys_dev-only-demo-key"
    mcp_token: str = "dev-only-mcp-token"

    gemini_api_key: str = ""
    groq_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    groq_base_url: str = "https://api.groq.com/openai/v1"

    eval_hooks_enabled: bool = Field(True, alias="TOMATO_EVAL_HOOKS_ENABLED")
    # Queues the reference comparison once, on a database that has no evaluation yet and only with both providers set.
    first_evaluation: bool = False
    eval_team_creations_per_hour: int = 60
    public_demo_enabled: bool = True

    gateway_url: str = "http://localhost:8000"
    agent_url: str = "http://localhost:8002"

    default_max_tokens: int = 2048
    max_max_tokens: int = 8192
    request_deadline_s: float = 60.0
    first_event_timeout_s: float = 20.0
    idle_stream_timeout_s: float = 25.0
    max_attempts_per_model: int = 2
    max_models_per_request: int = 4
    backoff_base_s: float = 0.15
    max_body_bytes: int = 1_000_000

    cb_window_s: int = 60
    cb_min_requests: int = 5
    cb_failure_threshold: float = 0.5
    cb_open_s: int = 30
    cb_half_open_probes: int = 1
    cb_recovery_successes: int = 2

    usd_inr_rate: float = 92.65  # RBI reference rate on 2026-12-22; override per deployment
    billing_timezone: str = "Asia/Kolkata"
    reservation_ttl_s: int = 180

    embed_model_dir: str = "models/all-MiniLM-L6-v2"
    embed_threads: int = 1
    cache_default_threshold: float = 0.87
    cache_default_ttl_s: int = 3600
    topic_similarity_threshold: float = 0.52

    background_quota_share: float = 0.5  # evals and shadow traffic may use at most this share
    trace_queue_size: int = 5000
    trace_stream: str = "nexus:traces"
    trace_stream_maxlen: int = 100_000
    trace_retention_days: int = 45

    @property
    def simulated_upstreams(self) -> dict[str, bool]:
        """True for a provider whose base URL is not the vendor's own host. Traces carry this flag."""
        return {
            "gemini": "generativelanguage.googleapis.com" not in self.gemini_base_url,
            "groq": "api.groq.com" not in self.groq_base_url,
        }

    def assert_safe(self) -> None:
        if self.environment != "production":
            return
        weak = [
            n
            for n in ("key_pepper", "jwt_secret", "admin_password", "internal_api_key", "demo_api_key", "mcp_token")
            if "dev-only" in getattr(self, n) or len(getattr(self, n)) < 16
        ]
        if weak:
            raise RuntimeError(f"Refusing to start in production with weak secrets: {', '.join(weak)}")


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.assert_safe()
    return s
