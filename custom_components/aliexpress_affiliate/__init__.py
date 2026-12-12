"""AliExpress Affiliate integration for Home Assistant."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .const import CONF_COOKIE, DOMAIN, STORE_VERSION
from .coordinator import AliExpressPortalsCoordinator
from .portals import AliExpressPortalsClient

PLATFORMS: list[Platform] = [Platform.SENSOR]

type AliExpressAffiliateConfigEntry = ConfigEntry[AliExpressPortalsCoordinator]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AliExpressAffiliateConfigEntry,
) -> bool:
    """Set up AliExpress Affiliate from a config entry."""
    session = async_get_clientsession(hass)
    coordinator = AliExpressPortalsCoordinator(
        hass,
        entry,
        AliExpressPortalsClient(session, entry.data[CONF_COOKIE]),
    )

    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(
    hass: HomeAssistant,
    entry: AliExpressAffiliateConfigEntry,
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant,
    entry: AliExpressAffiliateConfigEntry,
) -> None:
    """Remove the persisted settlement totals when the entry is deleted."""
    await Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()
