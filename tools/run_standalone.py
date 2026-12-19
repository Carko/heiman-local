#!/usr/bin/env python3
"""Standalone runner for testing the Heiman Local TLS MQTT 1884 hub without Home Assistant.

Usage:
  python tools/run_standalone.py --host 0.0.0.0 --port 1884 --storage ./data

Interactive commands while running:
  list                       Show known gateways & sub-devices
  join [gateway_id] [secs]   Open RF pairing window (default 60s)
  stop [gateway_id]          Close RF pairing window
  del <gateway_id> <child>   Unpair/delete a sub-device
  gw <gateway_id> <json>     Write gateway properties JSON
  sub <gw_id> <child> <json> Write sub-device properties JSON
  quit                       Stop server
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_components"))

from heiman_local.const import DEFAULT_BIND_HOST, DEFAULT_PORT  # noqa: E402
from heiman_local.hub import GatewayState, HeimanLocalHub, SubDeviceState  # noqa: E402


async def _stdin_loop(hub: HeimanLocalHub, stop_event: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    print(
        "Commands: list | join [gw_id] [sec] | stop [gw_id] | "
        "del <gw_id> <child_id> | gw <gw_id> <json> | sub <gw_id> <child_id> <json> | quit"
    )
    while not stop_event.is_set():
        line = await loop.run_in_executor(None, sys.stdin.readline)
        if not line:
            break
        parts = line.strip().split()
        if not parts:
            continue
        cmd = parts[0].lower()
        try:
            if cmd in ("quit", "exit"):
                stop_event.set()
                break
            elif cmd == "list":
                print("Gateways:")
                for gw in hub.gateways.values():
                    print(
                        f"  {gw.device_id} ({gw.model}, pid={gw.product_id}) "
                        f"online={gw.online} fw={gw.firmware_version} props={gw.properties}"
                    )
                print("Sub-devices:")
                for sub in hub.subdevices.values():
                    print(
                        f"  {sub.child_id} sn={sub.device_name} ({sub.model}) "
                        f"gw={sub.gateway_id} online={sub.online} props={sub.properties}"
                    )
            elif cmd == "join":
                gw_id = parts[1] if len(parts) >= 2 else next(iter(hub.gateways), "")
                sec = int(parts[2]) if len(parts) >= 3 else 60
                ok = await hub.permit_join(gw_id, duration=sec)
                print(f"permit_join({gw_id}, {sec}s) -> {ok}")
            elif cmd == "stop":
                gw_id = parts[1] if len(parts) >= 2 else next(iter(hub.gateways), "")
                ok = await hub.stop_join(gw_id)
                print(f"stop_join({gw_id}) -> {ok}")
            elif cmd == "del" and len(parts) >= 3:
                ok = await hub.delete_subdevice(parts[1], parts[2])
                print(f"delete_subdevice({parts[1]}, {parts[2]}) -> {ok}")
            elif cmd == "gw" and len(parts) >= 3:
                props = json.loads(" ".join(parts[2:]))
                ok = await hub.write_gateway_properties(parts[1], props)
                print(f"write_gateway_properties -> {ok}")
            elif cmd == "sub" and len(parts) >= 4:
                props = json.loads(" ".join(parts[3:]))
                ok = await hub.write_child_properties(parts[1], parts[2], props)
                print(f"write_child_properties -> {ok}")
            else:
                print("Unknown command:", line.strip())
        except Exception as err:
            print("Command error:", err)


async def _main() -> int:
    parser = argparse.ArgumentParser(description="Standalone Heiman Local TLS MQTT server")
    parser.add_argument("--host", default=DEFAULT_BIND_HOST, help="Bind host (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Bind port (default 1884)")
    parser.add_argument("--storage", default=str(ROOT / "data"), help="Cert & registry dir")
    parser.add_argument("--no-tls", action="store_true", help="Disable TLS (debug only)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    def _on_gw(gw: GatewayState) -> None:
        print(f"[GW]  {gw.device_id} online={gw.online} props={gw.properties}")

    def _on_sub(sub: SubDeviceState) -> None:
        print(f"[SUB] {sub.child_id} ({sub.model} / {sub.device_name}) online={sub.online} props={sub.properties}")

    def _on_raw(cid: str, topic: str, payload: bytes) -> None:
        print(f"[RAW] {cid} {topic} -> {payload.decode('utf-8', errors='replace')}")

    hub = HeimanLocalHub(
        bind_host=args.host,
        port=args.port,
        storage_dir=args.storage,
        use_tls=not args.no_tls,
        on_gateway_added=_on_gw,
        on_gateway_updated=_on_gw,
        on_subdevice_added=_on_sub,
        on_subdevice_updated=_on_sub,
        on_raw_message=_on_raw,
    )

    await hub.start()
    stop_event = asyncio.Event()
    stdin_task = asyncio.create_task(_stdin_loop(hub, stop_event))
    try:
        await stop_event.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        stdin_task.cancel()
        await hub.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
