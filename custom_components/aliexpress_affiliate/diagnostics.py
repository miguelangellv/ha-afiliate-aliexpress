"""Diagnostics support for the AliExpress Affiliate integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_COOKIE, DOMAIN
from .coordinator import AliExpressPortalsCoordinator

TO_REDACT = {CONF_COOKIE}


async def async_get_config_entry_diagnostics(
    _hass: HomeAssistant,
    entry: ConfigEntry,
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator: AliExpressPortalsCoordinator | None = getattr(
        entry, "runtime_data", None
    )
    return {
        "domain": DOMAIN,
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "coordinator": {
            "loaded": coordinator is not None,
            "last_update_success": (
                coordinator.last_update_success if coordinator else None
            ),
            "last_exception": (
                repr(coordinator.last_exception)
                if coordinator and coordinator.last_exception
                else None
            ),
            "data": coordinator.data if coordinator else None,
        },
    }
