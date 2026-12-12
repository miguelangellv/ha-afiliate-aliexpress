"""Tests for the pure aggregation helpers."""

from __future__ import annotations

import itertools

from custom_components.aliexpress_affiliate.aggregation import (
    aggregate_orders,
    iter_windows,
    order_commission_cents,
    order_key,
    order_sales_cents,
    parse_datetime,
    to_cents,
)


def test_to_cents() -> None:
    """Money values arrive as strings or numbers."""
    assert to_cents(1000) == 1000
    assert to_cents("250") == 250
    assert to_cents(12.9) == 12
    assert to_cents(None) == 0
    assert to_cents("not-a-number") == 0


def test_order_amounts_by_status() -> None:
    """Paid orders use paid fields, settled ones use finished fields."""
    paid = {
        "paid_amount": 1000,
        "finished_amount": 1500,
        "estimated_paid_commission": 50,
        "estimated_finished_commission": 80,
        "new_buyer_bonus_commission": 5,
    }
    assert order_sales_cents(paid, paid=True) == 1000
    assert order_commission_cents(paid, paid=True) == 55

    assert order_sales_cents(paid, paid=False) == 1500
    assert order_commission_cents(paid, paid=False) == 85

    # Finished values are optional: fall back to the paid ones.
    fallback = {"paid_amount": 700, "estimated_paid_commission": 35}
    assert order_sales_cents(fallback, paid=False) == 700
    assert order_commission_cents(fallback, paid=False) == 35


def test_aggregate_orders() -> None:
    """Aggregation sums sales, commissions, orders and keeps the currency."""
    paid = [
        {
            "paid_amount": 1000,
            "estimated_paid_commission": 50,
            "new_buyer_bonus_commission": 5,
            "settled_currency": "USD",
        },
        {"paid_amount": "250", "estimated_paid_commission": "10"},
    ]
    totals = aggregate_orders(paid, paid=True)
    assert totals.sales_cents == 1250
    assert totals.commission_cents == 65
    assert totals.orders == 2
    assert totals.currency == "USD"


def test_order_key_is_stable() -> None:
    """Different order lines must not collide."""
    assert order_key({"sub_order_id": 123, "order_id": 9}) == "123"
    assert order_key({"order_number": 456}) == "456"
    assert order_key({"order_id": 9, "product_id": 1, "paid_time": "x"}) == "9:1:x"
    assert order_key({}) is None


def test_iter_windows_covers_the_whole_range() -> None:
    """Windows are adjacent and never exceed the chunk size."""
    start = parse_datetime("2026-01-01T00:00:00+00:00")
    end = parse_datetime("2026-03-01T00:00:00+00:00")
    windows = list(iter_windows(start, end, 30))

    assert windows[0][0] == start
    assert windows[-1][1] == end
    assert all(a[1] == b[0] for a, b in itertools.pairwise(windows))
    assert all((b - a).days <= 30 for a, b in windows)


def test_parse_datetime() -> None:
    """Naive values are assumed to be UTC; invalid ones are ignored."""
    parsed = parse_datetime("2026-01-01T00:00:00")
    assert parsed is not None
    assert parsed.tzinfo is not None
    assert parse_datetime("garbage") is None
    assert parse_datetime(None) is None
