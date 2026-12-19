"""Heiman Local Home Assistant integration."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from .const import (
    CONF_BIND_HOST,
    CONF_PORT,
    DEFAULT_BIND_HOST,
    DEFAULT_PORT,
    DOMAIN,
    SIGNAL_GATEWAY_ADDED,
    SIGNAL_GATEWAY_UPDATED,
    SIGNAL_SUBDEVICE_ADDED,
    SIGNAL_SUBDEVICE_UPDATED,
)
from .hub import GatewayState, HeimanLocalHub, SubDeviceState

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

try:
    from homeassistant.const import Platform
    from homeassistant.helpers.dispatcher import async_dispatcher_send

    PLATFORMS: list[Platform] = [
        Platform.BINARY_SENSOR,
        Platform.BUTTON,
        Platform.SENSOR,
        Platform.SWITCH,
    ]
except ImportError:  # Allows standalone CLI tools & unit tests without Home Assistant
    PLATFORMS = []  # type: ignore[assignment]
    async_dispatcher_send = None  # type: ignore[assignment]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Heiman Local from a config entry."""
    bind_host = entry.data.get(CONF_BIND_HOST, DEFAULT_BIND_HOST)
    port = int(entry.data.get(CONF_PORT, DEFAULT_PORT))
    storage_dir = Path(hass.config.path(".storage", DOMAIN))

    def _on_gw_added(gw: GatewayState) -> None:
        async_dispatcher_send(hass, SIGNAL_GATEWAY_ADDED, gw)

    def _on_gw_updated(gw: GatewayState) -> None:
        async_dispatcher_send(hass, SIGNAL_GATEWAY_UPDATED, gw)

    def _on_sub_added(sub: SubDeviceState) -> None:
        async_dispatcher_send(hass, SIGNAL_SUBDEVICE_ADDED, sub)

    def _on_sub_updated(sub: SubDeviceState) -> None:
        async_dispatcher_send(hass, SIGNAL_SUBDEVICE_UPDATED, sub)

    hub = HeimanLocalHub(
        bind_host=bind_host,
        port=port,
        storage_dir=storage_dir,
        use_tls=True,
        on_gateway_added=_on_gw_added,
        on_gateway_updated=_on_gw_updated,
        on_subdevice_added=_on_sub_added,
        on_subdevice_updated=_on_sub_updated,
    )

    await hub.start()

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = hub

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Heiman Local config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    hub: HeimanLocalHub | None = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    if hub is not None:
        await hub.stop()
    return unload_ok
