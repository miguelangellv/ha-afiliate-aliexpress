"""Tests for the AliExpress Portals client and config flow."""

from __future__ import annotations

import asyncio
import json
from datetime import date, timedelta
from typing import Any, Self
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.aliexpress_affiliate.config_flow import (
    _portals_unique_id,
)
from custom_components.aliexpress_affiliate.const import (
    CONF_COOKIE,
    CONF_LOOKBACK_DAYS,
    CONF_UPDATE_INTERVAL,
    DOMAIN,
    PORTALS_STATE_COMPLETED,
    PORTALS_STATE_PAID,
    PORTALS_STATE_SETTLED,
    PORTALS_STATUS_PAID,
    PORTALS_STATUS_SETTLED,
    PORTALS_STATUS_SETTLING,
    PORTALS_TIME_PENDING,
)
from custom_components.aliexpress_affiliate.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.aliexpress_affiliate.portals import (
    AliExpressPortalsClient,
    PortalsApiError,
    PortalsAuthError,
    account_id_from_cookie,
    money_to_cents,
    normalize_cookie,
    normalize_order,
)

START = date(2026, 1, 1)
END = date(2026, 1, 31)


class FakeResponse:
    """Minimal aiohttp response stand-in."""

    def __init__(
        self,
        text: Any,
        *,
        status: int = 200,
        url: str = "https://portals.aliexpress.com/cps/report/fetchEffectData.htm",
    ) -> None:
        self._text = text if isinstance(text, str) else json.dumps(text)
        self.status = status
        self.url = url

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    async def text(self) -> str:
        return self._text


class FakeSession:
    """Return one payload per requested page."""

    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self._pages = pages
        self.calls: list[dict[str, Any]] = []

    def get(self, url: str, *, params: Any, headers: Any, timeout: Any) -> FakeResponse:
        self.calls.append({"url": url, "params": params, "headers": headers})
        page = int(params["page"])
        return FakeResponse(self._pages[page - 1])


def _payload(
    rows: list[dict[str, Any]],
    *,
    page: int = 1,
    total_page: int = 1,
) -> dict[str, Any]:
    return {
        "code": "00",
        "success": True,
        "data": {
            "pageNum": page,
            "pageSize": 20,
            "totalPage": total_page,
            "totals": len(rows),
            "results": rows,
        },
    }


def _row(sub_order_id: int, **extra: Any) -> dict[str, Any]:
    row = {
        "subOrderId": sub_order_id,
        "orderId": sub_order_id,
        "orderStatus": PORTALS_STATE_SETTLED,
        "completedOrderAmount": "10.00",
        "completedPaymentsAmount": "10.00",
        "estimatedCompletedCommission": "0.50",
        "estimatedPaymentCommission": "0.50",
        "newBuyerBonus": "0.00",
        "settledCurrency": "USD",
    }
    row.update(extra)
    return row


def _fetch(session: Any, **kwargs: Any) -> list[dict[str, Any]]:
    client = AliExpressPortalsClient(session, "x_alimid=1; lzd_uid=2; JSESSIONID=x")
    return asyncio.run(
        client.async_get_orders(
            order_time_type=PORTALS_TIME_PENDING,
            start=START,
            end=END,
            order_status=PORTALS_STATUS_SETTLED,
            **kwargs,
        )
    )


def test_money_and_normalization() -> None:
    """Report values are converted to cents and to the shared schema."""
    row = _row(
        7,
        completedPaymentsAmount="11.60",
        completedOrderAmount="8.01",
        estimatedPaymentCommission="0.11",
        estimatedCompletedCommission="0.56",
        newBuyerBonus="0.05",
    )

    assert money_to_cents("11.60") == 1160
    assert money_to_cents(None) == 0

    order = normalize_order(row)
    assert order["sub_order_id"] == 7
    assert order["paid_amount"] == 1160
    assert order["finished_amount"] == 801
    assert order["estimated_paid_commission"] == 11
    assert order["estimated_finished_commission"] == 56
    assert order["new_buyer_bonus_commission"] == 5
    assert order["settled_currency"] == "USD"


