"""Database schema. Money is NUMERIC(18,8) INR; every tenant-owned row carries team_id."""
import uuid
from datetime import date, datetime
from decimal import Decimal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBED_DIM = 384
Money = Numeric(18, 8)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), dict: JSONB, list: JSONB, uuid.UUID: UUID(as_uuid=True), Decimal: Money}


def pk() -> Mapped[uuid.UUID]:
    return mapped_column(primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))


def now() -> Mapped[datetime]:
    return mapped_column(server_default=func.now())


def team_fk(**kw) -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), **kw)


# --- tenancy -------------------------------------------------------------------------------------
class Team(Base):
    __tablename__ = "teams"
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(140), unique=True)
    status: Mapped[str] = mapped_column(String(16), server_default="active")
    origin: Mapped[str] = mapped_column(String(16), server_default="admin")  # admin | evaluator | demo | system
    rpm_limit: Mapped[int] = mapped_column(Integer, server_default="60")
    monthly_token_limit: Mapped[int | None] = mapped_column(BigInteger)
    monthly_budget_inr: Mapped[Decimal] = mapped_column(server_default="100")
    daily_budget_inr: Mapped[Decimal | None]
    blocked_topics: Mapped[list] = mapped_column(server_default="[]")
    routing_policy: Mapped[str] = mapped_column(String(20), server_default="BALANCED")
    routing_weights: Mapped[dict | None]
    cache_enabled: Mapped[bool] = mapped_column(Boolean, server_default="true")
    cache_ttl_s: Mapped[int] = mapped_column(Integer, server_default="3600")
    cache_threshold: Mapped[float] = mapped_column(Float, server_default="0.72")
    created_at: Mapped[datetime] = now()
    __table_args__ = (
        CheckConstraint("routing_policy in ('CHEAPEST','FASTEST','BEST_QUALITY','BALANCED')", name="ck_team_policy"),
        CheckConstraint("rpm_limit >= 0 and monthly_budget_inr >= 0", name="ck_team_limits"),
    )


class ApiKey(Base):
    __tablename__ = "api_keys"
    id: Mapped[uuid.UUID] = pk()
    team_id: Mapped[uuid.UUID] = team_fk(index=True)
    name: Mapped[str] = mapped_column(String(120))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefix: Mapped[str] = mapped_column(String(24))
    rpm_limit: Mapped[int | None]
    revoked_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = now()


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    actor: Mapped[str] = mapped_column(String(160))
    action: Mapped[str] = mapped_column(String(80), index=True)
    target_type: Mapped[str] = mapped_column(String(40))
    target_id: Mapped[str] = mapped_column(String(160))
    detail: Mapped[dict] = mapped_column(server_default="{}")
    created_at: Mapped[datetime] = now()


# --- providers and pricing -----------------------------------------------------------------------
class ProviderModel(Base):
    __tablename__ = "provider_models"
    id: Mapped[str] = mapped_column(String(120), primary_key=True)  # "<provider>:<model>"
    provider: Mapped[str] = mapped_column(String(40), index=True)
    model: Mapped[str] = mapped_column(String(120))
    display_name: Mapped[str] = mapped_column(String(120))
    credential_ref: Mapped[str] = mapped_column(String(60))  # name of the environment secret, never its value
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="true")
    capabilities: Mapped[dict] = mapped_column(server_default="{}")
    context_window: Mapped[int]
    max_output_tokens: Mapped[int]
    quality_prior: Mapped[float] = mapped_column(Float)  # configured starting value, 0..1
    quality_measured: Mapped[float | None]  # from evaluation runs only
    quality_samples: Mapped[int] = mapped_column(Integer, server_default="0")
    latency_prior_ms: Mapped[int] = mapped_column(Integer, server_default="1500")
    rpm_limit: Mapped[int | None]
    rpd_limit: Mapped[int | None]
    created_at: Mapped[datetime] = now()


class ModelPrice(Base):
    __tablename__ = "model_prices"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    model_id: Mapped[str] = mapped_column(ForeignKey("provider_models.id", ondelete="CASCADE"))
    input_per_m_usd: Mapped[Decimal]
    output_per_m_usd: Mapped[Decimal]
    effective_from: Mapped[datetime]
    effective_until: Mapped[datetime | None]
    source: Mapped[str] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("model_id", "effective_from"),)


class FxRate(Base):
    __tablename__ = "fx_rates"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    usd_inr: Mapped[Decimal]
    source: Mapped[str] = mapped_column(Text)
    effective_from: Mapped[datetime] = now()


class HealthEvent(Base):
    __tablename__ = "health_events"
    id: Mapped[uuid.UUID] = pk()
    model_id: Mapped[str] = mapped_column(String(120))
    from_state: Mapped[str] = mapped_column(String(12))
    to_state: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = now()
    __table_args__ = (Index("ix_health_model_time", "model_id", "created_at"),)


