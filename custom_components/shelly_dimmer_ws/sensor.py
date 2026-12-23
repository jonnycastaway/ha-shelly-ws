"""Sensor platform for Shelly WebSocket – power measurements."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_NAME,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SIGNAL_CONNECTED, SIGNAL_DISCONNECTED, SIGNAL_UPDATE
from .const import (
    CONF_DEVICE_TYPE,
    CONF_MODEL,
    DEFAULT_MODEL_DIMMER,
    DEVICE_TYPE_DIMMER,
    DEVICE_TYPE_EM,
    DOMAIN,
)
from .websocket_client import ShellyWebSocketClient

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ShellySensorDescription(SensorEntityDescription):
    """Describes a Shelly sensor."""

    data_key: str = ""
    component_key: str = "light:0"
    scale: float = 1.0


DIMMER_SENSOR_DESCRIPTIONS: tuple[ShellySensorDescription, ...] = (
    ShellySensorDescription(
        key="power",
        name="Leistung",
        data_key="apower",
        component_key="light:0",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ShellySensorDescription(
        key="voltage",
        name="Spannung",
        data_key="voltage",
        component_key="light:0",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ShellySensorDescription(
        key="current",
        name="Stromstärke",
        data_key="current",
        component_key="light:0",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ShellySensorDescription(
        key="energy",
        name="Energie",
        data_key="aenergy",
        component_key="light:0",
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
)

EM_SENSOR_DESCRIPTIONS: tuple[ShellySensorDescription, ...] = (
    ShellySensorDescription(
        key="power",
        name="Leistung",
        data_key="act_power",
        component_key="em1:0",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ShellySensorDescription(
        key="voltage",
        name="Spannung",
        data_key="voltage",
        component_key="em1:0",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        device_class=SensorDeviceClass.VOLTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ShellySensorDescription(
        key="current",
        name="Stromstärke",
        data_key="current",
        component_key="em1:0",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        device_class=SensorDeviceClass.CURRENT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ShellySensorDescription(
        key="frequency",
        name="Frequenz",
        data_key="freq",
        component_key="em1:0",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        device_class=SensorDeviceClass.FREQUENCY,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ShellySensorDescription(
        key="power_factor",
        name="Leistungsfaktor",
        data_key="pf",
        component_key="em1:0",
        scale=100.0,
        native_unit_of_measurement="%",
        device_class=SensorDeviceClass.POWER_FACTOR,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    ShellySensorDescription(
        key="energy",
        name="Energie",
        data_key="total_act_energy",
        component_key="em1data:0",
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    ShellySensorDescription(
        key="returned_energy",
        name="Eingespeiste Energie",
        data_key="total_act_ret_energy",
        component_key="em1data:0",
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up Shelly power sensors."""
    device_type = entry.data.get(CONF_DEVICE_TYPE, DEVICE_TYPE_DIMMER)
    if device_type == DEVICE_TYPE_EM:
        descriptions = EM_SENSOR_DESCRIPTIONS
    else:
        descriptions = DIMMER_SENSOR_DESCRIPTIONS

    async_add_entities(
        [ShellyPowerSensor(entry, desc) for desc in descriptions]
    )


class ShellyPowerSensor(SensorEntity):
    """A single Shelly power measurement sensor."""

    _attr_has_entity_name = True

    def __init__(self, entry: ConfigEntry, description: ShellySensorDescription) -> None:
        self._entry = entry
        self.entity_description = description
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.data[CONF_NAME],
            manufacturer="Shelly",
            model=entry.data.get(CONF_MODEL, DEFAULT_MODEL_DIMMER),
        )
        self._attr_available = False

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_UPDATE.format(entry_id=self._entry.entry_id),
                self._handle_update,
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_CONNECTED.format(entry_id=self._entry.entry_id),
                self._handle_connected,
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_DISCONNECTED.format(entry_id=self._entry.entry_id),
                self._handle_disconnected,
            )
        )
        # Sofort initialen Status holen, falls WS bereits verbunden ist
        # (z.B. nach HA-Neustart wenn Verbindung schon stand)
        client: ShellyWebSocketClient = self.hass.data[DOMAIN][self._entry.entry_id]
        if client.connected:
            self.hass.async_create_task(self._fetch_initial())

    async def _fetch_initial(self) -> None:
        client: ShellyWebSocketClient = self.hass.data[DOMAIN][self._entry.entry_id]
        try:
            result = await client.call("Shelly.GetStatus")
            self._handle_update({"method": "NotifyStatus", "params": result})
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Initial fetch failed: %s", err)

    @callback
    def _handle_connected(self) -> None:
        self._attr_available = True
        self.async_write_ha_state()

    @callback
    def _handle_disconnected(self) -> None:
        # Letzte Messwerte bleiben sichtbar – nicht auf unavailable setzen
        pass

    @callback
    def _handle_update(self, data: dict) -> None:
        """Process NotifyStatus push or initial GetStatus result."""
        desc: ShellySensorDescription = self.entity_description
        params = data.get("params", data.get("result", {}))
        if not isinstance(params, dict):
            return

        component_data = params.get(desc.component_key, {})
        if not isinstance(component_data, dict) or not component_data:
            return

        raw = component_data.get(desc.data_key)
        if raw is None:
            return

        # aenergy ist ein verschachteltes Objekt: {"total": float, ...}
        if isinstance(raw, dict):
            raw = raw.get("total")

        if raw is not None:
            self._attr_native_value = round(raw * desc.scale, 3)
            self._attr_available = True
            self.async_write_ha_state()
