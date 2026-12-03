DOMAIN = "meshmonitor"
CONF_URL = "url"
CONF_TOKEN = "token"
# Active-node filter: only nodes heard inside this window are exposed.
CONF_ACTIVE_HOURS = "active_hours"
DEFAULT_ACTIVE_HOURS = 2
# Cleanup: remove entities/devices for nodes not heard inside this window.
# 0 disables automatic cleanup (the purge_inactive service can still run).
CONF_PURGE_HOURS = "purge_hours"
DEFAULT_PURGE_HOURS = 168  # 7 days
# Safety-net poll only: live movement arrives over the socket.io push stream.
DEFAULT_SCAN_INTERVAL = 60
PLATFORMS = ["device_tracker", "sensor", "binary_sensor"]

# Live messages only change the Unified Messages sensor.  A dedicated signal
# avoids a full coordinator update (and every node entity re-render) per
# message.
SIGNAL_UNIFIED_MESSAGE = f"{DOMAIN}_unified_message"

# A node counts as "available" while it has been heard within this window.
# Nodes outside it are not exposed to Home Assistant at all.  The window is
# configurable through CONF_ACTIVE_HOURS; this is the default.
ONLINE_WINDOW_SECONDS = DEFAULT_ACTIVE_HOURS * 60 * 60

# Unique-id suffixes that identify an entity as belonging to a node.  Longest
# first so `_packets_rx_bad` wins over `_packets_rx`.
NODE_ENTITY_SUFFIXES = (
    "_channel_utilization",
    "_air_util_tx",
    "_packets_rx_bad",
    "_packets_rx_dupe",
    "_packets_relayed",
    "_packets_rx",
    "_packets_tx",
    "_last_heard",
    "_altitude",
    "_battery",
    "_voltage",
    "_online",
    "_position",
    "_hops",
    "_snr",
    "_rssi",
)

# Unified Messages kept on the coordinator and exposed by the sensor.
UNIFIED_MESSAGE_LIMIT = 50
UNIFIED_ATTRIBUTE_LIMIT = 20

# MeshMonitor source types -> human readable mesh network name.
SOURCE_TYPE_LABELS = {
    "meshtastic": "Meshtastic",
    "meshtastic_tcp": "Meshtastic",
    "meshtastic_serial": "Meshtastic",
    "meshtastic_mqtt": "Meshtastic",
    "meshcore": "MeshCore",
    "meshcore_mqtt": "MeshCore",
    "reticulum": "Reticulum",
    "mqtt_broker": "MQTT",
    "mqtt_bridge": "MQTT",
}


def protocol_label(source_type: str | None) -> str:
    """Map a MeshMonitor source type to a readable network name."""
    if not source_type:
        return "Unknown"
    key = str(source_type).strip().lower()
    if key in SOURCE_TYPE_LABELS:
        return SOURCE_TYPE_LABELS[key]
    for prefix, label in SOURCE_TYPE_LABELS.items():
        if key.startswith(prefix):
            return label
    return key.replace("_", " ").title()


# Hop links are cached so they survive MeshMonitor pruning its neighbour-info
# window (and HA restarts); a link is dropped once it is this old.
LINK_TTL_DAYS = 30
LINK_STORE = ".storage/meshmonitor_links.json"