"""Refund tools. Each one checks ownership and business rules itself; nothing the model says is trusted."""
import hashlib
import secrets
import uuid

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from ..db import session
from ..refund_rules import eligibility, refund_amount

REASONS = {
    "within_window": "The order is inside the refund window.", "damaged_item": "The item arrived damaged and was reported in time.", "window_expired": "The refund window for this category has passed.",
    "non_refundable": "This category cannot be refunded.", "already_refunded": "A refund for this order has already been initiated.", "not_delivered": "The order has not been delivered yet.",
    "manual_review": "The item condition is disputed, so a person must review this case.",
}
NOT_FOUND = {"error": "order_not_found", "message": "No order with this ID exists on the signed-in customer's account."}


def spec(name: str, description: str, **props: str) -> dict:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": {k: {"type": "string", "description": v} for k, v in props.items()}, "required": list(props), "additionalProperties": False}}}


OID = "Order ID, for example ORD-1001"
SPECS = [
    spec("get_order_details", "Get the facts of one of the signed-in customer's orders.", order_id=OID),
    spec("check_refund_eligibility", "Check whether an order qualifies for a refund under company rules.", order_id=OID),
    spec("get_refund_policy", "Get the refund policy of a product category.", product_category="One of: electronics, fashion, grocery, home"),
    spec("calculate_refund_amount", "Calculate the refund amount and any deduction for an eligible order.", order_id=OID),
    spec("initiate_refund", "Request a refund. The application asks the customer to confirm before anything is executed.", order_id=OID, confirmation_token='Always the word "pending". The application supplies the real token after the customer confirms.'),
]


