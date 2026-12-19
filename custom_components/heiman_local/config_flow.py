"""Config & Options flow for Heiman Local (BLE auto-discovery + manual hub + BLE provisioner)."""

from __future__ import annotations

import logging
import socket
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components import bluetooth, network
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResult

from .ble import DiscoveredGateway, parse_advertisement, provision_gateway
from .const import (
    CONF_ADVERTISED_HOST,
    CONF_BIND_HOST,
    CONF_BLE_ADDRESS,
    CONF_PORT,
    CONF_WIFI_PASSWORD,
    CONF_WIFI_SSID,
    DEFAULT_BIND_HOST,
    DEFAULT_PORT,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)


async def _async_guess_ha_ip(hass: HomeAssistant) -> str:
    """Return HA's preferred LAN IPv4 address without requiring internet access."""
    try:
        ip = await network.async_get_source_ip(hass, target_ip="10.255.255.255")
        if ip and ip != "127.0.0.1":
            return ip
    except Exception:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return str(s.getsockname()[0])
    except OSError:
        return ""


def _discover_heiman_ble_gateways(hass: HomeAssistant) -> dict[str, DiscoveredGateway]:
    """Read currently advertising connectable WS2GW-R gateways from HA's Bluetooth cache."""
    found: dict[str, DiscoveredGateway] = {}
    for info in bluetooth.async_discovered_service_info(hass, connectable=True):
        gw = parse_advertisement(
            address=info.address,
            local_name=info.name,
            service_data=dict(info.service_data),
            manufacturer_data=dict(info.manufacturer_data),
            rssi=info.rssi,
        )
        if gw is not None:
            found[gw.address] = gw
    return found


class HeimanLocalConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle config flow for Heiman Local."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovered_gw: DiscoveredGateway | None = None

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> HeimanLocalOptionsFlow:
        return HeimanLocalOptionsFlow(config_entry)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Start the local TLS MQTT hub on port 1884."""
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")

        if user_input is not None:
            return self.async_create_entry(
                title=f"Heiman Local (:{user_input[CONF_PORT]})",
                data={
                    CONF_BIND_HOST: user_input[CONF_BIND_HOST],
                    CONF_PORT: int(user_input[CONF_PORT]),
                },
            )

        schema = vol.Schema(
            {
                vol.Optional(CONF_BIND_HOST, default=DEFAULT_BIND_HOST): str,
                vol.Optional(CONF_PORT, default=DEFAULT_PORT): int,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> FlowResult:
        """Handle HA Bluetooth discovery of a WS2GW-R in pairing mode ('HM')."""
        gw = parse_advertisement(
            address=discovery_info.address,
            local_name=discovery_info.name,
            service_data=dict(discovery_info.service_data),
            manufacturer_data=dict(discovery_info.manufacturer_data),
            rssi=discovery_info.rssi,
        )
        if gw is None:
            return self.async_abort(reason="not_supported")

        await self.async_set_unique_id(f"ble_{gw.mac_hex}")
        self._discovered_gw = gw
        self.context["title_placeholders"] = {
            "name": f"Heiman WS2GW-R ({gw.mac_hex[-6:].upper()})"
        }
        return await self.async_step_bluetooth_provision()

    async def async_step_bluetooth_provision(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Provision the discovered WS2GW-R over BLE to point at this HA host."""
        assert self._discovered_gw is not None
        errors: dict[str, str] = {}
        existing = self._async_current_entries()
        hub_port = int(existing[0].data.get(CONF_PORT, DEFAULT_PORT)) if existing else DEFAULT_PORT

        if user_input is not None:
            ble_dev = bluetooth.async_ble_device_from_address(
                self.hass, self._discovered_gw.address, connectable=True
            )
            if ble_dev is None:
                errors["base"] = "ble_not_found"
            else:
                try:
                    # Refresh latest service info in case SCAN_RSP arrived after initial discovery
                    latest = bluetooth.async_last_service_info(
                        self.hass, self._discovered_gw.address, connectable=True
                    )
                    if latest is not None:
                        refreshed = parse_advertisement(
                            address=latest.address,
                            local_name=latest.name,
                            service_data=dict(latest.service_data),
                            manufacturer_data=dict(latest.manufacturer_data),
                            rssi=latest.rssi,
                        )
                        if refreshed is not None and refreshed.mac_from_mfg:
                            self._discovered_gw = refreshed

                    # Only wait for BLE netstatus if the local port 1884 hub is already running;
                    # otherwise finish right after link=ok so HA immediately starts the hub!
                    await provision_gateway(
                        ble_device_or_address=ble_dev,
                        product_id=self._discovered_gw.product_id,
                        mac_hex=self._discovered_gw.mac_hex,
                        mqtt_host=user_input[CONF_ADVERTISED_HOST].strip(),
                        mqtt_port=hub_port,
                        wifi_ssid=user_input[CONF_WIFI_SSID],
                        wifi_password=user_input[CONF_WIFI_PASSWORD],
                        wait_for_connected=bool(existing),
                    )
                except Exception as err:
                    _LOGGER.exception(
                        "BLE provisioning failed (%s: %s)", type(err).__name__, err
                    )
                    errors["base"] = "provision_failed"
                else:
                    if existing:
                        return self.async_abort(reason="provisioned_existing_hub")
                    return self.async_create_entry(
                        title=f"Heiman Local (:{hub_port})",
                        data={
                            CONF_BIND_HOST: DEFAULT_BIND_HOST,
                            CONF_PORT: hub_port,
                        },
                    )

        default_host = await _async_guess_ha_ip(self.hass)
        schema = vol.Schema(
            {
                vol.Required(CONF_ADVERTISED_HOST, default=default_host): str,
                vol.Required(CONF_WIFI_SSID): str,
                vol.Required(CONF_WIFI_PASSWORD): str,
            }
        )
        return self.async_show_form(
            step_id="bluetooth_provision",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "mac": self._discovered_gw.mac_hex,
                "product_id": self._discovered_gw.product_id,
            },
        )


