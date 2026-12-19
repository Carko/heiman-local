#!/usr/bin/env python3
"""Standalone CLI to scan & BLE-provision a Heiman WS2GW-R gateway.

Usage:
  python tools/ble_provision.py --scan
  python tools/ble_provision.py --mqtt-host 10.1.19.138 --ssid "MyWiFi" --password "secret"
  python tools/ble_provision.py --revert-cloud --ssid "MyWiFi" --password "secret"
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_components"))

from heiman_local.ble import provision_gateway, scan_gateways  # noqa: E402
from heiman_local.const import DEFAULT_HTTP_PLACEHOLDER  # noqa: E402


async def _main() -> int:
    parser = argparse.ArgumentParser(
        description="Scan and BLE-provision a Heiman WS2GW-R gateway for local MQTT."
    )
    parser.add_argument("--scan", action="store_true", help="Only scan for 'HM' gateways")
    parser.add_argument(
        "--dump-all",
        action="store_true",
        help="Print every BLE device seen during --scan (debug)",
    )
    parser.add_argument("--address", help="Specific BLE address (optional)")
    parser.add_argument("--product-id", help="Override Product ID (normally auto-read from BLE adv)")
    parser.add_argument("--mac", help="Override 12-char hex MAC (normally auto-read from scan rsp)")
    parser.add_argument("--mqtt-host", help="Local MQTT server IP or hostname (port 1884)")
    parser.add_argument(
        "--http-host",
        default=DEFAULT_HTTP_PLACEHOLDER,
        help=f"HTTP server placeholder (default: {DEFAULT_HTTP_PLACEHOLDER})",
    )
    parser.add_argument(
        "--revert-cloud",
        action="store_true",
        help="Revert gateway back to Heiman cloud (spmqtt.heiman.cn / https://spapi.heiman.cn)",
    )
    parser.add_argument("--ssid", help="2.4 GHz Wi-Fi SSID")
    parser.add_argument("--password", default="", help="Wi-Fi password")
    parser.add_argument("--timeout", type=float, default=8.0, help="BLE scan timeout (s)")
    parser.add_argument("--no-wait", action="store_true", help="Do not wait for netstatus connected")
    parser.add_argument("-v", "--verbose", action="store_true", help="Verbose logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if args.revert_cloud:
        args.mqtt_host = "spmqtt.heiman.cn:1884"
        args.http_host = "https://spapi.heiman.cn"

    if args.scan:
        print(f"Scanning {args.timeout:.0f}s for advertising Heiman gateways ('HM')...")
        gateways = await scan_gateways(timeout=args.timeout, dump_all=args.dump_all)
        if not gateways:
            print("No Heiman gateways found. Make sure the gateway is in pairing mode.")
            return 1
        for gw in gateways:
            print(
                f"  address={gw.address}  product_id={gw.product_id}  "
                f"mac={gw.mac_hex}  rssi={gw.rssi}"
            )
        return 0

    if not args.mqtt_host or not args.ssid:
        parser.error("Provide --mqtt-host (or --revert-cloud) and --ssid (or use --scan)")

    address = args.address
    product_id = args.product_id
    mac_hex = args.mac

    if not (address and product_id and mac_hex):
        print(f"Scanning {args.timeout:.0f}s for Heiman gateway ('HM')...")
        gateways = await scan_gateways(timeout=args.timeout)
        if address:
            gateways = [g for g in gateways if g.address.lower() == address.lower()]
        if not gateways:
            print("No matching Heiman gateway found in BLE pairing mode.")
            return 1
        gw = gateways[0]
        address = address or gw.address
        product_id = product_id or gw.product_id
        mac_hex = mac_hex or gw.mac_hex
        print(f"Found gateway: address={address} product_id={product_id} mac={mac_hex}")

    print(
        f"Provisioning {address}: mqtt={args.mqtt_host}:1884 http={args.http_host} ssid={args.ssid!r}"
    )
    res = await provision_gateway(
        ble_device_or_address=address,
        product_id=product_id,
        mac_hex=mac_hex,
        mqtt_host=args.mqtt_host,
        http_host=args.http_host,
        wifi_ssid=args.ssid,
        wifi_password=args.password,
        wait_for_connected=not args.no_wait,
    )
    print("Provisioning result:", res)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
