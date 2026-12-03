"""Shared helpers for the MeshMonitor integration."""

from __future__ import annotations

import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, NODE_ENTITY_SUFFIXES, ONLINE_WINDOW_SECONDS


def node_is_online(
    node: dict[str, Any] | None,
    now: float | None = None,
    window_seconds: int = ONLINE_WINDOW_SECONDS,
) -> bool:
    """Return True when a MeshMonitor node has been heard recently enough.

    MeshMonitor keeps stale nodes in its tables.  The integration only exposes
    nodes that are actually present on the mesh.  ``window_seconds <= 0``
    disables the age filter and keeps every node the API still returns.
    """
    if not isinstance(node, dict):
        return False
    if node.get("isOnline") is False:
        return False
    if window_seconds <= 0:
        return True
    last_heard = node.get("lastHeard")
    if last_heard in (None, "", 0):
        return False
    try:
        value = int(last_heard)
    except (TypeError, ValueError):
        return False
    if value <= 0:
        return False
    if value > 10_000_000_000:  # tolerate milliseconds from older payloads
        value //= 1000
    return (now if now is not None else time.time()) - value <= window_seconds


def active_node_keys(
    data: dict[str, Any] | None,
    window_seconds: int,
    now: float | None = None,
) -> set[str]:
    """Node keys (``<source_id>_<nodeId>``) inside the activity window."""
    keys: set[str] = set()
    for source_id, payload in (data or {}).items():
        for node in payload.get("nodes", []) or []:
            node_id = node.get("nodeId")
            if node_id and node_is_online(node, now, window_seconds):
                keys.add(f"{source_id}_{node_id}")
    return keys


def purge_inactive_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    active_keys: set[str],
    source_ids: set[str] | None = None,
) -> dict[str, int]:
    """Remove entities and devices for nodes outside ``active_keys``.

    Only node-scoped entities are touched: source-level sensors, the unified
    messages sensor and the source devices stay.  A node removed here is
    recreated with the same unique_id if it becomes active again.

    ``source_ids`` restricts the purge to sources whose node list was fetched
    successfully, so a transient API failure cannot delete every node entity
    of that source.
    """
    registry = er.async_get(hass)
    removed_entities = 0
    removed_node_keys: set[str] = set()

    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        unique_id = entity.unique_id or ""
        node_key = None
        for suffix in NODE_ENTITY_SUFFIXES:
            if unique_id.endswith(suffix):
                node_key = unique_id[: -len(suffix)]
                break
        if node_key is None or node_key in active_keys:
            continue
        if source_ids is not None and not any(
            node_key.startswith(f"{source_id}_") for source_id in source_ids
        ):
            continue
        registry.async_remove(entity.entity_id)
        removed_entities += 1
        removed_node_keys.add(node_key)

    removed_devices = 0
    if removed_node_keys:
        devices = dr.async_get(hass)
        for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
            if any(
                domain == DOMAIN and identifier in removed_node_keys
                for domain, identifier in device.identifiers
            ):
                devices.async_remove_device(device.id)
                removed_devices += 1

    return {"entities": removed_entities, "devices": removed_devices}


def purge_orphan_devices(hass: HomeAssistant, entry: ConfigEntry) -> int:
    """Remove config-entry devices that no longer own a registry entity.

    Earlier versions created MQTT node devices even though MQTT sources are
    now skipped; those devices survive entity cleanup because there is no
    entity left to identify them. This removes them.
    """
    registry = er.async_get(hass)
    used = {
        entity.device_id
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        if entity.device_id
    }
    devices = dr.async_get(hass)
    removed = 0
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        if device.id in used:
            continue
        devices.async_remove_device(device.id)
        removed += 1
    return removed


def async_apply_node_visibility(
    hass: HomeAssistant,
    entry: ConfigEntry,
    visibility: dict[str, bool],
    suffixes: tuple[str, ...],
) -> None:
    """Hide/unhide every entity of the nodes whose visibility changed.

    ``visibility`` maps node key to *visible* (True means the node should be
    shown).  Hiding (rather than deleting) keeps history and lets a node come
    back without churning the entity registry.  ``suffixes`` limits the
    operation to one platform's unique-id suffixes.

    The registry is indexed once per call.  Scanning it once per *node* made
    this O(nodes x entities): with a few hundred stale mesh nodes and a few
    thousand entities that work ran on every coordinator update and saturated
    the event loop, so the Supervisor watchdog restarted Core.  Callers pass
    only the nodes whose visibility actually changed.
    """
    registry = er.async_get(hass)
    by_node: dict[str, list] = {}
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        unique_id = entity.unique_id or ""
        for suffix in suffixes:
            if unique_id.endswith(suffix):
                by_node.setdefault(unique_id[: -len(suffix)], []).append(entity)
                break

    if not by_node:
        return

    for node_key, visible in visibility.items():
        for entity in by_node.get(node_key, ()):
            if not visible:
                if entity.hidden_by is None:
                    registry.async_update_entity(
                        entity.entity_id,
                        hidden_by=er.RegistryEntryHider.INTEGRATION,
                    )
            elif entity.hidden_by == er.RegistryEntryHider.INTEGRATION:
                registry.async_update_entity(entity.entity_id, hidden_by=None)
