"""Client for the AliExpress Portals order report.

Affiliate Portals renders its "Live order tracking" table from an internal
JSON endpoint (``/cps/report/fetchEffectData.htm``). That endpoint is not part
of any official API: it authenticates with the browser session cookie and is
the only source available to accounts whose API access is blocked (for
example, accounts enrolled in the Influencer Program).

Rows are normalized to the schema used by ``aggregation.py``; in particular,
money is returned in cents as integers.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from datetime import date
from typing import Any

import aiohttp

from .const import (
    PORTALS_MAX_PAGES,
    PORTALS_PAGE_SIZE,
    PORTALS_REFERER,
    PORTALS_URL,
    PORTALS_USER_AGENT,
    REQUEST_TIMEOUT,
)

_LOGGER = logging.getLogger(__name__)


class PortalsError(Exception):
    """Base error raised by the Portals client."""


class PortalsAuthError(PortalsError):
    """The session cookie is missing, expired or rejected."""


class PortalsConnectionError(PortalsError):
    """Could not reach portals.aliexpress.com."""


class PortalsApiError(PortalsError):
    """The report endpoint answered with an error."""


def money_to_cents(value: Any) -> int:
    """Convert a decimal money value (currency units) to cents.

    The Portals report returns strings such as ``"11.60"``.
    """
    try:
        return round(float(value) * 100)
    except (TypeError, ValueError):
        return 0


def normalize_order(row: Mapping[str, Any]) -> dict[str, Any]:
    """Map one report row to the schema used by ``aggregation.py``."""
    return {
        "sub_order_id": row.get("subOrderId") or row.get("orderId"),
        "order_id": row.get("orderId"),
        "status": row.get("orderStatus"),
        "paid_amount": money_to_cents(row.get("completedPaymentsAmount")),
        "finished_amount": money_to_cents(row.get("completedOrderAmount")),
        "estimated_paid_commission": money_to_cents(
            row.get("estimatedPaymentCommission")
        ),
        "estimated_finished_commission": money_to_cents(
            row.get("estimatedCompletedCommission")
        ),
        "new_buyer_bonus_commission": money_to_cents(row.get("newBuyerBonus")),
        "settled_currency": row.get("settledCurrency"),
        "product_title": row.get("productTitle"),
    }


def normalize_cookie(value: str) -> str:
    """Clean a cookie pasted by the user.

    Tolerates a copied ``Cookie:`` prefix and line breaks introduced by the
    browser's network panel.
    """
    cookie = value.strip()
    if cookie.lower().startswith("cookie:"):
        cookie = cookie.split(":", 1)[1].strip()
    return " ".join(cookie.split())


def account_id_from_cookie(cookie: str) -> str | None:
    """Extract a stable AliExpress account id from a session cookie."""
    for name in ("x_alimid", "lzd_uid"):
        match = re.search(rf"(?:^|;\s*){name}=(\d+)", cookie)
        if match:
            return match.group(1)
    return None


def _as_int(value: Any) -> int | None:
    """Best-effort conversion to int."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class AliExpressPortalsClient:  # pylint: disable=too-few-public-methods
    """Read the Portals order report with a browser session cookie."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        cookie: str,
        *,
        timeout: float = REQUEST_TIMEOUT,
    ) -> None:
        """Initialize the client."""
        self._session = session
        self._cookie = normalize_cookie(cookie or "")
        self._timeout = timeout
        if not self._cookie:
            raise PortalsAuthError("The AliExpress session cookie is empty")

    async def _async_fetch_page(
        self,
        *,
        order_time_type: str,
        search_time: str,
        order_status: str,
        page: int,
    ) -> Mapping[str, Any]:
        """Fetch one page of the report."""
        params = {
            "orderTimeType": order_time_type,
            "searchTime": search_time,
            "orderStatus": order_status,
            "page": str(page),
            "pageSize": str(PORTALS_PAGE_SIZE),
        }
        headers = {
            "Cookie": self._cookie,
            "User-Agent": PORTALS_USER_AGENT,
            "Referer": PORTALS_REFERER,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
            "X-Requested-With": "XMLHttpRequest",
        }

        try:
            async with self._session.get(
                PORTALS_URL,
                params=params,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=self._timeout),
            ) as response:
                text = await response.text()
                status = response.status
                final_url = str(response.url)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise PortalsConnectionError(
                f"Error talking to AliExpress Portals: {err}"
            ) from err

        if status in (401, 403) or "/login" in final_url.lower():
            raise PortalsAuthError("The AliExpress session cookie has expired")

        if status >= 400:
            raise PortalsApiError(f"AliExpress Portals returned HTTP {status}")

        try:
            payload = json.loads(text)
        except ValueError as err:
            # An expired session is redirected to the shop login page, which
            # answers with HTML instead of JSON.
            raise PortalsAuthError(
                "The AliExpress session cookie is not valid (HTML response)"
            ) from err

        if not isinstance(payload, dict):
            raise PortalsApiError(f"Unexpected Portals response: {payload!r}")

        if payload.get("success") is False or payload.get("code") not in (
            None,
            "00",
            0,
            "0",
        ):
            code = payload.get("code")
            message = (
                payload.get("message")
                or payload.get("errorMsg")
                or payload.get("msg")
                or "Unknown AliExpress Portals error"
            )
            raise PortalsApiError(f"[{code}] {message}")

        return payload

    async def async_get_orders(
        self,
        *,
        order_time_type: str,
        start: date,
        end: date,
        order_status: str,
        max_pages: int = PORTALS_MAX_PAGES,
    ) -> list[dict[str, Any]]:
        """Return every row of a report, following its pages.

        The report ignores ``pageSize`` and always returns 20 rows per page, so
        pagination is driven by ``totalPage`` from the response.
        """
        search_time = f"{start:%m-%d-%Y} to {end:%m-%d-%Y}"
        orders: list[dict[str, Any]] = []
        page = 1

        while page <= max_pages:
            payload = await self._async_fetch_page(
                order_time_type=order_time_type,
                search_time=search_time,
                order_status=order_status,
                page=page,
            )
            data = payload.get("data")
            rows = data.get("results") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                rows = []
            orders.extend(normalize_order(row) for row in rows if isinstance(row, dict))

            total_pages = (
                _as_int(data.get("totalPage")) if isinstance(data, dict) else None
            )
            if total_pages is not None and page >= total_pages:
                break
            if not rows:
                break
            if total_pages is None and len(rows) < PORTALS_PAGE_SIZE:
                break
            page += 1
        else:
            raise PortalsApiError(
                f"Too many pages (> {max_pages}) for status {order_status!r}"
            )

        _LOGGER.debug(
            "Fetched %s Portals rows with status %s between %s and %s",
            len(orders),
            order_status,
            start,
            end,
        )
        return orders