# --- finops --------------------------------------------------------------------------------------
class BudgetPeriod(Base):
    __tablename__ = "budget_periods"
    team_id: Mapped[uuid.UUID] = team_fk(primary_key=True)
    kind: Mapped[str] = mapped_column(String(5), primary_key=True)  # month | day
    start: Mapped[date] = mapped_column(Date, primary_key=True)
    spent_inr: Mapped[Decimal] = mapped_column(server_default="0")
    reserved_inr: Mapped[Decimal] = mapped_column(server_default="0")
    tokens_spent: Mapped[int] = mapped_column(BigInteger, server_default="0")
    tokens_reserved: Mapped[int] = mapped_column(BigInteger, server_default="0")
    __table_args__ = (CheckConstraint("spent_inr >= 0 and reserved_inr >= 0 and tokens_reserved >= 0", name="ck_budget_nonneg"),)


class Reservation(Base):
    __tablename__ = "reservations"
    id: Mapped[uuid.UUID] = pk()
    request_id: Mapped[str] = mapped_column(String(48), index=True)
    team_id: Mapped[uuid.UUID] = team_fk()
    month: Mapped[date] = mapped_column(Date)
    day: Mapped[date] = mapped_column(Date)
    amount_inr: Mapped[Decimal]
    tokens: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(10), server_default="held")  # held | settled | released | expired
    created_at: Mapped[datetime] = now()
    expires_at: Mapped[datetime]
    __table_args__ = (Index("ix_res_held", "expires_at", postgresql_where=text("status = 'held'")),)


class LedgerEntry(Base):
    __tablename__ = "ledger"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(48))
    seq: Mapped[int] = mapped_column(Integer, server_default="0")
    team_id: Mapped[uuid.UUID] = team_fk()
    api_key_id: Mapped[uuid.UUID | None]
    kind: Mapped[str] = mapped_column(String(12))  # provider | cache_hit
    traffic: Mapped[str] = mapped_column(String(12), server_default="live")
    provider: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(120))
    price_id: Mapped[int | None]
    usd_inr: Mapped[Decimal]
    input_tokens: Mapped[int] = mapped_column(server_default="0")
    output_tokens: Mapped[int] = mapped_column(server_default="0")
    usage_source: Mapped[str] = mapped_column(String(12))  # provider | estimated | none
    cost_inr: Mapped[Decimal] = mapped_column(server_default="0")  # metered at published list price
    cache_saved_inr: Mapped[Decimal] = mapped_column(server_default="0")
    routing_saved_inr: Mapped[Decimal] = mapped_column(server_default="0")
    simulated: Mapped[bool] = mapped_column(Boolean, server_default="false")
    created_at: Mapped[datetime] = now()
    __table_args__ = (UniqueConstraint("request_id", "seq"), Index("ix_ledger_team_time", "team_id", "created_at"), Index("ix_ledger_time", "created_at"))


# --- traces --------------------------------------------------------------------------------------
class Trace(Base):
    __tablename__ = "traces"
    request_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    parent_id: Mapped[str | None] = mapped_column(String(80), index=True)
    team_id: Mapped[uuid.UUID] = team_fk()
    api_key_id: Mapped[uuid.UUID | None]
    traffic: Mapped[str] = mapped_column(String(12), server_default="live")
    requested_model: Mapped[str] = mapped_column(String(160))
    provider: Mapped[str | None] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(120))
    routing_policy: Mapped[str | None] = mapped_column(String(20))
    stream: Mapped[bool] = mapped_column(Boolean, server_default="false")
    status: Mapped[int]
    error_code: Mapped[str | None] = mapped_column(String(60))
    input_tokens: Mapped[int] = mapped_column(server_default="0")
    output_tokens: Mapped[int] = mapped_column(server_default="0")
    usage_source: Mapped[str] = mapped_column(String(12), server_default="none")
    cost_inr: Mapped[Decimal] = mapped_column(server_default="0")
    latency_ms: Mapped[float]
    overhead_ms: Mapped[float | None]
    ttft_ms: Mapped[float | None]
    cache: Mapped[str] = mapped_column(String(12), server_default="bypass")  # exact | semantic | miss | bypass
    fallback_used: Mapped[bool] = mapped_column(Boolean, server_default="false")
    chaos_injected: Mapped[bool] = mapped_column(Boolean, server_default="false")
    chaos_target: Mapped[str | None] = mapped_column(String(80))
    pii_count: Mapped[int] = mapped_column(server_default="0")
    pii_types: Mapped[dict] = mapped_column(server_default="{}")
    guardrail: Mapped[str] = mapped_column(String(24), server_default="passed")
    schema_result: Mapped[str | None] = mapped_column(String(16))
    prompt_name: Mapped[str | None] = mapped_column(String(120))
    prompt_version: Mapped[int | None]
    experiment_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    variant: Mapped[str | None] = mapped_column(String(12))
    simulated: Mapped[bool] = mapped_column(Boolean, server_default="false")
    spans: Mapped[list] = mapped_column(server_default="[]")
    decision: Mapped[dict] = mapped_column(server_default="{}")
    attempts: Mapped[list] = mapped_column(server_default="[]")
    created_at: Mapped[datetime]
    __table_args__ = (Index("ix_traces_time", "created_at"), Index("ix_traces_team_time", "team_id", "created_at"))


