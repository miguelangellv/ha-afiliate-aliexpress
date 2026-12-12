"""Data coordinator for the AliExpress Affiliate integration.

Reads the Affiliate Portals report (browser session cookie) and exposes the
aggregated sales and commission totals for the sensors.
"""

from __future__ import annotations

import logging
from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .aggregation import (
    Totals,
    aggregate_orders,
    order_commission_cents,
    order_key,
    order_sales_cents,
    parse_datetime,
)
from .const import (
    CONF_LOOKBACK_DAYS,
    CONF_UPDATE_INTERVAL,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    PORTALS_SETTLEMENT_OVERLAP_DAYS,
    PORTALS_STATE_COMPLETED,
    PORTALS_STATE_PAID,
    PORTALS_STATE_SETTLED,
    PORTALS_STATUS_PAID,
    PORTALS_STATUS_SETTLED,
    PORTALS_STATUS_SETTLING,
    PORTALS_TIME_PENDING,
    PORTALS_TIME_SETTLED,
    SEEN_RETENTION_DAYS,
    STORE_VERSION,
)
from .portals import AliExpressPortalsClient, PortalsAuthError, PortalsError

_LOGGER = logging.getLogger(__name__)

type AliexpressAffiliateData = dict[str, Any]


class AliExpressPortalsCoordinator(DataUpdateCoordinator[AliexpressAffiliateData]):
    """Poll the AliExpress Portals report with a browser session cookie."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: AliExpressPortalsClient,
    ) -> None:
        """Initialize the coordinator."""
        update_interval = int(
            entry.options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=update_interval),
        )
        self.entry = entry
        self.client = client
        self.lookback_days = int(
            entry.options.get(CONF_LOOKBACK_DAYS, DEFAULT_LOOKBACK_DAYS)
        )
        self._store = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._store_data: dict[str, Any] | None = None

    async def _async_get_store_data(self) -> dict[str, Any] | None:
        """Load the persisted settlement totals once."""
        if self._store_data is None:
            loaded = await self._store.async_load()
            self._store_data = loaded if isinstance(loaded, dict) else {}
        return self._store_data

    async def _async_update_data(self) -> AliexpressAffiliateData:
        """Fetch pending orders and accumulate settlement totals."""
        now = dt_util.utcnow()
        try:
            final = await self._async_collect_settled(now)
            pending = await self._async_collect_pending(now)
        except PortalsAuthError as err:
            # Ask Home Assistant to start the reauthentication flow.
            raise ConfigEntryAuthFailed(str(err)) from err
        except PortalsError as err:
            raise UpdateFailed(str(err)) from err

        return {
            "final": final,
            "pending": pending,
            "last_update": now.isoformat(),
        }

    async def _async_collect_settled(self, now: datetime) -> dict[str, Any]:
        """Accumulate settled rows from the settlement report."""
        store = await self._async_get_store_data()
        checkpoint = parse_datetime(store.get("checkpoint"))
        if checkpoint is None:
            start = now - timedelta(days=self.lookback_days)
        else:
            # Settled rows are immutable: after the first backfill only the
            # recent settlement window is needed. Never exceed the report's
            # date limit, even if the integration was off for a long time.
            start = max(
                checkpoint - timedelta(days=PORTALS_SETTLEMENT_OVERLAP_DAYS),
                now - timedelta(days=self.lookback_days),
            )
            start = min(start, now)

        orders = await self.client.async_get_orders(
            order_time_type=PORTALS_TIME_SETTLED,
            start=start.date(),
            end=now.date(),
            order_status=PORTALS_STATUS_SETTLED,
        )
        settled = [
            order for order in orders if order.get("status") == PORTALS_STATE_SETTLED
        ]
        return await self._async_accumulate_settled(settled, now, PORTALS_STATE_SETTLED)

    async def _async_collect_pending(self, now: datetime) -> dict[str, Any]:
        """Return the current totals for completed or paid, unsettled orders."""
        start = now - timedelta(days=self.lookback_days)
        total = Totals()
        breakdown: dict[str, Any] = {}

        for status, state, paid in (
            (PORTALS_STATUS_PAID, PORTALS_STATE_PAID, True),
            (PORTALS_STATUS_SETTLING, PORTALS_STATE_COMPLETED, False),
        ):
            orders = await self.client.async_get_orders(
                order_time_type=PORTALS_TIME_PENDING,
                start=start.date(),
                end=now.date(),
                order_status=status,
            )
            selected = [order for order in orders if order.get("status") == state]
            status_totals = aggregate_orders(selected, paid=paid)
            total.add(status_totals)
            breakdown[state] = status_totals.as_dict()

        return {
            **total.as_dict(),
            "breakdown": breakdown,
            "window_days": self.lookback_days,
            "statuses": [PORTALS_STATE_PAID, PORTALS_STATE_COMPLETED],
        }

    async def _async_accumulate_settled(
        self,
        orders: list[dict[str, Any]],
        now: datetime,
        status: str,
    ) -> dict[str, Any]:
        """Accumulate settled orders in the persistent store, deduplicated."""
        store = deepcopy(await self._async_get_store_data())
        stored_final = store.get("final") or {}

        seen: dict[str, str] = {
            str(key): str(value) for key, value in (store.get("seen") or {}).items()
        }
        since = store.get("since")
        if since is None:
            since = (now - timedelta(days=self.lookback_days)).isoformat()

        totals = Totals(
            sales_cents=int(stored_final.get("sales_cents", 0)),
            commission_cents=int(stored_final.get("commission_cents", 0)),
            orders=int(stored_final.get("orders", 0)),
            currency=stored_final.get("currency"),
        )

        for order in orders:
            key = order_key(order)
            if key is None or key in seen:
                continue
            seen[key] = now.isoformat()
            totals.sales_cents += order_sales_cents(order, paid=False)
            totals.commission_cents += order_commission_cents(order, paid=False)
            totals.orders += 1
            totals.currency = totals.currency or order.get("settled_currency")

        # Keys must live at least as long as the window they can reappear in.
        # The Portals report always returns the whole lookback window, so
        # pruning before that window has passed would count a settled order
        # twice on a later refresh.
        retention_days = max(SEEN_RETENTION_DAYS, self.lookback_days + 30)
        cutoff = now - timedelta(days=retention_days)
        pruned_seen: dict[str, str] = {}
        for key, value in seen.items():
            parsed = parse_datetime(value)
            if parsed is None or parsed >= cutoff:
                pruned_seen[key] = value

        store["final"] = totals.as_dict()
        store["seen"] = pruned_seen
        store["checkpoint"] = now.isoformat()
        store["since"] = since

        try:
            await self._store.async_save(store)
        except Exception as err:
            _LOGGER.exception("Could not persist AliExpress settlement totals")
            raise UpdateFailed(f"Could not persist totals: {err}") from err

        self._store_data = store
        return {
            **totals.as_dict(),
            "since": since,
            "status": status,
        }