def test_pagination_and_request_parameters() -> None:
    """Every page is requested with the session cookie and a valid range."""
    rows_1 = [_row(1), _row(2)]
    rows_2 = [_row(3)]
    session = FakeSession(
        [_payload(rows_1, page=1, total_page=2), _payload(rows_2, page=2)]
    )

    orders = _fetch(session)

    assert [order["sub_order_id"] for order in orders] == [1, 2, 3]
    assert len(session.calls) == 2

    first = session.calls[0]
    assert first["params"]["orderTimeType"] == PORTALS_TIME_PENDING
    assert first["params"]["orderStatus"] == PORTALS_STATUS_SETTLED
    assert first["params"]["searchTime"] == "01-01-2026 to 01-31-2026"
    assert first["headers"]["Cookie"].startswith("x_alimid=1")
    assert session.calls[1]["params"]["page"] == "2"


def test_expired_session_returns_html() -> None:
    """A login page (HTML) means the cookie is no longer valid."""
    session = FakeSession([])
    session.get = lambda *args, **kwargs: FakeResponse(  # type: ignore[method-assign]
        "<html>login</html>"
    )
    with pytest.raises(PortalsAuthError):
        _fetch(session)


def test_error_payload_is_reported() -> None:
    """API error codes are raised instead of returning an empty list."""
    session = FakeSession([])
    session.get = lambda *args, **kwargs: FakeResponse(  # type: ignore[method-assign]
        '{"code":"500","success":false,"message":"boom"}'
    )
    with pytest.raises(PortalsApiError):
        _fetch(session)


def test_cookie_is_cleaned() -> None:
    """A pasted ``Cookie:`` header and line breaks are tolerated."""
    assert normalize_cookie(" Cookie: a=1;\n b=2 ") == "a=1; b=2"


def test_account_id_from_cookie() -> None:
    """A stable account id can be extracted from the session cookie."""
    cookie = "a=1; x_alimid=168622065; lzd_uid=3100000175427; b=2"
    assert account_id_from_cookie(cookie) == "168622065"
    assert _portals_unique_id(cookie) == "portals_168622065"
    assert account_id_from_cookie("nothing=1") is None


PORTALS_ROWS: dict[str, list[dict[str, Any]]] = {}


def _reset_rows() -> None:
    PORTALS_ROWS.clear()
    PORTALS_ROWS.update(
        {
            PORTALS_STATUS_SETTLED: [
                {
                    "sub_order_id": 1,
                    "status": PORTALS_STATE_SETTLED,
                    "finished_amount": 1000,
                    "estimated_finished_commission": 50,
                    "new_buyer_bonus_commission": 5,
                    "settled_currency": "USD",
                },
                {
                    "sub_order_id": 2,
                    "status": PORTALS_STATE_SETTLED,
                    "finished_amount": 2000,
                    "estimated_finished_commission": 100,
                    "settled_currency": "USD",
                },
            ],
            PORTALS_STATUS_PAID: [
                {
                    "sub_order_id": 3,
                    "status": PORTALS_STATE_PAID,
                    "paid_amount": 500,
                    "estimated_paid_commission": 25,
                    "settled_currency": "USD",
                }
            ],
            PORTALS_STATUS_SETTLING: [
                {
                    "sub_order_id": 4,
                    "status": PORTALS_STATE_COMPLETED,
                    "finished_amount": 700,
                    "estimated_finished_commission": 35,
                    "settled_currency": "USD",
                }
            ],
        }
    )


async def _fake_get_orders(
    self: AliExpressPortalsClient,
    *,
    order_time_type: str,
    start: date,
    end: date,
    order_status: str,
    max_pages: int = 200,
) -> list[dict[str, Any]]:
    """Return the rows configured for a report filter."""
    return list(PORTALS_ROWS.get(order_status, []))


def _make_entry(
    cookie: str = "x_alimid=1; lzd_uid=2; JSESSIONID=x", lookback: int = 30
) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data={CONF_COOKIE: cookie},
        options={CONF_LOOKBACK_DAYS: lookback, CONF_UPDATE_INTERVAL: 30},
        unique_id="portals_1",
    )


def _state(hass: HomeAssistant, entry: MockConfigEntry, key: str):
    registry = er.async_get(hass)
    entity_id = next(
        entity.entity_id
        for entity in registry.entities.values()
        if entity.unique_id == f"{entry.entry_id}_{key}"
    )
    return hass.states.get(entity_id)


