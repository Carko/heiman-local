"""Shared base entities for Heiman Local gateways and RF sub-devices."""

from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import (
    DOMAIN,
    SIGNAL_GATEWAY_UPDATED,
    SIGNAL_SUBDEVICE_UPDATED,
)
from .hub import GatewayState, HeimanLocalHub, SubDeviceState


class HeimanGatewayEntity(Entity):
    """Base entity attached to a WS2GW-R gateway."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hub: HeimanLocalHub, gateway: GatewayState) -> None:
        self._hub = hub
        self._gateway_id = gateway.device_id

    @property
    def _gateway(self) -> GatewayState | None:
        return self._hub.gateways.get(self._gateway_id)

    @property
    def available(self) -> bool:
        gw = self._gateway
        return gw is not None and gw.online

    @property
    def device_info(self) -> DeviceInfo:
        gw = self._gateway
        return DeviceInfo(
            identifiers={(DOMAIN, self._gateway_id)},
            manufacturer="Heiman",
            model=gw.model if gw else "WS2GW-R",
            name=f"Heiman Gateway {self._gateway_id[-6:]}",
            sw_version=gw.firmware_version if gw else None,
        )

    async def async_added_to_hass(self) -> None:
        @callback
        def _handle_update(gw: GatewayState) -> None:
            if gw.device_id == self._gateway_id:
                self.async_write_ha_state()

        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_GATEWAY_UPDATED, _handle_update)
        )


class HeimanSubDeviceEntity(Entity):
    """Base entity attached to a paired RF sub-device behind a WS2GW-R gateway."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hub: HeimanLocalHub, sub: SubDeviceState) -> None:
        self._hub = hub
        self._child_id = sub.child_id
        self._gateway_id = sub.gateway_id

    @property
    def _sub(self) -> SubDeviceState | None:
        return self._hub.subdevices.get(self._child_id)

    @property
    def available(self) -> bool:
        gw = self._hub.gateways.get(self._gateway_id)
        sub = self._sub
        return gw is not None and gw.online and sub is not None and sub.online

    @property
    def device_info(self) -> DeviceInfo:
        sub = self._sub
        sn = sub.device_name if sub else self._child_id
        model = sub.model if sub else "Heiman RF Sensor"
        return DeviceInfo(
            identifiers={(DOMAIN, self._child_id)},
            via_device=(DOMAIN, self._gateway_id),
            manufacturer="Heiman",
            model=model,
            name=f"{model} ({sn})",
            serial_number=sn,
            sw_version=(
                sub.firmware_version
                or (
                    str(sub.properties.get("Version"))
                    if "Version" in sub.properties
                    else None
                )
            )
            if sub
            else None,
        )

    async def async_added_to_hass(self) -> None:
        @callback
        def _handle_sub_update(sub: SubDeviceState) -> None:
            if sub.child_id == self._child_id:
                self.async_write_ha_state()

        @callback
        def _handle_gw_update(gw: GatewayState) -> None:
            if gw.device_id == self._gateway_id:
                self.async_write_ha_state()

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_SUBDEVICE_UPDATED, _handle_sub_update
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, SIGNAL_GATEWAY_UPDATED, _handle_gw_update
            )
        )
