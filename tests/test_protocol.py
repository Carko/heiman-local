"""End-to-end tests for Heiman Local BLE crypto, TLSv1.2 RSA MQTT server, and JetLinks hub."""

from __future__ import annotations

import asyncio
import hashlib
import json
import ssl
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_components"))

from heiman_local.ble import (  # noqa: E402
    aes_cbc_decrypt_frame,
    aes_cbc_encrypt_frame,
    derive_init_key_iv,
    parse_advertisement,
)
from heiman_local.hub import HeimanLocalHub  # noqa: E402
from heiman_local.mqtt_server import (  # noqa: E402
    HEIMAN_TLS_CIPHERS,
    _encode_remaining_length,
    _encode_utf8,
    _read_remaining_length,
    _read_utf8,
)


def _build_connect(client_id: str, username: str, password: str, keepalive: int = 60) -> bytes:
    var = _encode_utf8("MQTT") + bytes([4, 0xC2]) + struct.pack("!H", keepalive)
    payload = _encode_utf8(client_id) + _encode_utf8(username) + _encode_utf8(password)
    body = var + payload
    return bytes([0x10]) + _encode_remaining_length(len(body)) + body


def _build_subscribe(packet_id: int, topics: list[str]) -> bytes:
    body = bytearray(struct.pack("!H", packet_id))
    for t in topics:
        body.extend(_encode_utf8(t))
        body.append(0)
    return bytes([0x82]) + _encode_remaining_length(len(body)) + bytes(body)


def _build_publish(topic: str, payload: dict, qos: int = 1, packet_id: int = 1) -> bytes:
    raw = json.dumps(payload).encode("utf-8")
    body = bytearray(_encode_utf8(topic))
    if qos > 0:
        body.extend(struct.pack("!H", packet_id))
    body.extend(raw)
    hdr = 0x30 | (qos << 1)
    return bytes([hdr]) + _encode_remaining_length(len(body)) + bytes(body)


async def _read_mqtt_packet(reader: asyncio.StreamReader) -> tuple[int, bytes]:
    hdr = await asyncio.wait_for(reader.readexactly(1), timeout=5.0)
    rem = await asyncio.wait_for(_read_remaining_length(reader), timeout=5.0)
    body = await asyncio.wait_for(reader.readexactly(rem), timeout=5.0) if rem else b""
    return hdr[0] >> 4, body


class TestHeimanBLE(unittest.TestCase):
    def test_init_key_and_frame_roundtrip(self) -> None:
        pid = "1733421468953686016"
        mac = "aabbcc112233"
        key, iv = derive_init_key_iv(pid, mac)
        expected = hashlib.md5(f"{pid}{mac}".encode("ascii")).digest()
        self.assertEqual(key, expected)
        self.assertEqual(iv, expected)

        msg = {
            "type": "keygen",
            "seq": 1,
            "keylist": {"key": "1234567890abcdef", "iv": "fedcba0987654321"},
        }
        frame = aes_cbc_encrypt_frame(msg, key, iv)
        self.assertEqual(frame[0], 0x23)
        self.assertEqual(frame[1] % 16, 0)
        self.assertEqual(len(frame), 2 + frame[1])
        decoded = aes_cbc_decrypt_frame(frame, key, iv)
        self.assertEqual(decoded, msg)

    def test_parse_ble_advertisement(self) -> None:
        # Simulate Bleak splitting AD 0xFF "aabbcc112233" into company_id=0x6161 ("aa") + b"bbcc112233"
        company_id = int.from_bytes(b"aa", "little")
        gw = parse_advertisement(
            address="AA:BB:CC:11:22:33",
            local_name="HM",
            service_data={"00003030-0000-1000-8000-00805f9b34fb": b"1733421468953686016"},
            manufacturer_data={company_id: b"bbcc112233"},
            rssi=-55,
        )
        self.assertIsNotNone(gw)
        assert gw is not None
        self.assertEqual(gw.product_id, "1733421468953686016")
        self.assertEqual(gw.mac_hex, "aabbcc112233")
        self.assertTrue(gw.mac_from_mfg)

        # Fallback when SCAN_RSP manufacturer_data is absent: XOR LSB of BLE MAC (:11 -> :10)
        gw2 = parse_advertisement(
            address="3C:22:7F:A0:07:11",
            local_name="HM",
            service_data={"00003030-0000-1000-8000-00805f9b34fb": b"1733421468953686016"},
            manufacturer_data={},
            rssi=-60,
        )
        self.assertIsNotNone(gw2)
        assert gw2 is not None
        self.assertEqual(gw2.mac_hex, "3c227fa00710")
        self.assertFalse(gw2.mac_from_mfg)


