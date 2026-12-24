"""Versioned prices. Cost is metered at the vendor's published list price, in INR.

On free tiers the money actually billed is zero, so `cost_inr` is a metered figure, not an invoice. The dashboard labels
it that way.
"""
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import text

M = Decimal(1_000_000)


@dataclass(frozen=True)
class Price:
    id: int
    input_usd: Decimal
    output_usd: Decimal


@dataclass(frozen=True)
class PriceBook:
    prices: dict[str, Price]
    usd_inr: Decimal

    def cost(self, model_id: str, input_tokens: int, output_tokens: int) -> Decimal:
        p = self.prices[model_id]
        return ((p.input_usd * input_tokens + p.output_usd * output_tokens) / M * self.usd_inr).quantize(Decimal("0.00000001"))


async def load_price_book(db) -> PriceBook:
    rows = await db.execute(text(
        "SELECT DISTINCT ON (model_id) model_id, id, input_per_m_usd, output_per_m_usd FROM model_prices "
        "WHERE effective_from <= now() AND (effective_until IS NULL OR effective_until > now()) ORDER BY model_id, effective_from DESC"))
    prices = {r.model_id: Price(r.id, r.input_per_m_usd, r.output_per_m_usd) for r in rows}
    fx = (await db.execute(text("SELECT usd_inr FROM fx_rates WHERE effective_from <= now() ORDER BY effective_from DESC, id DESC LIMIT 1"))).scalar_one()
    return PriceBook(prices, fx)


def estimate_tokens(chars: int) -> int:
    """Upper-leaning estimate used only for reservations. Reconciliation uses provider-reported usage."""
    return chars // 3 + 8