async def test_portals_setup_and_sensors(hass: HomeAssistant) -> None:
    """The four sensors are computed from the Portals report rows."""
    _reset_rows()
    entry = _make_entry()
    entry.add_to_hass(hass)

    with patch.object(
        AliExpressPortalsClient, "async_get_orders", new=_fake_get_orders
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert float(_state(hass, entry, "final_sales").state) == 30.0
    assert float(_state(hass, entry, "final_commissions").state) == 1.55
    assert float(_state(hass, entry, "pending_sales").state) == 12.0
    assert float(_state(hass, entry, "pending_commissions").state) == 0.6

    attributes = _state(hass, entry, "pending_sales").attributes
    assert attributes["orders"] == 2
    assert attributes["breakdown"][PORTALS_STATE_PAID]["sales"] == 5.0
    assert attributes["breakdown"][PORTALS_STATE_COMPLETED]["sales"] == 7.0

    final = _state(hass, entry, "final_sales").attributes
    assert final["statuses"] == [PORTALS_STATE_SETTLED]


async def test_portals_settled_orders_are_not_counted_twice(
    hass: HomeAssistant,
) -> None:
    """The whole lookback window is re-read, but each order counts only once."""
    _reset_rows()
    entry = _make_entry(lookback=180)
    entry.add_to_hass(hass)

    with patch.object(
        AliExpressPortalsClient, "async_get_orders", new=_fake_get_orders
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        # Simulate a key that is already older than the default 60-day
        # retention: it must still be remembered while it can reappear in the
        # 180-day report window.
        old = (dt_util.utcnow() - timedelta(days=61)).isoformat()
        store = entry.runtime_data._store_data
        store["seen"] = dict.fromkeys(store["seen"], old)

        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

        assert float(_state(hass, entry, "final_sales").state) == 30.0
        assert float(_state(hass, entry, "final_commissions").state) == 1.55

        PORTALS_ROWS[PORTALS_STATUS_SETTLED].append(
            {
                "sub_order_id": 5,
                "status": PORTALS_STATE_SETTLED,
                "finished_amount": 1000,
                "estimated_finished_commission": 50,
                "settled_currency": "USD",
            }
        )
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

    assert float(_state(hass, entry, "final_sales").state) == 40.0
    assert float(_state(hass, entry, "final_commissions").state) == 2.05


async def test_portals_diagnostics_redact_cookie(hass: HomeAssistant) -> None:
    """Diagnostics never expose the session cookie."""
    _reset_rows()
    entry = _make_entry("x_alimid=1; lzd_uid=2; JSESSIONID=super-secret")
    entry.add_to_hass(hass)

    with patch.object(
        AliExpressPortalsClient, "async_get_orders", new=_fake_get_orders
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)

    assert diagnostics["entry"]["data"][CONF_COOKIE] != entry.data[CONF_COOKIE]
    assert "super-secret" not in str(diagnostics)


async def test_config_flow_stores_the_cookie(hass: HomeAssistant) -> None:
    """The flow stores the cookie after validating it."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] == "form"
    assert result["step_id"] == "user"

    cookie = "x_alimid=168622065; lzd_uid=3100000175427; JSESSIONID=abc"
    with patch(
        "custom_components.aliexpress_affiliate.config_flow._async_validate_cookie",
        new=AsyncMock(),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_COOKIE: cookie}
        )
        await hass.async_block_till_done()

    assert result["type"] == "create_entry"
    assert result["data"] == {CONF_COOKIE: cookie}
    assert result["result"].unique_id == "portals_168622065"


async def test_reauth_updates_the_cookie(hass: HomeAssistant) -> None:
    """An expired session can be renewed without recreating the entry."""
    _reset_rows()
    entry = _make_entry()
    entry.add_to_hass(hass)

    with patch.object(
        AliExpressPortalsClient, "async_get_orders", new=_fake_get_orders
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "reauth", "entry_id": entry.entry_id},
        )
        assert result["type"] == "form"
        assert result["step_id"] == "reauth_confirm"

        new_cookie = "x_alimid=1; lzd_uid=2; JSESSIONID=fresh"
        with patch(
            "custom_components.aliexpress_affiliate.config_flow._async_validate_cookie",
            new=AsyncMock(),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_COOKIE: new_cookie}
            )
            await hass.async_block_till_done()

    assert result["type"] == "abort"
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_COOKIE] == new_cookie
