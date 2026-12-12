"""Pure helpers to aggregate AliExpress Affiliate orders.

Kept free of Home Assistant imports so they can be unit tested easily.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any


@dataclass(slots=True)
class Totals:
    """Aggregated money totals, kept in cents to avoid float drift."""

    sales_cents: int = 0
    commission_cents: int = 0
    orders: int = 0
    currency: str | None = None

    def add(self, other: Totals) -> None:
        """Add another aggregation to this one."""
        self.sales_cents += other.sales_cents
        self.commission_cents += other.commission_cents
        self.orders += other.orders
        self.currency = self.currency or other.currency

    def as_dict(self) -> dict[str, Any]:
        """Return serializable data."""
        return {
            "sales_cents": self.sales_cents,
            "commission_cents": self.commission_cents,
            "orders": self.orders,
            "currency": self.currency,
        }


def to_cents(value: Any) -> int:
    """Convert an API money value (cents) to int."""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def order_sales_cents(order: dict[str, Any], *, paid: bool) -> int:
    """Return the sales amount of an order in cents.

    Paid orders use ``paid_amount``; completed/settled orders use
    ``finished_amount`` (falling back to ``paid_amount`` when missing).
    """
    if paid:
        return to_cents(order.get("paid_amount"))
    return to_cents(order.get("finished_amount") or order.get("paid_amount"))


def order_commission_cents(order: dict[str, Any], *, paid: bool) -> int:
    """Return the commission of an order in cents (base + new buyer bonus)."""
    if paid:
        base = to_cents(order.get("estimated_paid_commission"))
    else:
        base = to_cents(
            order.get("estimated_finished_commission")
            or order.get("estimated_paid_commission")
        )
    return base + to_cents(order.get("new_buyer_bonus_commission"))


def aggregate_orders(
    orders: list[dict[str, Any]],
    *,
    paid: bool,
) -> Totals:
    """Aggregate a list of orders into sales/commission totals."""
    totals = Totals()
    for order in orders:
        totals.sales_cents += order_sales_cents(order, paid=paid)
        totals.commission_cents += order_commission_cents(order, paid=paid)
        totals.orders += 1
        totals.currency = totals.currency or order.get("settled_currency")
    return totals


def order_key(order: dict[str, Any]) -> str | None:
    """Return a key that uniquely identifies an order line."""
    sub_order_id = order.get("sub_order_id") or order.get("order_number")
    if sub_order_id:
        return str(sub_order_id)
    order_id = order.get("order_id")
    if order_id is not None:
        return f"{order_id}:{order.get('product_id', '')}:{order.get('paid_time', '')}"
    return None


def iter_windows(
    start: datetime, end: datetime, days: int
) -> Iterator[tuple[datetime, datetime]]:
    """Split ``[start, end]`` into adjacent windows of at most ``days`` days."""
    cursor = start
    step = timedelta(days=days)
    while cursor < end:
        window_end = min(cursor + step, end)
        yield cursor, window_end
        cursor = window_end


def parse_datetime(value: Any) -> datetime | None:
    """Parse an ISO datetime, returning None when invalid."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
