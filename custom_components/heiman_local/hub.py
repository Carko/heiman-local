"""Heiman WS2GW-R local JetLinks protocol hub (HA-independent core)."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .const import (
    CATEGORY_GATEWAY,
    CATEGORY_UNKNOWN,
    GATEWAY_PRODUCT_IDS,
    SUBDEVICE_PRODUCT_MAP,
)
from .mqtt_server import HeimanMQTTServer, MQTTClientSession

_LOGGER = logging.getLogger(__name__)


@dataclass
class GatewayState:
    """State of a connected or known Heiman WS2GW-R gateway."""

    device_id: str
    product_id: str
    online: bool = False
    peer: str | None = None
    firmware_version: str | None = None
    properties: dict[str, Any] = field(default_factory=dict)
    last_seen: float = field(default_factory=time.time)

    @property
    def model(self) -> str:
        return GATEWAY_PRODUCT_IDS.get(self.product_id, "WS2GW-R")

    def to_storage(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "product_id": self.product_id,
            "firmware_version": self.firmware_version,
        }


@dataclass
class SubDeviceState:
    """State of a paired RF sub-device behind a WS2GW-R gateway."""

    child_id: str  # Assigned ID used in /child/<child_id>/... topics
    gateway_id: str
    product_id: str
    device_name: str  # Sensor SN (e.g. 8-char SN)
    name: str | None = None
    firmware_version: str | None = None
    online: bool = True
    properties: dict[str, Any] = field(default_factory=dict)
    events: dict[str, Any] = field(default_factory=dict)
    last_seen: float = field(default_factory=time.time)

    @property
    def category(self) -> str:
        info = SUBDEVICE_PRODUCT_MAP.get(self.product_id)
        if info:
            return info[0]
        # Infer from reported properties if product_id is unknown
        p = self.properties
        if "SmokeSensorState" in p or "MazePollution" in p:
            return "smoke"
        if "GasSensorState" in p or "CONC" in p:
            return "co"
        if "HeatSensorStatus" in p:
            return "heat"
        if "WaterSensorState" in p:
            return "water"
        if "ContactState" in p or "SwitchState" in p:
            return "door"
        if "MotionAlarmState" in p:
            return "pir"
        if "AlarmSwitch" in p or "AlarmVolume" in p:
            return "siren"
        if "CurrentTemperature" in p or "CurrentHumidity" in p:
            return "th"
        return CATEGORY_UNKNOWN

    @property
    def model(self) -> str:
        info = SUBDEVICE_PRODUCT_MAP.get(self.product_id)
        return info[1] if info else f"Heiman RF ({self.product_id or 'unknown'})"

    def to_storage(self) -> dict[str, Any]:
        return {
            "child_id": self.child_id,
            "gateway_id": self.gateway_id,
            "product_id": self.product_id,
            "device_name": self.device_name,
            "name": self.name,
            "firmware_version": self.firmware_version,
        }


class HeimanLocalHub:
    """Manages the embedded TLS MQTT broker, JetLinks handshakes, and device states."""

    def __init__(
        self,
        bind_host: str,
        port: int,
        storage_dir: str | Path,
        use_tls: bool = True,
        on_gateway_added: Callable[[GatewayState], None] | None = None,
        on_gateway_updated: Callable[[GatewayState], None] | None = None,
        on_subdevice_added: Callable[[SubDeviceState], None] | None = None,
        on_subdevice_updated: Callable[[SubDeviceState], None] | None = None,
        on_raw_message: Callable[[str, str, bytes], None] | None = None,
    ) -> None:
        self.bind_host = bind_host
        self.port = port
        self.storage_dir = Path(storage_dir)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._registry_file = self.storage_dir / "registry.json"

        self.gateways: dict[str, GatewayState] = {}
        self.subdevices: dict[str, SubDeviceState] = {}
        self._sn_to_child: dict[tuple[str, str], str] = {}

        self._on_gateway_added = on_gateway_added
        self._on_gateway_updated = on_gateway_updated
        self._on_subdevice_added = on_subdevice_added
        self._on_subdevice_updated = on_subdevice_updated
        self._on_raw_message = on_raw_message

        self.server = HeimanMQTTServer(
            host=bind_host,
            port=port,
            cert_dir=self.storage_dir,
            on_connect=self._handle_connect,
            on_disconnect=self._handle_disconnect,
            on_publish=self._handle_publish,
            use_tls=use_tls,
        )

        self._save_lock = threading.Lock()

    def _schedule_save(self) -> None:
        """Persist registry off the event loop (non-blocking in Home Assistant)."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.save_registry()
            return
        loop.create_task(asyncio.to_thread(self.save_registry))

    def load_registry(self) -> None:
        """Load persisted gateways and sub-device ID mappings from disk."""
        if not self._registry_file.exists():
            return
        try:
            raw = json.loads(self._registry_file.read_text(encoding="utf-8"))
        except Exception as err:
            _LOGGER.warning("Failed to load Heiman registry: %s", err)
            return

        for gw_data in raw.get("gateways", []):
            did = gw_data.get("device_id")
            pid = gw_data.get("product_id", "")
            if did:
                self.gateways[did] = GatewayState(
                    device_id=did,
                    product_id=pid,
                    online=False,
                    firmware_version=gw_data.get("firmware_version"),
                )
        for sub_data in raw.get("subdevices", []):
            cid = sub_data.get("child_id")
            gid = sub_data.get("gateway_id")
            dn = sub_data.get("device_name")
            if cid and gid and dn:
                sub = SubDeviceState(
                    child_id=cid,
                    gateway_id=gid,
                    product_id=sub_data.get("product_id", ""),
                    device_name=dn,
                    name=sub_data.get("name"),
                    firmware_version=sub_data.get("firmware_version"),
                    online=False,
                )
                self.subdevices[cid] = sub
                self._sn_to_child[(gid, dn)] = cid

    def save_registry(self) -> None:
        """Persist gateways and sub-device ID mappings to disk."""
        with self._save_lock:
            payload = {
                "gateways": [gw.to_storage() for gw in list(self.gateways.values())],
                "subdevices": [sub.to_storage() for sub in list(self.subdevices.values())],
            }
            tmp = self._registry_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(self._registry_file)

    async def start(self) -> None:
        await asyncio.to_thread(self.load_registry)
        await self.server.start()

    async def stop(self) -> None:
        await self.server.stop()
        await asyncio.to_thread(self.save_registry)

    def _product_id_from_username(self, username: str | None) -> str:
        if username and username.startswith("pid_"):
            return username[4:]
        return ""

    def _ensure_gateway(
        self,
        device_id: str,
        product_id: str,
        peer: str | None = None,
        notify: bool = True,
    ) -> GatewayState:
        gw = self.gateways.get(device_id)
        if gw is None:
            gw = GatewayState(
                device_id=device_id,
                product_id=product_id or "1733421468953686016",
                online=True,
                peer=peer,
            )
            self.gateways[device_id] = gw
            self._schedule_save()
            if self._on_gateway_added:
                self._on_gateway_added(gw)
        else:
            changed = False
            if product_id and gw.product_id != product_id:
                gw.product_id = product_id
                changed = True
            if not gw.online:
                gw.online = True
                changed = True
            if peer:
                gw.peer = peer
            gw.last_seen = time.time()
            if changed:
                self._schedule_save()
            if notify and changed and self._on_gateway_updated:
                self._on_gateway_updated(gw)
        return gw

    def _ensure_subdevice(
        self,
        gateway_id: str,
        product_id: str,
        device_name: str,
        name: str | None = None,
        preferred_child_id: str | None = None,
    ) -> SubDeviceState:
        key = (gateway_id, device_name)
        child_id = self._sn_to_child.get(key)
        if child_id and child_id in self.subdevices:
            sub = self.subdevices[child_id]
            changed = False
            if product_id and sub.product_id != product_id:
                sub.product_id = product_id
                changed = True
            if name and sub.name != name:
                sub.name = name
                changed = True
            sub.online = True
            sub.last_seen = time.time()
            if changed:
                self._schedule_save()
            return sub

        # Assign a deterministic, compact numeric-safe child_id (<= 19 chars, fits firmware 20-byte buffer)
        if preferred_child_id and len(preferred_child_id) <= 19:
            child_id = preferred_child_id
        else:
            # Stable 16-char alphanumeric ID based on gateway + SN
            clean_sn = "".join(c for c in device_name if c.isalnum())[:12] or uuid.uuid4().hex[:8]
            child_id = f"hl_{clean_sn}"
            if child_id in self.subdevices and self.subdevices[child_id].gateway_id != gateway_id:
                child_id = f"hl_{uuid.uuid4().hex[:10]}"

        sub = SubDeviceState(
            child_id=child_id,
            gateway_id=gateway_id,
            product_id=product_id,
            device_name=device_name,
            name=name or device_name,
            online=True,
        )
        self.subdevices[child_id] = sub
        self._sn_to_child[key] = child_id
        self._schedule_save()
        if self._on_subdevice_added:
            self._on_subdevice_added(sub)
        return sub

    async def _handle_connect(self, session: MQTTClientSession) -> None:
        pid = self._product_id_from_username(session.username)
        self._ensure_gateway(session.client_id, pid, peer=session.peer)

    async def _handle_disconnect(self, session: MQTTClientSession) -> None:
        gw = self.gateways.get(session.client_id)
        if gw is not None:
            gw.online = False
            if self._on_gateway_updated:
                self._on_gateway_updated(gw)

    async def _handle_publish(
        self, session: MQTTClientSession, topic: str, raw_payload: bytes
    ) -> None:
        if self._on_raw_message:
            self._on_raw_message(session.client_id, topic, raw_payload)

        try:
            data = json.loads(raw_payload.decode("utf-8")) if raw_payload else {}
        except Exception:
            _LOGGER.debug("Non-JSON MQTT payload on %s: %r", topic, raw_payload[:120])
            return

        parts = [p for p in topic.split("/") if p]
        if len(parts) < 3:
            _LOGGER.debug("Ignoring short topic %s", topic)
            return

        pid, did = parts[0], parts[1]
        suffix = "/" + "/".join(parts[2:])

        # Sub-devices report their firmware directly to /<subPid>/<childId>/firmware/report
        # (without /child/ in the topic path) - do NOT treat them as a gateway!
        if did in self.subdevices or (did != session.client_id and pid in SUBDEVICE_PRODUCT_MAP):
            sub = self.subdevices.get(did)
            if sub is not None and suffix == "/firmware/report":
                ver = data.get("version")
                if ver:
                    sub.firmware_version = str(ver)
                    sub.last_seen = time.time()
                    self._schedule_save()
                    if self._on_subdevice_updated:
                        self._on_subdevice_updated(sub)
            return

        gw = self._ensure_gateway(did, pid, peer=session.peer, notify=False)

        # 1. Gateway bind check -> reply with userId so gateway stays bound
        if suffix == "/user/bind/query":
            reply_topic = f"/{pid}/{did}/user/bind/query/reply"
            reply = {"data": [{"userId": "heiman-local"}]}
            await session.publish(reply_topic, json.dumps(reply))
            _LOGGER.debug("Replied to /user/bind/query for %s", did)
            return

        # 2. Time sync -> reply with current epoch milliseconds
        if suffix == "/time-sync":
            reply_topic = f"/{pid}/{did}/time-sync/reply"
            reply = {"timestamp": int(time.time() * 1000)}
            await session.publish(reply_topic, json.dumps(reply))
            _LOGGER.debug("Replied to /time-sync for %s", did)
            return

        # 3. Topology sync -> reply with all known sub-devices for this gateway
        if suffix == "/topo/get":
            reply_topic = f"/{pid}/{did}/topo/get_reply"
            topo_items = [
                {
                    "productId": sub.product_id,
                    "deviceId": sub.child_id,
                    "deviceName": sub.device_name,
                }
                for sub in self.subdevices.values()
                if sub.gateway_id == did
            ]
            reply = {"deviceId": did, "continue": 0, "data": topo_items}
            await session.publish(reply_topic, json.dumps(reply))
            _LOGGER.info(
                "Replied to /topo/get for %s with %d sub-devices", did, len(topo_items)
            )
            return

        # 4. Gateway sys/reset/report -> acknowledge with {"code": 200}
        if suffix == "/sys/reset/report":
            reply_topic = f"/{pid}/{did}/sys/reset/report/reply"
            await session.publish(reply_topic, json.dumps({"code": 200}))
            _LOGGER.debug("Replied to /sys/reset/report for %s", did)
            return

        # 5. Firmware version report
        if suffix == "/firmware/report":
            ver = data.get("version")
            mcu = (
                data.get("properties", {}).get("MCU")
                if isinstance(data.get("properties"), dict)
                else None
            )
            if ver:
                gw.firmware_version = f"{ver} (MCU {mcu})" if mcu else str(ver)
                self._schedule_save()
                if self._on_gateway_updated:
                    self._on_gateway_updated(gw)
            return

        # 5. Gateway properties report (e.g. CurrentTemperature, CurrentHumidity)
        if suffix == "/properties/report":
            props = data.get("properties")
            if isinstance(props, dict):
                gw.properties.update(props)
                gw.last_seen = time.time()
                if self._on_gateway_updated:
                    self._on_gateway_updated(gw)
            return

        # 6. Gateway events
        if suffix.startswith("/event/"):
            event_name = parts[3] if len(parts) > 3 else "unknown"
            gw.properties[f"_last_event_{event_name}"] = data.get("data", data)
            gw.last_seen = time.time()
            if self._on_gateway_updated:
                self._on_gateway_updated(gw)
            return

        # 7. Gateway write reply / child-reply (acknowledgments of outbound property writes)
        if suffix == "/properties/write/reply":
            props = data.get("properties")
            if data.get("success") and isinstance(props, dict):
                gw.properties.update(props)
                gw.last_seen = time.time()
                if self._on_gateway_updated:
                    self._on_gateway_updated(gw)
            return

        if len(parts) >= 4 and parts[2] == "child-reply":
            child_id = parts[3]
            sub = self.subdevices.get(child_id)
            props = data.get("properties")
            if sub is not None and data.get("success") and isinstance(props, dict):
                sub.properties.update(props)
                sub.last_seen = time.time()
                if self._on_subdevice_updated:
                    self._on_subdevice_updated(sub)
            return

        # 8. Child (RF sub-device) messages: /<pid>/<did>/child/<child_or_sn>/<action...>
        if len(parts) >= 4 and parts[2] == "child":
            await self._handle_child_message(session, gw, parts[3:], data)
            return

        _LOGGER.debug("Unhandled topic %s: %s", topic, data)

    async def _handle_child_message(
        self,
        session: MQTTClientSession,
        gw: GatewayState,
        child_parts: list[str],
        data: dict[str, Any],
    ) -> None:
        # Handle both /child/getDeviceInfo and /child/<id>/getDeviceInfo
        action = "/" + "/".join(child_parts[1:]) if len(child_parts) >= 2 else "/" + child_parts[0]
        child_token = child_parts[0] if len(child_parts) >= 2 else ""

        # Sub-device lookup or registration -> MUST reply on /<pid>/<did>/child/getDeviceInfo/reply
        # with {"headers":{"productId":..., "deviceName":..., "deviceId":...}} and NO "code" key!
        if action in ("/getDeviceInfo", "/register") or child_parts[0] in ("getDeviceInfo", "register"):
            headers = data.get("headers") if isinstance(data.get("headers"), dict) else {}
            sub_pid = str(headers.get("productId") or data.get("productId") or "")
            dev_name = str(
                headers.get("deviceName") or data.get("deviceName") or child_token or ""
            )
            friendly = str(headers.get("name") or data.get("name") or dev_name)
            if not dev_name:
                _LOGGER.warning("Child register/getDeviceInfo missing deviceName: %s", data)
                return

            sub = self._ensure_subdevice(
                gateway_id=gw.device_id,
                product_id=sub_pid,
                device_name=dev_name,
                name=friendly,
            )
            reply_topic = f"/{gw.product_id}/{gw.device_id}/child/getDeviceInfo/reply"
            reply = {
                "headers": {
                    "productId": sub.product_id,
                    "deviceName": sub.device_name,
                    "deviceId": sub.child_id,
                }
            }
            await session.publish(reply_topic, json.dumps(reply))
            _LOGGER.info(
                "Registered sub-device %s (%s) -> child_id=%s",
                sub.device_name,
                sub.model,
                sub.child_id,
            )
            return

        # Resolve existing or newly seen sub-device by child_id
        sub = self.subdevices.get(child_token)
        if sub is None:
            # If gateway already had a cloud-assigned child_id before repointing,
            # auto-adopt it dynamically!
            headers = data.get("headers") if isinstance(data.get("headers"), dict) else {}
            sub_pid = str(headers.get("productId") or data.get("productId") or "")
            dev_name = str(headers.get("deviceName") or data.get("deviceName") or child_token)
            sub = self._ensure_subdevice(
                gateway_id=gw.device_id,
                product_id=sub_pid,
                device_name=dev_name,
                preferred_child_id=child_token,
            )

        if action == "/online":
            sub.online = True
            sub.last_seen = time.time()
            if self._on_subdevice_updated:
                self._on_subdevice_updated(sub)
            return

        if action == "/offline":
            sub.online = False
            sub.last_seen = time.time()
            if self._on_subdevice_updated:
                self._on_subdevice_updated(sub)
            return

        if action == "/unregister":
            sub.online = False
            self._sn_to_child.pop((gw.device_id, sub.device_name), None)
            self.subdevices.pop(sub.child_id, None)
            self._schedule_save()
            if self._on_subdevice_updated:
                self._on_subdevice_updated(sub)
            return

        if action == "/properties/report":
            props = data.get("properties")
            if isinstance(props, dict):
                sub.properties.update(props)
                sub.online = True
                sub.last_seen = time.time()
                if self._on_subdevice_updated:
                    self._on_subdevice_updated(sub)
            return

        if action.startswith("/event/"):
            event_name = child_parts[2] if len(child_parts) >= 3 else "event"
            event_data = data.get("data", data)
            sub.events[event_name] = event_data
            # Mirror common alarm events into properties so binary_sensors update immediately
            if isinstance(event_data, dict):
                sub.properties.update(event_data)
            sub.online = True
            sub.last_seen = time.time()
            if self._on_subdevice_updated:
                self._on_subdevice_updated(sub)
            return

    # --- Outbound Control Commands (HA -> Gateway) ---

    async def permit_join(self, gateway_id: str, duration: int = 60) -> bool:
        """Open RF pairing window on N32L406 via /<pid>/<did>/add/subdevice."""
        gw = self.gateways.get(gateway_id)
        if gw is None:
            return False
        topic = f"/{gw.product_id}/{gw.device_id}/add/subdevice"
        payload = {"body": {"time": max(1, min(int(duration), 255)), "network": 1}}
        return await self.server.publish_to_client(gateway_id, topic, json.dumps(payload))

    async def stop_join(self, gateway_id: str) -> bool:
        """Close RF pairing window on N32L406."""
        gw = self.gateways.get(gateway_id)
        if gw is None:
            return False
        topic = f"/{gw.product_id}/{gw.device_id}/add/subdevice"
        payload = {"body": {"time": 0, "network": 0}}
        return await self.server.publish_to_client(gateway_id, topic, json.dumps(payload))

    async def delete_subdevice(self, gateway_id: str, child_id: str) -> bool:
        """Delete a paired RF sub-device via /<pid>/<did>/child/<child_id>/unsubdevice."""
        gw = self.gateways.get(gateway_id)
        sub = self.subdevices.get(child_id)
        if gw is None or sub is None:
            return False
        topic = f"/{gw.product_id}/{gw.device_id}/child/{child_id}/unsubdevice"
        payload = {"deviceId": child_id, "deviceName": sub.device_name}
        return await self.server.publish_to_client(gateway_id, topic, json.dumps(payload))

    async def write_gateway_properties(
        self, gateway_id: str, properties: dict[str, Any]
    ) -> bool:
        """Write properties to the gateway (e.g. LightSwitch, InterAlarm, SetCMD)."""
        gw = self.gateways.get(gateway_id)
        if gw is None:
            return False
        topic = f"/{gw.product_id}/{gw.device_id}/properties/write"
        payload = {
            "messageId": str(int(time.time() * 1000)),
            "deviceId": gateway_id,
            "properties": properties,
        }
        return await self.server.publish_to_client(gateway_id, topic, json.dumps(payload))

    async def write_child_properties(
        self, gateway_id: str, child_id: str, properties: dict[str, Any]
    ) -> bool:
        """Write properties to a sub-device (e.g. Mute, RemoteLocate, AlarmSwitch, BuzzerEnable)."""
        gw = self.gateways.get(gateway_id)
        if gw is None:
            return False
        topic = f"/{gw.product_id}/{gw.device_id}/child/{child_id}/properties/write"
        payload = {
            "messageId": str(int(time.time() * 1000)),
            "deviceId": child_id,
            "properties": properties,
        }
        return await self.server.publish_to_client(gateway_id, topic, json.dumps(payload))