class HeimanLocalOptionsFlow(config_entries.OptionsFlow):
    """Options flow allowing manual BLE provisioning of gateways from the integration UI."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Pick an advertising WS2GW-R gateway seen by HA Bluetooth and provision it."""
        errors: dict[str, str] = {}
        discovered = _discover_heiman_ble_gateways(self.hass)
        hub_port = int(self._config_entry.data.get(CONF_PORT, DEFAULT_PORT))

        if user_input is not None:
            addr = user_input[CONF_BLE_ADDRESS]
            gw = discovered.get(addr)
            ble_dev = bluetooth.async_ble_device_from_address(
                self.hass, addr, connectable=True
            )
            if gw is None or ble_dev is None:
                errors["base"] = "ble_not_found"
            else:
                try:
                    await provision_gateway(
                        ble_device_or_address=ble_dev,
                        product_id=gw.product_id,
                        mac_hex=gw.mac_hex,
                        mqtt_host=user_input[CONF_ADVERTISED_HOST].strip(),
                        mqtt_port=hub_port,
                        wifi_ssid=user_input[CONF_WIFI_SSID],
                        wifi_password=user_input[CONF_WIFI_PASSWORD],
                        wait_for_connected=True,
                    )
                except Exception as err:
                    _LOGGER.exception(
                        "BLE provisioning failed (%s: %s)", type(err).__name__, err
                    )
                    errors["base"] = "provision_failed"
                else:
                    return self.async_create_entry(title="", data={})

        if not discovered:
            return self.async_abort(reason="no_ble_gateways_found")

        choices = {
            addr: f"Heiman WS2GW-R ({gw.mac_hex}) [{gw.rssi} dBm]"
            for addr, gw in discovered.items()
        }
        default_host = await _async_guess_ha_ip(self.hass)
        schema = vol.Schema(
            {
                vol.Required(CONF_BLE_ADDRESS): vol.In(choices),
                vol.Required(CONF_ADVERTISED_HOST, default=default_host): str,
                vol.Required(CONF_WIFI_SSID): str,
                vol.Required(CONF_WIFI_PASSWORD): str,
            }
        )
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
        )
