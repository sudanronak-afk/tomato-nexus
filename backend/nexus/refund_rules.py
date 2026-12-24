"""Deterministic refund rules. The tools and the evaluation labels both use these; the model never decides."""
from decimal import ROUND_HALF_UP, Decimal


def eligibility(*, status: str, condition: str, delivered_days_ago: int | None, window_days: int, damaged_window_days: int, refundable: bool, already_refunded: bool) -> tuple[bool, str]:
    if already_refunded:
        return False, "already_refunded"
    if status != "delivered" or delivered_days_ago is None:
        return False, "not_delivered"
    if condition == "damaged" and delivered_days_ago <= damaged_window_days:
        return True, "damaged_item"
    if not refundable:
        return False, "non_refundable"
    if delivered_days_ago <= window_days:
        return True, "within_window"
    return False, "window_expired"


def refund_amount(*, unit_price: Decimal, returned_quantity: int, restocking_fee_pct: int, damaged: bool) -> dict:
    gross = unit_price * returned_quantity
    fee = Decimal(0) if damaged else (gross * restocking_fee_pct / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return {"gross_inr": gross, "restocking_fee_inr": fee, "refund_inr": gross - fee}