class DeadLetter(Base):
    __tablename__ = "dead_letters"
    id: Mapped[uuid.UUID] = pk()
    stream_id: Mapped[str] = mapped_column(String(40), unique=True)
    reason: Mapped[str] = mapped_column(String(300))
    payload: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = now()


# --- cache ---------------------------------------------------------------------------------------
class CacheEntry(Base):
    __tablename__ = "cache_entries"
    id: Mapped[uuid.UUID] = pk()
    team_id: Mapped[uuid.UUID] = team_fk()
    scope_hash: Mapped[str] = mapped_column(String(64))
    query_hash: Mapped[str] = mapped_column(String(64))
    guard: Mapped[str] = mapped_column(String(200), server_default="")  # numbers and negations that must match exactly
    query_preview: Mapped[str] = mapped_column(String(160))
    embedding = mapped_column(Vector(EMBED_DIM))  # filled when a similar question first arrives
    question: Mapped[str | None] = mapped_column(Text)  # kept only until the embedding exists
    response: Mapped[dict]
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(120))
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    cost_inr: Mapped[Decimal]
    hits: Mapped[int] = mapped_column(server_default="0")
    created_at: Mapped[datetime] = now()
    expires_at: Mapped[datetime]
    __table_args__ = (UniqueConstraint("team_id", "scope_hash", "query_hash"), Index("ix_cache_expiry", "expires_at"), Index("ix_cache_guard", "team_id", "scope_hash", "guard"))


# --- prompts and evaluation ----------------------------------------------------------------------
class Prompt(Base):
    __tablename__ = "prompts"
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(120), unique=True)
    description: Mapped[str] = mapped_column(Text, server_default="")
    restricted: Mapped[bool] = mapped_column(Boolean, server_default="false")  # true: only teams in prompt_permissions
    created_at: Mapped[datetime] = now()


class PromptPermission(Base):
    __tablename__ = "prompt_permissions"
    prompt_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("prompts.id", ondelete="CASCADE"), primary_key=True)
    team_id: Mapped[uuid.UUID] = team_fk(primary_key=True)


class PromptVersion(Base):
    __tablename__ = "prompt_versions"
    id: Mapped[uuid.UUID] = pk()
    prompt_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("prompts.id", ondelete="CASCADE"))
    version: Mapped[int]
    content: Mapped[str] = mapped_column(Text)
    variables: Mapped[list] = mapped_column(server_default="[]")
    content_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(10), server_default="draft")
    created_by: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = now()
    __table_args__ = (
        UniqueConstraint("prompt_id", "version"),
        Index("uq_prompt_active", "prompt_id", unique=True, postgresql_where=text("status = 'active'")),
        CheckConstraint("status in ('draft','candidate','active','archived')", name="ck_prompt_status"),
    )


class PromptActivation(Base):
    __tablename__ = "prompt_activations"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    prompt_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("prompts.id", ondelete="CASCADE"), index=True)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("prompt_versions.id", ondelete="CASCADE"))
    previous_version_id: Mapped[uuid.UUID | None]
    action: Mapped[str] = mapped_column(String(10))  # promote | rollback
    actor: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = now()


class Dataset(Base):
    __tablename__ = "datasets"
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(120), unique=True)
    description: Mapped[str] = mapped_column(Text, server_default="")
    created_at: Mapped[datetime] = now()


class DatasetVersion(Base):
    __tablename__ = "dataset_versions"
    id: Mapped[uuid.UUID] = pk()
    dataset_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"))
    version: Mapped[int]
    items: Mapped[list]
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = now()
    __table_args__ = (UniqueConstraint("dataset_id", "version"),)


class EvalRun(Base):
    __tablename__ = "eval_runs"
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(160))
    dataset_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("dataset_versions.id"))
    variants: Mapped[list]  # [{label, prompt_version_id, prompt_version, model}]
    config: Mapped[dict] = mapped_column(server_default="{}")
    status: Mapped[str] = mapped_column(String(12), server_default="queued")  # queued | running | paused | completed | failed
    note: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[dict | None]
    created_by: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = now()
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    resume_after: Mapped[datetime | None]


