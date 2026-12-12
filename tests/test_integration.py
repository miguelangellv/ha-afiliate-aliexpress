"""Integration-level tests for the AliExpress Affiliate integration."""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.components.sensor import SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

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
)
from custom_components.aliexpress_affiliate.portals import (
    AliExpressPortalsClient,
    PortalsAuthError,
)
from custom_components.aliexpress_affiliate.sensor import SENSOR_DESCRIPTIONS

COOKIE = "x_alimid=1; lzd_uid=2; JSESSIONID=x"

ROWS: dict[str, list[dict[str, Any]]] = {}


def _reset_rows() -> None:
    ROWS.clear()
    ROWS.update(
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
    return list(ROWS.get(order_status, []))


def patch_report():
    """Patch the Portals client with the fake report rows."""
    return patch.object(
        AliExpressPortalsClient, "async_get_orders", new=_fake_get_orders
    )


def _make_entry(lookback: int = 30) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data={CONF_COOKIE: COOKIE},
        options={CONF_LOOKBACK_DAYS: lookback, CONF_UPDATE_INTERVAL: 30},
        unique_id="portals_1",
    )


def _state(hass: HomeAssistant, entry: MockConfigEntry, key: str):
    """Return the state object of a sensor."""
    registry = er.async_get(hass)
    entity_id = next(
        entity.entity_id
        for entity in registry.entities.values()
        if entity.unique_id == f"{entry.entry_id}_{key}"
    )
    return hass.states.get(entity_id)


async def test_setup_and_sensor_metadata(hass: HomeAssistant, caplog) -> None:
    """The integration creates the four sensors with the right state classes."""
    _reset_rows()
    entry = _make_entry()
    entry.add_to_hass(hass)

    with patch_report():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert float(_state(hass, entry, "final_sales").state) == 30.0
    assert float(_state(hass, entry, "final_commissions").state) == 1.55
    assert float(_state(hass, entry, "pending_sales").state) == 12.0
    assert float(_state(hass, entry, "pending_commissions").state) == 0.6

    descriptions = {description.key: description for description in SENSOR_DESCRIPTIONS}
    assert descriptions["final_sales"].state_class is SensorStateClass.TOTAL_INCREASING
    assert descriptions["final_commissions"].state_class is (
        SensorStateClass.TOTAL_INCREASING
    )
    assert descriptions["pending_sales"].state_class is SensorStateClass.TOTAL
    assert descriptions["pending_commissions"].state_class is SensorStateClass.TOTAL

    # Money + total_increasing is rejected by Home Assistant, so the final
    # sensors must not declare the monetary device class.
    assert descriptions["final_sales"].device_class is None
    assert descriptions["final_commissions"].device_class is None
    assert "impossible considering device class" not in caplog.text


async def test_settled_totals_only_grow_and_persist(hass: HomeAssistant) -> None:
    """Settled totals accumulate and survive a reload; pending ones can drop."""
    _reset_rows()
    entry = _make_entry()
    entry.add_to_hass(hass)

    with patch_report():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        ROWS[PORTALS_STATUS_SETTLED].append(
            {
                "sub_order_id": 5,
                "status": PORTALS_STATE_SETTLED,
                "finished_amount": 1000,
                "estimated_finished_commission": 50,
                "settled_currency": "USD",
            }
        )
        ROWS[PORTALS_STATUS_PAID].clear()

        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

        assert float(_state(hass, entry, "final_sales").state) == 40.0
        assert float(_state(hass, entry, "final_commissions").state) == 2.05
        assert float(_state(hass, entry, "pending_sales").state) == 7.0
        assert float(_state(hass, entry, "pending_commissions").state) == 0.35

        # Reloading must not count settled orders twice.
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    assert float(_state(hass, entry, "final_sales").state) == 40.0
    assert float(_state(hass, entry, "final_commissions").state) == 2.05


async def test_options_flow(hass: HomeAssistant) -> None:
    """The options flow updates and reloads the entry."""
    _reset_rows()
    entry = _make_entry()
    entry.add_to_hass(hass)

    with patch_report():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] == "form"

        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {CONF_UPDATE_INTERVAL: 60, CONF_LOOKBACK_DAYS: 90},
        )
        await hass.async_block_till_done()

    assert result["type"] == "create_entry"
    assert entry.options[CONF_UPDATE_INTERVAL] == 60
    assert entry.options[CONF_LOOKBACK_DAYS] == 90
    assert entry.runtime_data.lookback_days == 90


async def test_remove_entry_removes_storage(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Deleting the entry must delete the accumulated settlement data."""
    _reset_rows()
    entry = _make_entry()
    entry.add_to_hass(hass)

    with patch_report():
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    store_key = f"{DOMAIN}.{entry.entry_id}"
    assert store_key in hass_storage

    with patch_report():
        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()

    assert store_key not in hass_storage


async def test_config_flow_invalid_cookie(hass: HomeAssistant) -> None:
    """A rejected cookie keeps the form open with an error."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert result["type"] == "form"
    assert result["step_id"] == "user"

    with patch(
        "custom_components.aliexpress_affiliate.config_flow._async_validate_cookie",
        new=AsyncMock(side_effect=PortalsAuthError("expired")),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_COOKIE: "x_alimid=1; JSESSIONID=bad"}
        )

    assert result["type"] == "form"
    assert result["errors"] == {"base": "invalid_cookie"}
    assert not hass.config_entries.async_entries(DOMAIN)
