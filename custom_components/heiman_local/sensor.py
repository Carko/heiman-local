"""Sensor entities for Heiman Local gateways and RF sub-devices."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfTemperature,
)

try:
    from homeassistant.const import UnitOfRatio

    _UNIT_PPM = UnitOfRatio.PARTS_PER_MILLION
except ImportError:
    from homeassistant.const import CONCENTRATION_PARTS_PER_MILLION

    _UNIT_PPM = CONCENTRATION_PARTS_PER_MILLION
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CATEGORY_CO,
    CATEGORY_HEAT,
    CATEGORY_SMOKE,
    CATEGORY_TH,
    DOMAIN,
    SIGNAL_GATEWAY_ADDED,
    SIGNAL_SUBDEVICE_ADDED,
)
from .entity import HeimanGatewayEntity, HeimanSubDeviceEntity
from .hub import GatewayState, HeimanLocalHub, SubDeviceState


@dataclass(frozen=True, kw_only=True)
class HeimanSensorDescription(SensorEntityDescription):
    """Describes a numeric Heiman JetLinks property."""

    prop_key: str
    categories: tuple[str, ...] | None = None  # None = all sub-devices


GATEWAY_SENSORS: tuple[HeimanSensorDescription, ...] = (
    HeimanSensorDescription(
        key="gateway_temperature",
        name="Temperature",
        prop_key="CurrentTemperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    HeimanSensorDescription(
        key="gateway_humidity",
        name="Humidity",
        prop_key="CurrentHumidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
    ),
)

SUBDEVICE_SENSORS: tuple[HeimanSensorDescription, ...] = (
    HeimanSensorDescription(
        key="battery",
        name="Battery",
        prop_key="BatteryPercentage",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    HeimanSensorDescription(
        key="rssi",
        name="Signal Quality",
        prop_key="RSSI",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    HeimanSensorDescription(
        key="signal_level",
        name="Signal Level",
        prop_key="SignalLevel",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    HeimanSensorDescription(
        key="temperature",
        name="Temperature",
        prop_key="CurrentTemperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        categories=(CATEGORY_TH, CATEGORY_SMOKE, CATEGORY_HEAT),
    ),
    HeimanSensorDescription(
        key="humidity",
        name="Humidity",
        prop_key="CurrentHumidity",
        device_class=SensorDeviceClass.HUMIDITY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        categories=(CATEGORY_TH,),
    ),
    HeimanSensorDescription(
        key="co_concentration",
        name="CO Concentration",
        prop_key="CONC",
        device_class=SensorDeviceClass.CO,
        native_unit_of_measurement=_UNIT_PPM,
        state_class=SensorStateClass.MEASUREMENT,
        categories=(CATEGORY_CO,),
    ),
    HeimanSensorDescription(
        key="smoke_value",
        name="Smoke Value",
        prop_key="smoke_value",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        categories=(CATEGORY_SMOKE,),
    ),
)


def _to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


class HeimanGatewaySensor(HeimanGatewayEntity, SensorEntity):
    """Numeric sensor reported by the WS2GW-R gateway."""

    entity_description: HeimanSensorDescription

    def __init__(
        self,
        hub: HeimanLocalHub,
        gateway: GatewayState,
        description: HeimanSensorDescription,
    ) -> None:
        super().__init__(hub, gateway)
        self.entity_description = description
        self._attr_unique_id = f"{gateway.device_id}_{description.key}"
        self._attr_translation_key = description.key

    @property
    def native_value(self) -> float | None:
        gw = self._gateway
        if gw is None:
            return None
        return _to_float(gw.properties.get(self.entity_description.prop_key))


class HeimanSubDeviceSensor(HeimanSubDeviceEntity, SensorEntity):
    """Numeric sensor reported by a paired RF sub-device."""

    entity_description: HeimanSensorDescription

    def __init__(
        self,
        hub: HeimanLocalHub,
        sub: SubDeviceState,
        description: HeimanSensorDescription,
    ) -> None:
        super().__init__(hub, sub)
        self.entity_description = description
        self._attr_unique_id = f"{sub.child_id}_{description.key}"
        self._attr_translation_key = description.key

    @property
    def native_value(self) -> float | None:
        sub = self._sub
        if sub is None:
            return None
        return _to_float(sub.properties.get(self.entity_description.prop_key))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    hub: HeimanLocalHub = hass.data[DOMAIN][entry.entry_id]
    added_gateways: set[str] = set()
    added_subdevices: set[str] = set()

    @callback
    def _add_gateway(gw: GatewayState) -> None:
        if gw.device_id in added_gateways:
            return
        added_gateways.add(gw.device_id)
        async_add_entities(
            [HeimanGatewaySensor(hub, gw, desc) for desc in GATEWAY_SENSORS]
        )

    @callback
    def _add_subdevice(sub: SubDeviceState) -> None:
        if sub.child_id in added_subdevices:
            return
        added_subdevices.add(sub.child_id)
        cat = sub.category
        entities = [
            HeimanSubDeviceSensor(hub, sub, desc)
            for desc in SUBDEVICE_SENSORS
            if desc.categories is None or cat in desc.categories
        ]
        if entities:
            async_add_entities(entities)

    for gw in list(hub.gateways.values()):
        _add_gateway(gw)
    for sub in list(hub.subdevices.values()):
        _add_subdevice(sub)

    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_GATEWAY_ADDED, _add_gateway)
    )
    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_SUBDEVICE_ADDED, _add_subdevice)
    )
