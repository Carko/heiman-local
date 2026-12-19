"""Switch entities for Heiman Local gateways and RF sub-devices."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CATEGORY_CO,
    CATEGORY_HEAT,
    CATEGORY_SIREN,
    CATEGORY_SMOKE,
    CATEGORY_WATER,
    DOMAIN,
    SIGNAL_GATEWAY_ADDED,
    SIGNAL_SUBDEVICE_ADDED,
)
from .entity import HeimanGatewayEntity, HeimanSubDeviceEntity
from .hub import GatewayState, HeimanLocalHub, SubDeviceState


class HeimanGatewaySwitch(HeimanGatewayEntity, SwitchEntity):
    """Writable boolean property on the WS2GW-R gateway."""

    def __init__(
        self,
        hub: HeimanLocalHub,
        gateway: GatewayState,
        key: str,
        name: str,
        prop_key: str,
    ) -> None:
        super().__init__(hub, gateway)
        self._attr_unique_id = f"{gateway.device_id}_{key}"
        self._attr_name = name
        self._attr_translation_key = key
        self._prop_key = prop_key

    @property
    def is_on(self) -> bool | None:
        gw = self._gateway
        if gw is None or self._prop_key not in gw.properties:
            return None
        return bool(gw.properties[self._prop_key])

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._hub.write_gateway_properties(
            self._gateway_id, {self._prop_key: 1}
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._hub.write_gateway_properties(
            self._gateway_id, {self._prop_key: 0}
        )


class HeimanSubDeviceSwitch(HeimanSubDeviceEntity, SwitchEntity):
    """Writable boolean property on an RF sub-device."""

    def __init__(
        self,
        hub: HeimanLocalHub,
        sub: SubDeviceState,
        key: str,
        name: str,
        prop_key: str,
    ) -> None:
        super().__init__(hub, sub)
        self._attr_unique_id = f"{sub.child_id}_{key}"
        self._attr_name = name
        self._attr_translation_key = key
        self._prop_key = prop_key

    @property
    def is_on(self) -> bool | None:
        sub = self._sub
        if sub is None or self._prop_key not in sub.properties:
            return None
        return bool(sub.properties[self._prop_key])

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._hub.write_child_properties(
            self._gateway_id, self._child_id, {self._prop_key: 1}
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._hub.write_child_properties(
            self._gateway_id, self._child_id, {self._prop_key: 0}
        )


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
            [
                HeimanGatewaySwitch(
                    hub, gw, "light_switch", "Status Light", "LightSwitch"
                ),
                HeimanGatewaySwitch(
                    hub, gw, "inter_alarm", "Interconnected Alarm", "InterAlarm"
                ),
            ]
        )

    @callback
    def _add_subdevice(sub: SubDeviceState) -> None:
        if sub.child_id in added_subdevices:
            return
        added_subdevices.add(sub.child_id)
        entities: list[SwitchEntity] = []
        if sub.category in (CATEGORY_SMOKE, CATEGORY_CO, CATEGORY_HEAT):
            entities.append(
                HeimanSubDeviceSwitch(
                    hub, sub, "light_switch", "Status Light", "LightSwitch"
                )
            )
        if sub.category == CATEGORY_SIREN:
            entities.append(
                HeimanSubDeviceSwitch(
                    hub, sub, "alarm_switch", "Siren", "AlarmSwitch"
                )
            )
        if sub.category == CATEGORY_WATER:
            entities.append(
                HeimanSubDeviceSwitch(
                    hub, sub, "buzzer_enable", "Buzzer", "BuzzerEnable"
                )
            )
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