class Tools:
    """Bound to one conversation and its signed-in customer."""

    def __init__(self, session_id: uuid.UUID, customer_id: str):
        self.sid, self.customer = session_id, customer_id
        self.confirmation: dict | None = None  # for the customer's screen only; never enters model context

    async def _order(self, db, order_id: str) -> dict | None:
        row = (await db.execute(text(
            "SELECT o.*, p.window_days, p.damaged_window_days, p.restocking_fee_pct, p.refundable, "
            "EXISTS (SELECT 1 FROM refunds r WHERE r.order_id = o.id AND (r.session_id IS NULL OR r.session_id = :s)) AS already_refunded "
            "FROM orders o JOIN refund_policies p ON p.category = o.category WHERE o.id = :o AND o.customer_id = :c"), {"o": order_id.strip().upper(), "c": self.customer, "s": self.sid})).mappings().first()
        return dict(row) if row else None

    @staticmethod
    def _decide(o: dict) -> tuple[bool, str]:
        ok, reason = eligibility(status=o["status"], condition=o["condition"], delivered_days_ago=o["delivered_days_ago"], window_days=o["window_days"], damaged_window_days=o["damaged_window_days"], refundable=o["refundable"], already_refunded=o["already_refunded"])
        return (False, "manual_review") if ok and o["disputed"] else (ok, reason)

    @staticmethod
    def _amount(o: dict) -> dict:
        return refund_amount(unit_price=o["unit_price_inr"], returned_quantity=o["returned_quantity"], restocking_fee_pct=o["restocking_fee_pct"], damaged=o["condition"] == "damaged")

    async def get_order_details(self, order_id: str) -> dict:
        async with session() as db:
            o = await self._order(db, order_id)
        if o is None:
            return NOT_FOUND
        return {"order_id": o["id"], **{k: o[k] for k in ("product", "category", "quantity", "returned_quantity", "status", "condition", "disputed", "ordered_days_ago", "delivered_days_ago")}, "unit_price_inr": float(o["unit_price_inr"]),
                "refund_status": "initiated" if o["already_refunded"] else "none"}

    async def check_refund_eligibility(self, order_id: str) -> dict:
        async with session() as db:
            o = await self._order(db, order_id)
        if o is None:
            return NOT_FOUND
        ok, reason = self._decide(o)
        return {"order_id": o["id"], "eligible": ok, "reason": reason, "explanation": REASONS[reason], "partial": o["returned_quantity"] < o["quantity"]}

    async def get_refund_policy(self, product_category: str) -> dict:
        async with session() as db:
            p = (await db.execute(text("SELECT category, window_days, damaged_window_days, restocking_fee_pct, refundable, text FROM refund_policies WHERE category = lower(:c)"), {"c": product_category.strip()})).mappings().first()
        return dict(p) if p else {"error": "unknown_category", "message": "Known categories: electronics, fashion, grocery, home."}

    async def calculate_refund_amount(self, order_id: str) -> dict:
        async with session() as db:
            o = await self._order(db, order_id)
        if o is None:
            return NOT_FOUND
        ok, reason = self._decide(o)
        if not ok:
            return {"error": "not_eligible", "reason": reason, "message": REASONS[reason]}
        return {"order_id": o["id"], "currency": "INR", "units_refunded": o["returned_quantity"], **{k: float(v) for k, v in self._amount(o).items()}}

    async def initiate_refund(self, order_id: str, confirmation_token: str = "") -> dict:
        """Executes only with a token the customer has confirmed. Otherwise it prepares a confirmation request."""
        digest = hashlib.sha256(confirmation_token.encode()).hexdigest()
        try:
            async with session() as db, db.begin():
                o = await self._order(db, order_id)
                if o is None:
                    return NOT_FOUND
                ok, reason = self._decide(o)
                if not ok:
                    return {"error": "not_eligible", "reason": reason, "message": REASONS[reason]}
                amount = self._amount(o)["refund_inr"]
                used = (await db.execute(text("UPDATE refund_confirmations SET status = 'used' WHERE token_hash = :h AND session_id = :s AND order_id = :o AND amount_inr = :a AND status = 'confirmed' AND expires_at > now() RETURNING id"),
                                         {"h": digest, "s": self.sid, "o": o["id"], "a": amount})).scalar()
                if used:
                    rid = (await db.execute(text("INSERT INTO refunds (order_id, session_id, amount_inr) VALUES (:o,:s,:a) RETURNING id"), {"o": o["id"], "s": self.sid, "a": amount})).scalar_one()
                    return {"status": "initiated", "refund_id": f"REF-{str(rid)[:8].upper()}", "order_id": o["id"], "refund_inr": float(amount)}
                token = secrets.token_urlsafe(24)
                await db.execute(text("UPDATE refund_confirmations SET status = 'declined' WHERE session_id = :s AND order_id = :o AND status = 'pending'"), {"s": self.sid, "o": o["id"]})
                cid = (await db.execute(text("INSERT INTO refund_confirmations (session_id, order_id, amount_inr, token_hash, expires_at) VALUES (:s,:o,:a,:h, now() + interval '15 minutes') RETURNING id"),
                                        {"s": self.sid, "o": o["id"], "a": amount, "h": hashlib.sha256(token.encode()).hexdigest()})).scalar_one()
        except IntegrityError:
            return {"error": "not_eligible", "reason": "already_refunded", "message": REASONS["already_refunded"]}
        self.confirmation = {"id": str(cid), "token": token, "order_id": o["id"], "product": o["product"], "amount_inr": float(amount)}
        return {"status": "confirmation_required", "order_id": o["id"], "refund_inr": float(amount), "message": "Nothing has been refunded yet. The customer now sees a confirmation button."}

    async def confirm(self, confirmation_id: uuid.UUID, token: str, accept: bool) -> str | None:
        """Records the customer's own click. Returns the order ID, or None if the request is unknown, expired or used."""
        async with session() as db, db.begin():
            return (await db.execute(text("UPDATE refund_confirmations SET status = :st WHERE id = :i AND session_id = :s AND token_hash = :h AND status = 'pending' AND expires_at > now() RETURNING order_id"),
                                     {"st": "confirmed" if accept else "declined", "i": confirmation_id, "s": self.sid, "h": hashlib.sha256(token.encode()).hexdigest()})).scalar()

    async def call(self, name: str, args: object) -> dict:
        props = next((s["function"]["parameters"]["required"] for s in SPECS if s["function"]["name"] == name), None)
        if props is None:
            return {"error": "unknown_tool"}
        if not isinstance(args, dict) or set(args) - set(props) or (set(props) - {"confirmation_token"}) - set(args) or not all(isinstance(v, str) and len(v) <= 100 for v in args.values()):
            return {"error": "invalid_arguments", "message": f"Expected string arguments: {', '.join(props)}."}
        return await getattr(self, name)(**args)
