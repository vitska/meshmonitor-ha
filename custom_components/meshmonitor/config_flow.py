"""Config flow for MeshMonitor."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import MeshMonitorApi, MeshMonitorAuthError, MeshMonitorError
from .const import (
    CONF_ACTIVE_HOURS,
    CONF_PURGE_HOURS,
    CONF_TOKEN,
    CONF_URL,
    DEFAULT_ACTIVE_HOURS,
    DEFAULT_PURGE_HOURS,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


class MeshMonitorConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            url = user_input[CONF_URL].strip().rstrip("/")
            token = user_input[CONF_TOKEN].strip()
            try:
                api = MeshMonitorApi(async_get_clientsession(self.hass), url, token)
                await api.async_get_sources()
            except MeshMonitorAuthError:
                errors["base"] = "invalid_auth"
            except MeshMonitorError:
                errors["base"] = "cannot_connect"
            except Exception:  # noqa: BLE001 - surface unexpected failures as connect errors
                _LOGGER.exception("unexpected error validating MeshMonitor")
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(url)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"MeshMonitor ({url})",
                    data={CONF_URL: url, CONF_TOKEN: token},
                )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_URL, default="http://meshmonitor.local:8080"): str,
                    vol.Required(CONF_TOKEN): str,
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> config_entries.OptionsFlow:
        return MeshMonitorOptionsFlow()


class MeshMonitorOptionsFlow(config_entries.OptionsFlow):
    """Active-node filter and inactive-entity cleanup settings."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_ACTIVE_HOURS,
                        default=options.get(CONF_ACTIVE_HOURS, DEFAULT_ACTIVE_HOURS),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=720)),
                    vol.Required(
                        CONF_PURGE_HOURS,
                        default=options.get(CONF_PURGE_HOURS, DEFAULT_PURGE_HOURS),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=8760)),
                }
            ),
        )
