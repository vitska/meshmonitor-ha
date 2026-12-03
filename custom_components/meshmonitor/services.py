"""Services for the MeshMonitor integration."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .api import MeshMonitorApi, MeshMonitorError
from .const import CONF_PURGE_HOURS, DEFAULT_PURGE_HOURS, DOMAIN
from .util import active_node_keys, purge_inactive_entities, purge_orphan_devices

_LOGGER = logging.getLogger(__name__)

SERVICE_SEND_TEXT = "send_text"
SERVICE_PURGE_INACTIVE = "purge_inactive"

ATTR_TEXT = "text"
ATTR_CHANNEL = "channel"
ATTR_SOURCE = "source"
ATTR_OLDER_THAN_HOURS = "older_than_hours"

SEND_TEXT_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_TEXT): cv.string,
        # Channels are addressed by name (display name as shown by MeshMonitor).
        vol.Optional(ATTR_CHANNEL): cv.string,
        # Source may be a MeshMonitor source id or its display name; omitted
        # means the primary source.
        vol.Optional(ATTR_SOURCE): cv.string,
    }
)

PURGE_INACTIVE_SCHEMA = vol.Schema(
    {
        # A positive value overrides the configured purge_hours for this call;
        # 0 disables the purge.
        vol.Optional(ATTR_OLDER_THAN_HOURS): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=8760)
        ),
    }
)


def _iter_sources(hass: HomeAssistant) -> list[tuple[MeshMonitorApi, dict[str, Any]]]:
    """Return (api, source metadata) for every configured source."""
    result: list[tuple[MeshMonitorApi, dict[str, Any]]] = []
    for coordinator in (hass.data.get(DOMAIN) or {}).values():
        for source_id, entry in (coordinator.data or {}).items():
            source = dict(entry.get("source") or {})
            source["id"] = source_id
            result.append((coordinator.api, source))
    return result


def _resolve_source(
    sources: list[tuple[MeshMonitorApi, dict[str, Any]]], wanted: str | None
) -> tuple[MeshMonitorApi, dict[str, Any]]:
    if not sources:
        raise HomeAssistantError("No MeshMonitor source is available")

    if wanted is None or str(wanted).strip() == "":
        for api, source in sources:
            if source.get("isPrimary") and source.get("enabled", True):
                return api, source
        for api, source in sources:
            if source.get("enabled", True):
                return api, source
        return sources[0]

    key = str(wanted).strip().lower()
    for api, source in sources:
        if str(source.get("id", "")).lower() == key:
            return api, source
        if str(source.get("name", "")).strip().lower() == key:
            return api, source

    available = ", ".join(
        sorted({str(source.get("name") or source.get("id")) for _, source in sources})
    )
    raise HomeAssistantError(f"Unknown MeshMonitor source '{wanted}'. Available: {available}")


def _channel_label(channel: dict[str, Any]) -> str:
    return str(channel.get("displayName") or channel.get("name") or channel.get("id"))


def _default_channel(channels: list[dict[str, Any]]) -> dict[str, Any]:
    """Pick the channel used when the caller does not name one.

    Preference: an encrypted ("secure") channel, then one whose name says
    private, then the primary channel of the source.
    """
    enabled = [c for c in channels if int(c.get("role", 0)) != 0] or channels
    if not enabled:
        raise HomeAssistantError("The MeshMonitor source has no channels")

    secure = [c for c in enabled if str(c.get("encryptionStatus")) == "secure"]
    if secure:
        named = [c for c in secure if "private" in _channel_label(c).lower()]
        pool = named or secure
        return min(pool, key=lambda c: int(c.get("id", 0)))

    named = [c for c in enabled if "private" in _channel_label(c).lower()]
    if named:
        return min(named, key=lambda c: int(c.get("id", 0)))

    primary = [c for c in enabled if int(c.get("role", 0)) == 1]
    if primary:
        _LOGGER.warning(
            "No private channel found; send_text falls back to %s", _channel_label(primary[0])
        )
        return primary[0]

    return min(enabled, key=lambda c: int(c.get("id", 0)))


def _resolve_channel(channels: list[dict[str, Any]], wanted: str | None) -> dict[str, Any]:
    """Resolve a channel by name (never by number)."""
    if not channels:
        raise HomeAssistantError("The MeshMonitor source has no channels")

    if wanted is None or str(wanted).strip() == "":
        return _default_channel(channels)

    value = str(wanted).strip()
    if value.isdigit():
        raise HomeAssistantError(
            f"Channel must be a name, not a number ('{value}'). "
            f"Available: {_channel_options(channels)}"
        )

    key = value.lower()
    for channel in channels:
        if str(channel.get("displayName") or "").strip().lower() == key:
            return channel
    for channel in channels:
        if str(channel.get("name") or "").strip().lower() == key:
            return channel

    raise HomeAssistantError(
        f"Unknown channel '{wanted}'. Available: {_channel_options(channels)}"
    )


def _channel_options(channels: list[dict[str, Any]]) -> str:
    return ", ".join(sorted({_channel_label(c) for c in channels}))


async def async_setup_services(hass: HomeAssistant) -> None:
    """Register the integration services (once per HA instance)."""

    async def async_handle_send_text(call: ServiceCall) -> ServiceResponse:
        api, source = _resolve_source(_iter_sources(hass), call.data.get(ATTR_SOURCE))
        source_id = source["id"]

        try:
            channels = await api.async_get_channels(source_id)
        except MeshMonitorError as error:
            raise HomeAssistantError(f"Cannot read channels of '{source_id}': {error}") from error

        channel = _resolve_channel(channels, call.data.get(ATTR_CHANNEL))
        channel_index = int(channel.get("id"))

        try:
            await api.async_send_text(source_id, call.data[ATTR_TEXT], channel_index)
        except MeshMonitorError as error:
            raise HomeAssistantError(f"MeshMonitor send failed: {error}") from error

        _LOGGER.debug(
            "sent text on source %s channel %s (#%s)",
            source_id,
            _channel_label(channel),
            channel_index,
        )
        return {
            "source": source.get("name") or source_id,
            "source_id": source_id,
            "channel": _channel_label(channel),
            "channel_id": channel_index,
            "encryption": channel.get("encryptionStatus"),
            "sent": True,
        }

    hass.services.async_register(
        DOMAIN,
        SERVICE_SEND_TEXT,
        async_handle_send_text,
        schema=SEND_TEXT_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )

    async def async_handle_purge_inactive(call: ServiceCall) -> ServiceResponse:
        """Delete entities/devices for nodes outside the cleanup window."""
        removed_entities = 0
        removed_devices = 0
        orphan_devices = 0
        processed = 0
        purged_entries: list[str] = []
        override = call.data.get(ATTR_OLDER_THAN_HOURS)
        for entry_id, coordinator in (hass.data.get(DOMAIN) or {}).items():
            if not coordinator.data:
                continue
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry is None:
                continue
            hours = override
            if hours is None:
                hours = int(entry.options.get(CONF_PURGE_HOURS, DEFAULT_PURGE_HOURS))
            if hours <= 0:
                continue
            active = active_node_keys(coordinator.data, hours * 60 * 60)
            loaded_sources = {
                source_id
                for source_id, payload in coordinator.data.items()
                if payload.get("nodesLoaded")
            }
            removed = purge_inactive_entities(hass, entry, active, loaded_sources)
            orphans = purge_orphan_devices(hass, entry)
            removed_entities += removed["entities"]
            removed_devices += removed["devices"] + orphans
            orphan_devices += orphans
            processed += 1
            if removed["entities"] or removed["devices"] or orphans:
                purged_entries.append(entry_id)

        _LOGGER.debug(
            "purge_inactive removed %s entities and %s devices (%s orphaned) across %s entries",
            removed_entities,
            removed_devices,
            orphan_devices,
            processed,
        )
        # The platforms keep a `known` set; a node removed from the registry
        # has to leave that set as well, otherwise it would never be created
        # again when it returns.  Reloading rebuilds both sides consistently.
        for entry_id in purged_entries:
            await hass.config_entries.async_reload(entry_id)

        return {
            "entities": removed_entities,
            "devices": removed_devices,
            "orphan_devices": orphan_devices,
            "entries": processed,
            "older_than_hours": override,
        }

    hass.services.async_register(
        DOMAIN,
        SERVICE_PURGE_INACTIVE,
        async_handle_purge_inactive,
        schema=PURGE_INACTIVE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )


async def async_unload_services(hass: HomeAssistant) -> None:
    """Remove the integration services."""
    hass.services.async_remove(DOMAIN, SERVICE_SEND_TEXT)
    hass.services.async_remove(DOMAIN, SERVICE_PURGE_INACTIVE)
