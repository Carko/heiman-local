"""Binary sensor entities for Heiman Local RF sub-devices."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CATEGORY_CO,
    CATEGORY_DOOR,
    CATEGORY_HEAT,
    CATEGORY_PIR,
    CATEGORY_SIREN,
    CATEGORY_SMOKE,
    CATEGORY_WATER,
    DOMAIN,
    SIGNAL_SUBDEVICE_ADDED,
)
from .entity import HeimanSubDeviceEntity
from .hub import HeimanLocalHub, SubDeviceState


@dataclass(frozen=True, kw_only=True)
class HeimanBinarySensorDescription(BinarySensorEntityDescription):
    """Describes a boolean/alarm Heiman JetLinks property."""

    prop_keys: tuple[str, ...]
    categories: tuple[str, ...] | None = None


SUBDEVICE_BINARY_SENSORS: tuple[HeimanBinarySensorDescription, ...] = (
    HeimanBinarySensorDescription(
        key="smoke_alarm",
        name="Smoke",
        prop_keys=("SmokeSensorState",),
        device_class=BinarySensorDeviceClass.SMOKE,
        categories=(CATEGORY_SMOKE,),
    ),
    HeimanBinarySensorDescription(
        key="co_alarm",
        name="CO Alarm",
        prop_keys=("GasSensorState",),
        device_class=BinarySensorDeviceClass.CO,
        categories=(CATEGORY_CO,),
    ),
    HeimanBinarySensorDescription(
        key="heat_alarm",
        name="Heat Alarm",
        prop_keys=("HeatSensorStatus",),
        device_class=BinarySensorDeviceClass.HEAT,
        categories=(CATEGORY_HEAT,),
    ),
    HeimanBinarySensorDescription(
        key="water_alarm",
        name="Water Leak",
        prop_keys=("WaterSensorState",),
        device_class=BinarySensorDeviceClass.MOISTURE,
        categories=(CATEGORY_WATER,),
    ),
    HeimanBinarySensorDescription(
        key="freezing_alarm",
        name="Freezing Point Alarm",
        prop_keys=("FreezingPointAlarm",),
        device_class=BinarySensorDeviceClass.COLD,
        categories=(CATEGORY_WATER,),
    ),
    HeimanBinarySensorDescription(
        key="contact",
        name="Contact",
        prop_keys=("ContactState", "SwitchState"),
        device_class=BinarySensorDeviceClass.DOOR,
        categories=(CATEGORY_DOOR,),
    ),
    HeimanBinarySensorDescription(
        key="motion",
        name="Motion",
        prop_keys=("MotionAlarmState",),
        device_class=BinarySensorDeviceClass.MOTION,
        categories=(CATEGORY_PIR,),
    ),
    HeimanBinarySensorDescription(
        key="siren_active",
        name="Siren Alarming",
        prop_keys=("AlarmSwitch",),
        device_class=BinarySensorDeviceClass.SOUND,
        categories=(CATEGORY_SIREN,),
    ),
    HeimanBinarySensorDescription(
        key="main_power",
        name="Mains Power",
        prop_keys=("MainPowerStatus",),
        device_class=BinarySensorDeviceClass.PLUG,
        entity_category=EntityCategory.DIAGNOSTIC,
        categories=(CATEGORY_SIREN,),
    ),
    HeimanBinarySensorDescription(
        key="low_battery",
        name="Low Battery",
        prop_keys=("UnderVoltError",),
        device_class=BinarySensorDeviceClass.BATTERY,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    HeimanBinarySensorDescription(
        key="tamper",
        name="Tamper",
        prop_keys=("TamperState",),
        device_class=BinarySensorDeviceClass.TAMPER,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    HeimanBinarySensorDescription(
        key="fault",
        name="Fault",
        prop_keys=("Fault",),
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


def _to_bool(val: Any) -> bool | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("1", "true", "on", "alarm", "open"):
            return True
        if low in ("0", "false", "off", "normal", "closed"):
            return False
    return None


class HeimanSubDeviceBinarySensor(HeimanSubDeviceEntity, BinarySensorEntity):
    """Binary sensor for a paired Heiman RF sub-device."""

    entity_description: HeimanBinarySensorDescription

    def __init__(
        self,
        hub: HeimanLocalHub,
        sub: SubDeviceState,
        description: HeimanBinarySensorDescription,
    ) -> None:
        super().__init__(hub, sub)
        self.entity_description = description
        self._attr_unique_id = f"{sub.child_id}_{description.key}"
        self._attr_translation_key = description.key

    @property
    def is_on(self) -> bool | None:
        sub = self._sub
        if sub is None:
            return None
        for key in self.entity_description.prop_keys:
            if key in sub.properties:
                return _to_bool(sub.properties[key])
        return None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    hub: HeimanLocalHub = hass.data[DOMAIN][entry.entry_id]
    added_subdevices: set[str] = set()

    @callback
    def _add_subdevice(sub: SubDeviceState) -> None:
        if sub.child_id in added_subdevices:
            return
        added_subdevices.add(sub.child_id)
        cat = sub.category
        entities = [
            HeimanSubDeviceBinarySensor(hub, sub, desc)
            for desc in SUBDEVICE_BINARY_SENSORS
            if desc.categories is None or cat in desc.categories
        ]
        if entities:
            async_add_entities(entities)

    for sub in list(hub.subdevices.values()):
        _add_subdevice(sub)

    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_SUBDEVICE_ADDED, _add_subdevice)
    )
