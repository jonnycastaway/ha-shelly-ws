"""Constants for Shelly WebSocket integration."""

DOMAIN = "shelly_dimmer_ws"

CONF_HOST = "host"
CONF_PORT = "port"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_DEVICE_TYPE = "device_type"
CONF_MODEL = "model"

DEFAULT_PORT = 80
DEFAULT_NAME = "Shelly Dimmer"
DEFAULT_USERNAME = "admin"

PLATFORMS = ["light", "sensor", "button"]

DEVICE_TYPE_DIMMER = "dimmer"
DEVICE_TYPE_EM = "em"

DEFAULT_MODEL_DIMMER = "Dimmer 0/1-10V PM Gen3"
DEFAULT_MODEL_EM = "Shelly EM Mini Gen4"

# Map Shelly model IDs / app names to friendly display names.
MODEL_NAMES = {
    "S3DM-0010WW": DEFAULT_MODEL_DIMMER,
    "Dimmer0110VPMG3": DEFAULT_MODEL_DIMMER,
    "S4EM-001PXCEU16": DEFAULT_MODEL_EM,
    "EmMiniG4": DEFAULT_MODEL_EM,
}

# WebSocket reconnect
WS_RECONNECT_INTERVAL = 10  # seconds
WS_HEARTBEAT_INTERVAL = 30  # seconds
RPC_TIMEOUT = 10  # seconds

# Sensor types
SENSOR_POWER = "power"
SENSOR_VOLTAGE = "voltage"
SENSOR_CURRENT = "current"
SENSOR_ENERGY = "energy"
SENSOR_RETURNED_ENERGY = "returned_energy"
SENSOR_FREQUENCY = "frequency"
SENSOR_POWER_FACTOR = "power_factor"


def platforms_for_device_type(device_type: str) -> list[str]:
    """Return the HA platforms that make sense for a device type."""
    platforms = ["sensor", "button"]
    if device_type == DEVICE_TYPE_DIMMER:
        platforms.append("light")
    return platforms
