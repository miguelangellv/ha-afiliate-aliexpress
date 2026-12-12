"""Config and options flow for the AliExpress Affiliate integration."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import (
    CONF_COOKIE,
    CONF_LOOKBACK_DAYS,
    CONF_UPDATE_INTERVAL,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    MAX_LOOKBACK_DAYS,
    MAX_UPDATE_INTERVAL,
    MIN_LOOKBACK_DAYS,
    MIN_UPDATE_INTERVAL,
    PORTALS_STATUS_PAID,
    PORTALS_TIME_PENDING,
)
from .portals import (
    AliExpressPortalsClient,
    PortalsAuthError,
    PortalsConnectionError,
    PortalsError,
    account_id_from_cookie,
    normalize_cookie,
)

_LOGGER = logging.getLogger(__name__)

_COOKIE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_COOKIE): selector.TextSelector(
            selector.TextSelectorConfig(multiline=True)
        ),
    }
)


async def _async_validate_cookie(hass: HomeAssistant, cookie: str) -> None:
    """Make a tiny report call to check the session cookie."""
    client = AliExpressPortalsClient(async_get_clientsession(hass), cookie)
    today = dt_util.now().date()
    await client.async_get_orders(
        order_time_type=PORTALS_TIME_PENDING,
        start=today - timedelta(days=1),
        end=today,
        order_status=PORTALS_STATUS_PAID,
    )


def _portals_unique_id(cookie: str) -> str:
    """Return a stable unique id for the AliExpress account."""
    account = account_id_from_cookie(cookie)
    if account:
        return f"portals_{account}"
    digest = hashlib.sha256(cookie.encode("utf-8")).hexdigest()[:16]
    return f"portals_{digest}"


class AliExpressAffiliateConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle the initial configuration."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._reauth_entry: config_entries.ConfigEntry | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Ask for the browser session cookie of Affiliate Portals."""
        errors: dict[str, str] = {}

        if user_input is not None:
            cookie = normalize_cookie(str(user_input[CONF_COOKIE]))
            try:
                await _async_validate_cookie(self.hass, cookie)
            except PortalsAuthError:
                errors["base"] = "invalid_cookie"
            except PortalsConnectionError:
                errors["base"] = "cannot_connect"
            except PortalsError:
                errors["base"] = "unknown"
            except Exception:
                _LOGGER.exception("Unexpected error validating the AliExpress cookie")
                errors["base"] = "unknown"
            else:
                await self.async_set_unique_id(_portals_unique_id(cookie))
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title="AliExpress Affiliate",
                    data={CONF_COOKIE: cookie},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=_COOKIE_SCHEMA,
            errors=errors,
        )

    async def async_step_reauth(
        self, _entry_data: Mapping[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Handle an expired session cookie."""
        self._reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Ask for a fresh cookie after the session expired."""
        errors: dict[str, str] = {}

        if user_input is not None:
            cookie = normalize_cookie(str(user_input[CONF_COOKIE]))
            try:
                await _async_validate_cookie(self.hass, cookie)
            except PortalsAuthError:
                errors["base"] = "invalid_cookie"
            except PortalsConnectionError:
                errors["base"] = "cannot_connect"
            except PortalsError:
                errors["base"] = "unknown"
            except Exception:
                _LOGGER.exception("Unexpected error validating the AliExpress cookie")
                errors["base"] = "unknown"
            else:
                if self._reauth_entry is None:
                    return self.async_abort(reason="reauth_failed")
                return self.async_update_reload_and_abort(
                    self._reauth_entry,
                    data={**self._reauth_entry.data, CONF_COOKIE: cookie},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=_COOKIE_SCHEMA,
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return the options flow."""
        return AliExpressAffiliateOptionsFlow()


class AliExpressAffiliateOptionsFlow(config_entries.OptionsFlowWithReload):
    """Configure polling interval and lookback window."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_UPDATE_INTERVAL,
                        default=options.get(
                            CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL
                        ),
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(
                            min=MIN_UPDATE_INTERVAL,
                            max=MAX_UPDATE_INTERVAL,
                        ),
                    ),
                    vol.Optional(
                        CONF_LOOKBACK_DAYS,
                        default=options.get(CONF_LOOKBACK_DAYS, DEFAULT_LOOKBACK_DAYS),
                    ): vol.All(
                        vol.Coerce(int),
                        vol.Range(
                            min=MIN_LOOKBACK_DAYS,
                            max=MAX_LOOKBACK_DAYS,
                        ),
                    ),
                }
            ),
        )
