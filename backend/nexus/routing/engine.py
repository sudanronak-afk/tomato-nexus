"""Policy routing: hard eligibility first, then a weighted, explainable score. Pure functions, no I/O."""
from dataclasses import dataclass, field
from decimal import Decimal

POLICIES: dict[str, dict[str, float]] = {
    "CHEAPEST": {"quality": 0.02, "reliability": 0.10, "suitability": 0.02, "cost": 0.84, "latency": 0.02},
    "FASTEST": {"quality": 0.02, "reliability": 0.10, "suitability": 0.02, "cost": 0.02, "latency": 0.84},
    "BEST_QUALITY": {"quality": 0.82, "reliability": 0.10, "suitability": 0.04, "cost": 0.02, "latency": 0.02},
    "BALANCED": {"quality": 0.30, "reliability": 0.25, "suitability": 0.10, "cost": 0.20, "latency": 0.15},
}
ADAPTIVE_FULL_SAMPLES = 50  # live metrics reach full weight only after this many requests
QUALITY_FULL_SAMPLES = 20


@dataclass
class Needs:
    input_tokens: int
    max_output_tokens: int
    tools: bool = False
    json_schema: bool = False
    json_mode: bool = False
    vision: bool = False
    streaming: bool = False


@dataclass
class Candidate:
    id: str
    provider: str
    model: str
    capabilities: dict
    context_window: int
    max_output: int
    quality_prior: float
    quality_measured: float | None
    quality_samples: int
    latency_prior_ms: float
    est_cost: Decimal
    credential: bool = True
    enabled: bool = True
    breaker: str = "CLOSED"
    live_latency_ms: float | None = None
    live_success: float | None = None
    live_samples: int = 0
    rpm_used: int = 0
    rpm_limit: int | None = None
    rpd_used: int = 0
    rpd_limit: int | None = None
    cooldown_s: float = 0

    @property
    def quality(self) -> float:
        if self.quality_measured is None:
            return self.quality_prior
        w = min(1.0, self.quality_samples / QUALITY_FULL_SAMPLES)
        return (1 - w) * self.quality_prior + w * self.quality_measured

    @property
    def latency(self) -> float:
        if self.live_latency_ms is None:
            return self.latency_prior_ms
        w = min(1.0, self.live_samples / ADAPTIVE_FULL_SAMPLES)
        # Bounded: live data may move latency by at most 4x from its configured prior.
        live = min(max(self.live_latency_ms, self.latency_prior_ms / 4), self.latency_prior_ms * 4)
        return (1 - w) * self.latency_prior_ms + w * live

    @property
    def reliability(self) -> float:
        if self.live_success is None:
            return 0.98
        w = min(1.0, self.live_samples / ADAPTIVE_FULL_SAMPLES)
        return (1 - w) * 0.98 + w * self.live_success


@dataclass
class Decision:
    policy: str
    weights: dict[str, float]
    ranked: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    pinned: str | None = None
    experiment: dict | None = None

    def as_dict(self) -> dict:
        return {"policy": self.policy, "weights": self.weights, "ranked": self.ranked, "rejected": self.rejected, "pinned": self.pinned, "experiment": self.experiment}


def capability_gap(c: Candidate, n: Needs) -> str | None:
    cap = c.capabilities
    if n.tools and not cap.get("tools"):
        return "does not support tool calls"
    if n.json_schema and not cap.get("json_schema"):
        return "does not support JSON-schema output"
    if n.json_schema and n.tools and not cap.get("json_schema_with_tools"):
        return "cannot combine JSON-schema output with tools"
    if n.vision and not cap.get("vision"):
        return "does not accept images"
    if n.input_tokens + n.max_output_tokens > c.context_window:
        return f"context window too small ({c.context_window} tokens)"
    if n.max_output_tokens > c.max_output:
        return f"output limit too small ({c.max_output} tokens)"
    return None


def rejection(c: Candidate, n: Needs, budget_left: Decimal, quota_share: float = 1.0) -> tuple[str, str] | None:
    if not c.enabled:
        return "disabled", "disabled by an administrator"
    if not c.credential:
        return "no_credential", "provider credential is not configured"
    if gap := capability_gap(c, n):
        return "capability", gap
    if c.breaker == "OPEN":
        return "circuit_open", "circuit breaker is open"
    if c.cooldown_s > 0:
        return "cooling_down", f"provider asked us to wait {c.cooldown_s:.0f}s after a 429"
    if c.rpm_limit is not None and c.rpm_used >= c.rpm_limit:
        return "provider_quota", f"provider limit of {c.rpm_limit} requests a minute is used up"
    if c.rpd_limit is not None and c.rpd_used >= int(c.rpd_limit * quota_share):
        return "provider_quota", f"provider limit of {int(c.rpd_limit * quota_share)} requests a day is used up"
    if c.est_cost > budget_left:
        return "budget", f"estimated cost ₹{c.est_cost:.4f} exceeds the remaining budget"
    return None


def _norm(v: float, lo: float, hi: float) -> float:
    return 0.0 if hi <= lo else (v - lo) / (hi - lo)


def decide(cands: list[Candidate], needs: Needs, policy: str, budget_left: Decimal, weights: dict | None = None,
           pinned: str | None = None, quota_share: float = 1.0) -> Decision:
    w = {**POLICIES[policy], **(weights or {})}
    d = Decision(policy, w, pinned=pinned)
    ok: list[Candidate] = []
    for c in cands:
        if r := rejection(c, needs, budget_left, quota_share):
            d.rejected.append({"id": c.id, "provider": c.provider, "model": c.model, "code": r[0], "reason": r[1]})
        else:
            ok.append(c)
    if not ok:
        return d
    costs, lats = [float(c.est_cost) for c in ok], [c.latency for c in ok]
    for c in ok:
        extras = [c.capabilities.get(k, False) for k in ("tools", "json_schema", "json_schema_with_tools", "vision")]
        parts = {
            "quality": c.quality,
            "reliability": c.reliability * (0.5 if c.breaker == "HALF_OPEN" else 1.0),
            "suitability": sum(map(bool, extras)) / len(extras),
            "cost": _norm(float(c.est_cost), min(costs), max(costs)),
            "latency": _norm(c.latency, min(lats), max(lats)),
        }
        score = w["quality"] * parts["quality"] + w["reliability"] * parts["reliability"] + w["suitability"] * parts["suitability"] - w["cost"] * parts["cost"] - w["latency"] * parts["latency"]
        d.ranked.append({
            "id": c.id, "provider": c.provider, "model": c.model, "score": round(score, 4), "parts": {k: round(v, 4) for k, v in parts.items()},
            "est_cost_inr": float(c.est_cost), "latency_ms": round(c.latency), "breaker": c.breaker,
            "quality_source": "measured" if c.quality_measured is not None else "prior",
        })
    d.ranked.sort(key=lambda r: (r["id"] != pinned, -r["score"], r["id"]))
    return d