class TestHeimanMQTTHub(unittest.IsolatedAsyncioTestCase):
    async def test_tls_rsa_handshake_and_full_jetlinks_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            hub = HeimanLocalHub(
                bind_host="127.0.0.1",
                port=0,  # ephemeral port
                storage_dir=tmpdir,
                use_tls=True,
            )
            await hub.start()
            try:
                sock = hub.server._server.sockets[0]  # type: ignore[union-attr]
                port = sock.getsockname()[1]

                # Client restricted STRICTLY to the WS2GW-R firmware's RSA ciphersuites + no verify
                client_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                client_ssl.check_hostname = False
                client_ssl.verify_mode = ssl.CERT_NONE
                client_ssl.minimum_version = ssl.TLSVersion.TLSv1_2
                client_ssl.maximum_version = ssl.TLSVersion.TLSv1_2
                client_ssl.set_ciphers(HEIMAN_TLS_CIPHERS)

                reader, writer = await asyncio.open_connection(
                    "127.0.0.1", port, ssl=client_ssl
                )
                cipher = writer.get_extra_info("cipher")
                self.assertIn("AES", cipher[0])

                pid = "1733421468953686016"
                did = "1992799887691415552"
                secret = "e5fa2706e4fd404dbe504c5126e9d68b"
                pw = hashlib.md5(f"{pid}|{secret}".encode()).hexdigest()

                # 1. CONNECT -> CONNACK
                writer.write(_build_connect(did, f"pid_{pid}", pw))
                await writer.drain()
                ptype, body = await _read_mqtt_packet(reader)
                self.assertEqual(ptype, 2)
                self.assertEqual(body, b"\x00\x00")

                # 2. SUBSCRIBE -> SUBACK
                writer.write(
                    _build_subscribe(
                        1,
                        [
                            f"/{pid}/{did}/user/bind/query/reply",
                            f"/{pid}/{did}/time-sync/reply",
                            f"/{pid}/{did}/topo/get_reply",
                            f"/{pid}/{did}/child/getDeviceInfo/reply",
                            f"/{pid}/{did}/add/subdevice",
                        ],
                    )
                )
                await writer.drain()
                ptype, body = await _read_mqtt_packet(reader)
                self.assertEqual(ptype, 9)

                # 3. /user/bind/query -> expect reply with data[].userId
                writer.write(_build_publish(f"/{pid}/{did}/user/bind/query", {}, qos=0))
                await writer.drain()
                ptype, body = await _read_mqtt_packet(reader)
                self.assertEqual(ptype, 3)
                topic, off = _read_utf8(body, 0)
                self.assertEqual(topic, f"/{pid}/{did}/user/bind/query/reply")
                reply = json.loads(body[off:].decode())
                self.assertTrue(reply["data"][0]["userId"])

                # 4. /time-sync -> expect timestamp ms
                writer.write(_build_publish(f"/{pid}/{did}/time-sync", {}, qos=0))
                await writer.drain()
                ptype, body = await _read_mqtt_packet(reader)
                topic, off = _read_utf8(body, 0)
                self.assertEqual(topic, f"/{pid}/{did}/time-sync/reply")
                self.assertGreater(json.loads(body[off:].decode())["timestamp"], 1_700_000_000_000)

                # 5. Gateway built-in T/H report
                writer.write(
                    _build_publish(
                        f"/{pid}/{did}/properties/report",
                        {"deviceId": did, "properties": {"CurrentTemperature": "22.50", "CurrentHumidity": "48.10"}},
                        qos=1,
                        packet_id=10,
                    )
                )
                await writer.drain()
                ptype, body = await _read_mqtt_packet(reader)
                self.assertEqual(ptype, 4)  # PUBACK
                self.assertEqual(hub.gateways[did].properties["CurrentTemperature"], "22.50")

                # 6. Sub-device pairing registration (/child/<sn>/getDeviceInfo -> reply without "code")
                sub_pid = "1734821218500292608"  # SmokeAlarm
                writer.write(
                    _build_publish(
                        f"/{pid}/{did}/child/SMK12345/getDeviceInfo",
                        {"headers": {"productId": sub_pid, "deviceName": "SMK12345"}},
                        qos=0,
                    )
                )
                await writer.drain()
                ptype, body = await _read_mqtt_packet(reader)
                topic, off = _read_utf8(body, 0)
                self.assertEqual(topic, f"/{pid}/{did}/child/getDeviceInfo/reply")
                reg_reply = json.loads(body[off:].decode())
                self.assertNotIn("code", reg_reply["headers"])
                self.assertEqual(reg_reply["headers"]["deviceName"], "SMK12345")
                child_id = reg_reply["headers"]["deviceId"]
                self.assertIn(child_id, hub.subdevices)
                self.assertEqual(hub.subdevices[child_id].category, "smoke")

                # 7. Sub-device alarm, battery, and direct firmware/report (must NOT create a ghost gateway)
                writer.write(
                    _build_publish(
                        f"/{pid}/{did}/child/{child_id}/properties/report",
                        {"properties": {"SmokeSensorState": 1, "BatteryPercentage": 95, "RSSI": 100}},
                        qos=0,
                    )
                )
                writer.write(
                    _build_publish(
                        f"/{sub_pid}/{child_id}/firmware/report",
                        {"version": "2.6", "timestamp": 1797681891715},
                        qos=0,
                    )
                )
                await writer.drain()
                await asyncio.sleep(0.05)
                self.assertEqual(hub.subdevices[child_id].properties["SmokeSensorState"], 1)
                self.assertEqual(hub.subdevices[child_id].properties["BatteryPercentage"], 95)
                self.assertEqual(hub.subdevices[child_id].firmware_version, "2.6")
                self.assertEqual(len(hub.gateways), 1)

                # 8. Outbound permit_join command
                ok = await hub.permit_join(did, duration=45)
                self.assertTrue(ok)
                ptype, body = await _read_mqtt_packet(reader)
                topic, off = _read_utf8(body, 0)
                self.assertEqual(topic, f"/{pid}/{did}/add/subdevice")
                self.assertEqual(json.loads(body[off:].decode()), {"body": {"time": 45, "network": 1}})

                # 9. /topo/get returns persisted sub-device
                writer.write(_build_publish(f"/{pid}/{did}/topo/get", {}, qos=0))
                await writer.drain()
                ptype, body = await _read_mqtt_packet(reader)
                topic, off = _read_utf8(body, 0)
                self.assertEqual(topic, f"/{pid}/{did}/topo/get_reply")
                topo = json.loads(body[off:].decode())
                self.assertEqual(topo["continue"], 0)
                self.assertEqual(len(topo["data"]), 1)
                self.assertEqual(topo["data"][0]["deviceId"], child_id)

                writer.close()
                await writer.wait_closed()
            finally:
                await hub.stop()

            # 10. Verify registry persisted cleanly across restart
            hub2 = HeimanLocalHub(bind_host="127.0.0.1", port=0, storage_dir=tmpdir, use_tls=True)
            hub2.load_registry()
            self.assertIn("1992799887691415552", hub2.gateways)
            self.assertEqual(len(hub2.subdevices), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
