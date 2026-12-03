"""MeshMonitor integration entry points."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import MeshMonitorApi
from .const import (
    CONF_ACTIVE_HOURS,
    CONF_PURGE_HOURS,
    CONF_TOKEN,
    CONF_URL,
    DEFAULT_ACTIVE_HOURS,
    DEFAULT_PURGE_HOURS,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import MeshMonitorCoordinator
from .push import MeshMonitorPush
from .services import async_setup_services, async_unload_services
from .util import active_node_keys, purge_inactive_entities, purge_orphan_devices

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    session = async_get_clientsession(hass)
    api = MeshMonitorApi(session, entry.data[CONF_URL], entry.data[CONF_TOKEN])
    active_hours = int(entry.options.get(CONF_ACTIVE_HOURS, DEFAULT_ACTIVE_HOURS))
    coordinator = MeshMonitorCoordinator(hass, api, active_hours)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    # Remove entities for nodes that have been inactive beyond the cleanup
    # window *before* the platforms build their known-node sets.  The
    # active-node filter only stops new entities; this drains the registry
    # accumulated by earlier versions (the 2-hour window used to hide nodes
    # but never delete them).
    purge_hours = int(entry.options.get(CONF_PURGE_HOURS, DEFAULT_PURGE_HOURS))
    if purge_hours > 0 and coordinator.data:
        active = active_node_keys(coordinator.data, purge_hours * 60 * 60)
        loaded_sources = {
            source_id
            for source_id, payload in coordinator.data.items()
            if payload.get("nodesLoaded")
        }
        removed = purge_inactive_entities(hass, entry, active, loaded_sources)
        if removed["entities"] or removed["devices"]:
            _LOGGER.info(
                "Removed %s inactive MeshMonitor entities and %s devices (older than %sh)",
                removed["entities"],
                removed["devices"],
                purge_hours,
            )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_setup_services(hass)

    # Devices whose entities were all removed (notably MQTT node devices from
    # older versions) have no entity left to identify them.
    orphan_devices = purge_orphan_devices(hass, entry)
    if orphan_devices:
        _LOGGER.info("Removed %s orphaned MeshMonitor devices", orphan_devices)

    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    push = MeshMonitorPush(
        hass,
        session,
        entry.data[CONF_URL],
        entry.data[CONF_TOKEN],
        coordinator,
    )
    coordinator.push = push
    push.start()
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload when the active-node window or cleanup threshold changes."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = hass.data[DOMAIN].get(entry.entry_id)
    push = getattr(coordinator, "push", None)
    if push is not None:
        await push.async_stop()

    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if not hass.data[DOMAIN]:
            await async_unload_services(hass)
    return unloaded
