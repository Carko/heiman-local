"""BLE provisioning client for Heiman WS2GW-R gateways.

Implements the exact two-stage AES-128-CBC protocol at firmware 0x0333fc..0x03470c:
- GATT Service 0xFFFF, Write 0xFF01, Notify 0xFF03
- Frame format: b'#' + uint8(cipher_len) + AES-128-CBC(zero_pad(json))
- Stage 1 (keygen): key = iv = MD5(product_id + lowercase_12hex_mac) [16 raw bytes]
- Stage 2 (config, link, netstatus): key = iv = 16-byte ASCII session key/iv
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import string
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .const import (
    BLE_ADV_SERVICE_DATA_PID_UUID,
    BLE_CHAR_NOTIFY_UUID,
    BLE_CHAR_WRITE_UUID,
    BLE_LOCAL_NAME,
    DEFAULT_HTTP_PLACEHOLDER,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class DiscoveredGateway:
    """Information extracted from WS2GW-R BLE advertising + scan response."""

    address: str
    name: str
    product_id: str
    mac_hex: str  # 12-char lowercase hex (Wi-Fi MAC used in initKey derivation)
    rssi: int | None = None
    mac_from_mfg: bool = False


def xor_mac_lsb(mac_hex: str) -> str:
    """Flip bit 0 of the last MAC byte (firmware 0x024d60 derives BLE MAC = Wi-Fi MAC ^ 1)."""
    clean = mac_hex.replace(":", "").replace("-", "").lower()
    if len(clean) != 12:
        raise ValueError(f"Expected 12-char hex MAC, got {mac_hex!r}")
    last = int(clean[10:12], 16) ^ 0x01
    return f"{clean[:10]}{last:02x}"


def derive_init_key_iv(product_id: str, mac_hex: str) -> tuple[bytes, bytes]:
    """Derive 16-byte AES-128-CBC key and IV for the initial `keygen` frame.

    Matches firmware 0x033516..0x0335a4:
      raw = MD5(f"{product_id}{mac_hex.lower()}".encode("ascii"))
      key = raw, iv = raw
    """
    clean_mac = mac_hex.replace(":", "").replace("-", "").lower()
    if len(clean_mac) != 12:
        raise ValueError(f"Expected 12-char hex MAC, got {mac_hex!r}")
    digest = hashlib.md5(f"{product_id}{clean_mac}".encode("ascii")).digest()
    return digest, digest


def aes_cbc_encrypt_frame(payload: dict[str, Any] | bytes, key: bytes, iv: bytes) -> bytes:
    """Serialize JSON (if dict), zero-pad to 16B multiple, encrypt, and frame with '#'."""
    if len(key) != 16 or len(iv) != 16:
        raise ValueError("AES-128-CBC requires 16-byte key and 16-byte IV")
    raw = (
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
        if isinstance(payload, dict)
        else payload
    )
    rem = len(raw) % 16
    padded = raw + (b"\x00" * ((16 - rem) % 16))
    if not padded:
        padded = b"\x00" * 16
    if len(padded) > 255:
        raise ValueError(f"Encrypted payload too long ({len(padded)} > 255 bytes)")

    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    ct = enc.update(padded) + enc.finalize()
    return bytes([0x23, len(ct)]) + ct


def aes_cbc_decrypt_frame(frame: bytes, key: bytes, iv: bytes) -> dict[str, Any]:
    """Verify '#' framing, decrypt AES-128-CBC, strip trailing NULs, and parse JSON."""
    if len(frame) < 18 or frame[0] != 0x23:
        raise ValueError(f"Invalid Heiman BLE frame header: {frame[:4].hex()}")
    ct_len = frame[1]
    if ct_len == 0 or ct_len % 16 != 0 or len(frame) < 2 + ct_len:
        raise ValueError(
            f"Invalid ciphertext length {ct_len} for frame of {len(frame)} bytes"
        )
    ct = frame[2 : 2 + ct_len]
    dec = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    pt = dec.update(ct) + dec.finalize()
    text = pt.rstrip(b"\x00").decode("utf-8")
    return json.loads(text)


def parse_advertisement(
    address: str,
    local_name: str | None,
    service_data: dict[str, bytes],
    manufacturer_data: dict[int, bytes],
    rssi: int | None = None,
) -> DiscoveredGateway | None:
    """Parse WS2GW-R BLE advertisement + scan response into DiscoveredGateway."""
    if local_name != BLE_LOCAL_NAME:
        return None

    pid_bytes = service_data.get(BLE_ADV_SERVICE_DATA_PID_UUID)
    if not pid_bytes:
        # Some stacks expose short 16-bit key "3030"
        pid_bytes = service_data.get("3030")
    if not pid_bytes:
        return None
    product_id = pid_bytes.decode("ascii", errors="ignore").strip("\x00")
    if not product_id.isdigit():
        return None

    # Scan response AD 0xFF carries 12 ASCII lowercase hex chars of the MAC.
    # Bleak splits the first 2 bytes into the integer company_id key (little-endian),
    # so reassemble the raw manufacturer payload: le16(company_id) + data.
    mac_hex = ""
    for company_id, mdata in manufacturer_data.items():
        full = company_id.to_bytes(2, "little") + bytes(mdata)
        text = full.decode("ascii", errors="ignore").strip("\x00")
        if len(text) >= 12 and all(c in "0123456789abcdefABCDEF" for c in text[:12]):
            mac_hex = text[:12].lower()
            break

    mac_from_mfg = bool(mac_hex)
    if not mac_hex:
        # Fallback to BLE address when SCAN_RSP manufacturer data wasn't captured yet:
        # Firmware 0x024d60 sets BLE MAC = Wi-Fi MAC ^ 0x01, so XOR LSB back first.
        addr_clean = address.replace(":", "").replace("-", "").lower()
        if len(addr_clean) == 12 and all(c in "0123456789abcdef" for c in addr_clean):
            mac_hex = xor_mac_lsb(addr_clean)
        else:
            return None

    return DiscoveredGateway(
        address=address,
        name=local_name,
        product_id=product_id,
        mac_hex=mac_hex,
        rssi=rssi,
        mac_from_mfg=mac_from_mfg,
    )


def _random_ascii_16() -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(16))


async def scan_gateways(
    timeout: float = 8.0, dump_all: bool = False
) -> list[DiscoveredGateway]:
    """Scan for advertising Heiman WS2GW-R gateways over BLE.

    Merges ADV_IND and SCAN_RSP fields per BLE address (Windows WinRT and some
    BlueZ adapters deliver them in separate callbacks).
    """
    from bleak import BleakScanner

    merged: dict[str, dict[str, Any]] = {}
    found: dict[str, DiscoveredGateway] = {}

    def _callback(device: Any, adv: Any) -> None:
        state = merged.setdefault(
            device.address,
            {
                "name": None,
                "service_data": {},
                "manufacturer_data": {},
                "rssi": None,
            },
        )
        name = adv.local_name or device.name
        if name:
            state["name"] = name
        if adv.service_data:
            state["service_data"].update(adv.service_data)
        if adv.manufacturer_data:
            state["manufacturer_data"].update(adv.manufacturer_data)
        if getattr(adv, "rssi", None) is not None:
            state["rssi"] = adv.rssi

        gw = parse_advertisement(
            address=device.address,
            local_name=state["name"],
            service_data=state["service_data"],
            manufacturer_data=state["manufacturer_data"],
            rssi=state["rssi"],
        )
        if gw is not None:
            found[gw.address] = gw

    scanner = BleakScanner(detection_callback=_callback)
    await scanner.start()
    try:
        await asyncio.sleep(timeout)
    finally:
        await scanner.stop()

    if dump_all:
        for addr, st in sorted(merged.items()):
            sd = {k: bytes(v).hex() for k, v in st["service_data"].items()}
            md = {hex(k): bytes(v).hex() for k, v in st["manufacturer_data"].items()}
            print(
                f"  [BLE] addr={addr} name={st['name']!r} rssi={st['rssi']} "
                f"svc={sd} mfg={md}"
            )
    return list(found.values())


async def provision_gateway(
    ble_device_or_address: Any,
    product_id: str,
    mac_hex: str,
    mqtt_host: str,
    wifi_ssid: str,
    wifi_password: str,
    mqtt_port: int = 1884,
    http_host: str = DEFAULT_HTTP_PLACEHOLDER,
    wait_for_connected: bool = True,
    step_timeout: float = 10.0,
    connect_timeout: float = 45.0,
) -> dict[str, Any]:
    """Run full BLE provisioning: keygen -> config(http/mqtt) -> link(WiFi) -> netstatus.

    Works with either a Bleak `BLEDevice` (including Home Assistant bluetooth proxies)
    or a string address.

    IMPORTANT: Firmware 0x038460 calls strchr(mqtt, ':') without a NULL check to split
    host and port, so msg.mqtt MUST include ':port' (e.g. '10.1.19.242:1884').
    """
    from bleak import BleakClient

    if not mqtt_host or not http_host:
        raise ValueError("Both mqtt_host and http_host must be non-empty (firmware check)")
    mqtt_endpoint = mqtt_host if ":" in mqtt_host else f"{mqtt_host}:{mqtt_port}"
    if len(mqtt_endpoint) > 63 or len(http_host) > 63:
        raise ValueError("mqtt endpoint and http_host must be <= 63 characters")

    session_key_str = _random_ascii_16()
    session_iv_str = _random_ascii_16()
    sess_key = session_key_str.encode("ascii")
    sess_iv = session_iv_str.encode("ascii")

    rx_queue: asyncio.Queue[bytes] = asyncio.Queue()
    rx_buf = bytearray()

    def _on_notify(_sender: Any, data: bytearray) -> None:
        rx_buf.extend(data)
        while len(rx_buf) >= 2:
            if rx_buf[0] != 0x23:
                del rx_buf[0]
                continue
            need = 2 + rx_buf[1]
            if len(rx_buf) < need:
                break
            pkt = bytes(rx_buf[:need])
            del rx_buf[:need]
            rx_queue.put_nowait(pkt)

    async def _recv_json(timeout: float) -> dict[str, Any]:
        pkt = await asyncio.wait_for(rx_queue.get(), timeout=timeout)
        return aes_cbc_decrypt_frame(pkt, sess_key, sess_iv)

    async def _write_frame(client: Any, frame: bytes) -> None:
        # Firmware 0x033f7e -> AnalyseNetworkConfigData(0x03348c) does NOT reassemble
        # separate GATT writes; always pass the complete frame in one write_gatt_char()
        # call so the BLE stack uses a full-MTU write or GATT Long Write (Prepare+Execute).
        await client.write_gatt_char(BLE_CHAR_WRITE_UUID, frame, response=True)

    result: dict[str, Any] = {
        "product_id": product_id,
        "mac": mac_hex,
        "mqtt_host": mqtt_endpoint,
        "http_host": http_host,
        "connected": False,
    }

    # Prefer bleak-retry-connector when available (essential for ESPHome Bluetooth proxies in HA)
    client: Any
    try:
        from bleak.backends.device import BLEDevice
        from bleak_retry_connector import establish_connection

        if isinstance(ble_device_or_address, BLEDevice):
            client = await establish_connection(
                BleakClient,
                ble_device_or_address,
                name=f"Heiman-{mac_hex[-6:]}",
                max_attempts=3,
            )
            managed_manually = True
        else:
            client = BleakClient(ble_device_or_address, timeout=20.0)
            await client.connect()
            managed_manually = True
    except ImportError:
        client = BleakClient(ble_device_or_address, timeout=20.0)
        await client.connect()
        managed_manually = True

    try:
        await client.start_notify(BLE_CHAR_NOTIFY_UUID, _on_notify)
        try:
            # 1. keygen (encrypted with initKey, reply encrypted with new session key).
            # If the primary MAC gets no reply (e.g. SCAN_RSP missed & BLE MAC differs by LSB),
            # automatically retry once with xor_mac_lsb(mac_hex).
            keygen_req = {
                "type": "keygen",
                "seq": 1,
                "keylist": {"key": session_key_str, "iv": session_iv_str},
            }
            candidate_macs = [mac_hex, xor_mac_lsb(mac_hex)]
            keygen_rsp: dict[str, Any] | None = None
            last_err: Exception | None = None
            for idx, cand_mac in enumerate(candidate_macs):
                cand_key, cand_iv = derive_init_key_iv(product_id, cand_mac)
                _LOGGER.debug(
                    "BLE -> keygen attempt %d (pid=%s mac=%s)", idx + 1, product_id, cand_mac
                )
                await _write_frame(
                    client, aes_cbc_encrypt_frame(keygen_req, cand_key, cand_iv)
                )
                try:
                    keygen_rsp = await _recv_json(
                        min(step_timeout, 5.0) if idx == 0 else step_timeout
                    )
                    result["mac"] = cand_mac
                    break
                except asyncio.TimeoutError as err:
                    last_err = err
                    _LOGGER.warning(
                        "No keygen reply for mac=%s (attempt %d/%d)",
                        cand_mac,
                        idx + 1,
                        len(candidate_macs),
                    )
            if keygen_rsp is None:
                raise TimeoutError(
                    f"Timed out waiting for keygen ack from {product_id} "
                    f"(tried MACs {candidate_macs})"
                ) from last_err
            _LOGGER.debug("BLE <- keygen: %s", keygen_rsp)
            if keygen_rsp.get("type") != "keygen" or keygen_rsp.get("result") != "ack":
                raise RuntimeError(f"Unexpected keygen response: {keygen_rsp}")

            # 2. config (set custom http + mqtt host:port in NVRAM)
            cfg_req = {
                "type": "config",
                "seq": 2,
                "msg": {"http": http_host, "mqtt": mqtt_endpoint},
            }
            _LOGGER.debug("BLE -> config: %s", cfg_req)
            await _write_frame(
                client, aes_cbc_encrypt_frame(cfg_req, sess_key, sess_iv)
            )
            cfg_rsp = await _recv_json(step_timeout)
            _LOGGER.debug("BLE <- config: %s", cfg_rsp)
            if cfg_rsp.get("type") != "config" or cfg_rsp.get("result") != "ok":
                raise RuntimeError(f"Unexpected config response: {cfg_rsp}")

            # 3. link (Wi-Fi SSID + password)
            link_req = {
                "type": "link",
                "seq": 3,
                "wifi": {"ssid": wifi_ssid, "password": wifi_password},
            }
            _LOGGER.debug("BLE -> link (ssid=%s)", wifi_ssid)
            await _write_frame(
                client, aes_cbc_encrypt_frame(link_req, sess_key, sess_iv)
            )
            link_rsp = await _recv_json(step_timeout)
            _LOGGER.debug("BLE <- link: %s", link_rsp)
            if link_rsp.get("type") != "link" or link_rsp.get("result") != "ok":
                raise RuntimeError(f"Unexpected link response: {link_rsp}")

            # 4. Wait for netstatus connected notification, then send final ok
            if wait_for_connected:
                try:
                    status_msg = await _recv_json(connect_timeout)
                    _LOGGER.debug("BLE <- netstatus: %s", status_msg)
                    result["netstatus"] = status_msg
                    if status_msg.get("status") == "connected":
                        result["connected"] = True
                        ack = {"type": "netstatus", "seq": 5, "result": "ok"}
                        await _write_frame(
                            client, aes_cbc_encrypt_frame(ack, sess_key, sess_iv)
                        )
                except asyncio.TimeoutError:
                    _LOGGER.warning(
                        "Timed out waiting for BLE netstatus (gateway may still connect to MQTT)"
                    )
        finally:
            try:
                await client.stop_notify(BLE_CHAR_NOTIFY_UUID)
            except Exception:
                pass
    finally:
        if managed_manually:
            try:
                await client.disconnect()
            except Exception:
                pass

    return result