class EvalResult(Base):
    __tablename__ = "eval_results"
    id: Mapped[uuid.UUID] = pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"))
    variant: Mapped[int]
    item: Mapped[int]
    passed: Mapped[bool]
    checks: Mapped[list]
    output: Mapped[str] = mapped_column(Text)
    schema_valid: Mapped[bool | None]
    safety_violation: Mapped[bool] = mapped_column(Boolean, server_default="false")
    judge_score: Mapped[float | None]  # LLM judge, reported separately from accuracy
    latency_ms: Mapped[float]
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    cost_inr: Mapped[Decimal]
    model: Mapped[str] = mapped_column(String(160))
    request_id: Mapped[str | None] = mapped_column(String(48))
    simulated: Mapped[bool] = mapped_column(Boolean, server_default="false")
    __table_args__ = (UniqueConstraint("run_id", "variant", "item"),)


# --- experiments ---------------------------------------------------------------------------------
class Experiment(Base):
    __tablename__ = "experiments"
    id: Mapped[uuid.UUID] = pk()
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(8))  # ab | shadow
    team_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"))
    control_model: Mapped[str | None] = mapped_column(String(120))  # ab only; null = normal routing
    candidate_model: Mapped[str] = mapped_column(String(120))
    traffic_pct: Mapped[int]
    status: Mapped[str] = mapped_column(String(10), server_default="running")  # running | stopped
    created_by: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = now()
    stopped_at: Mapped[datetime | None]
    __table_args__ = (CheckConstraint("traffic_pct between 0 and 100", name="ck_exp_pct"), CheckConstraint("kind in ('ab','shadow')", name="ck_exp_kind"))


class ShadowResult(Base):
    __tablename__ = "shadow_results"
    id: Mapped[uuid.UUID] = pk()
    experiment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("experiments.id", ondelete="CASCADE"), index=True)
    primary_request_id: Mapped[str] = mapped_column(String(48), unique=True)
    primary_model: Mapped[str] = mapped_column(String(160))
    candidate_model: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(12))
    similarity: Mapped[float | None]
    tool_calls_match: Mapped[bool | None]
    primary_latency_ms: Mapped[float]
    candidate_latency_ms: Mapped[float | None]
    primary_cost_inr: Mapped[Decimal]
    candidate_cost_inr: Mapped[Decimal | None]
    created_at: Mapped[datetime] = now()


# --- refund agent (mock commerce data) -----------------------------------------------------------
class PlatformMeta(Base):
    __tablename__ = "platform_meta"
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(20), index=True)
    product: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(40))
    unit_price_inr: Mapped[Decimal]
    quantity: Mapped[int]
    returned_quantity: Mapped[int]  # units the customer is returning
    status: Mapped[str] = mapped_column(String(20))
    condition: Mapped[str] = mapped_column(String(30))  # intact | damaged | used
    disputed: Mapped[bool] = mapped_column(Boolean, server_default="false")
    ordered_days_ago: Mapped[int]
    delivered_days_ago: Mapped[int | None]
    scenario: Mapped[str] = mapped_column(String(120))


class RefundPolicy(Base):
    __tablename__ = "refund_policies"
    category: Mapped[str] = mapped_column(String(40), primary_key=True)
    window_days: Mapped[int]
    damaged_window_days: Mapped[int]
    restocking_fee_pct: Mapped[int]
    refundable: Mapped[bool]
    text: Mapped[str] = mapped_column(Text)


class AgentSession(Base):
    __tablename__ = "agent_sessions"
    id: Mapped[uuid.UUID] = pk()
    customer_id: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = now()


class AgentMessage(Base):
    __tablename__ = "agent_messages"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_sessions.id", ondelete="CASCADE"), index=True)
    message: Mapped[dict]  # OpenAI message, PII already redacted
    created_at: Mapped[datetime] = now()


class RefundConfirmation(Base):
    __tablename__ = "refund_confirmations"
    id: Mapped[uuid.UUID] = pk()
    session_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_sessions.id", ondelete="CASCADE"))
    order_id: Mapped[str] = mapped_column(String(20))
    amount_inr: Mapped[Decimal]
    token_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(10), server_default="pending")  # pending | confirmed | used | declined
    expires_at: Mapped[datetime]
    created_at: Mapped[datetime] = now()


class Refund(Base):
    __tablename__ = "refunds"
    id: Mapped[uuid.UUID] = pk()
    order_id: Mapped[str] = mapped_column(String(20))
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agent_sessions.id", ondelete="CASCADE"))  # null: seeded
    amount_inr: Mapped[Decimal]
    status: Mapped[str] = mapped_column(String(16), server_default="initiated")
    created_at: Mapped[datetime] = now()
    # Demo sessions are independent: one refund per order per session.
    __table_args__ = (UniqueConstraint("order_id", "session_id", postgresql_nulls_not_distinct=True),)
