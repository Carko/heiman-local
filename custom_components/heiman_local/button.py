"""Button entities for Heiman Local gateways and sub-devices."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    CATEGORY_CO,
    CATEGORY_HEAT,
    CATEGORY_SIREN,
    CATEGORY_SMOKE,
    DOMAIN,
    SIGNAL_GATEWAY_ADDED,
    SIGNAL_SUBDEVICE_ADDED,
)
from .entity import HeimanGatewayEntity, HeimanSubDeviceEntity
from .hub import GatewayState, HeimanLocalHub, SubDeviceState


class HeimanPermitJoinButton(HeimanGatewayEntity, ButtonEntity):
    """Open 60-second RF pairing window on the gateway."""

    _attr_name = "Permit Join (60s)"
    _attr_translation_key = "permit_join"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, hub: HeimanLocalHub, gateway: GatewayState) -> None:
        super().__init__(hub, gateway)
        self._attr_unique_id = f"{gateway.device_id}_permit_join"

    async def async_press(self) -> None:
        await self._hub.permit_join(self._gateway_id, duration=60)


class HeimanStopJoinButton(HeimanGatewayEntity, ButtonEntity):
    """Close RF pairing window on the gateway."""

    _attr_name = "Stop Join"
    _attr_translation_key = "stop_join"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, hub: HeimanLocalHub, gateway: GatewayState) -> None:
        super().__init__(hub, gateway)
        self._attr_unique_id = f"{gateway.device_id}_stop_join"

    async def async_press(self) -> None:
        await self._hub.stop_join(self._gateway_id)


class HeimanSubDeviceActionButton(HeimanSubDeviceEntity, ButtonEntity):
    """Trigger a one-shot action property on a paired RF sub-device."""

    def __init__(
        self,
        hub: HeimanLocalHub,
        sub: SubDeviceState,
        key: str,
        name: str,
        prop_key: str,
        prop_val: int,
    ) -> None:
        super().__init__(hub, sub)
        self._attr_unique_id = f"{sub.child_id}_{key}"
        self._attr_name = name
        self._attr_translation_key = key
        self._prop_key = prop_key
        self._prop_val = prop_val

    async def async_press(self) -> None:
        await self._hub.write_child_properties(
            self._gateway_id, self._child_id, {self._prop_key: self._prop_val}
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
                HeimanPermitJoinButton(hub, gw),
                HeimanStopJoinButton(hub, gw),
            ]
        )

    @callback
    def _add_subdevice(sub: SubDeviceState) -> None:
        if sub.child_id in added_subdevices:
            return
        added_subdevices.add(sub.child_id)
        entities: list[ButtonEntity] = []
        if sub.category in (CATEGORY_SMOKE, CATEGORY_CO, CATEGORY_HEAT, CATEGORY_SIREN):
            entities.extend(
                [
                    HeimanSubDeviceActionButton(
                        hub, sub, "mute", "Mute Alarm", "Mute", 1
                    ),
                    HeimanSubDeviceActionButton(
                        hub, sub, "locate", "Locate", "RemoteLocate", 1
                    ),
                    HeimanSubDeviceActionButton(
                        hub, sub, "self_test", "Self Test", "RemoteCheck", 1
                    ),
                ]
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
