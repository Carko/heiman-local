# Heiman Local (`heiman_local`)

100% local Home Assistant integration for **Heiman Sub-GHz RF Gateways** (`WS2GW-R`, `WS3GW-R`) and their paired RF safety/security sensors - **no Heiman cloud, no hardware opening, and no firmware flashing required**.

## Screenshots

| Gateway (`WS2GW-R` / Alpenluft `ISA-HUB01`) | Paired Smoke Alarm (`HM2SA-MA-W` / Alpenluft `ISA-10000`) |
|---|---|
| ![Heiman Gateway in Home Assistant](docs/gateway.png) | ![Heiman Smoke Alarm in Home Assistant](docs/smoke_alarm.png) |

## How It Works

1. **Zero-opening BLE provisioning:** In BLE pairing mode (`HM`), the gateway broadcasts its `productId` (`AD 0x16`, UUID `0x3030`) and Wi-Fi MAC (`ScanResp AD 0xFF`). `heiman_local` derives the bootstrap AES-128-CBC key (`MD5(productId + mac)`) and runs `keygen → config(http, mqtt) → link(ssid, password)` over GATT `0xFFFF` (`0xFF01` / `0xFF03`) to point the gateway's MQTT client directly at your Home Assistant host.
2. **Embedded TLSv1.2 MQTT 3.1.1 server (port `1884`):** The gateway connects to TCP port `1884` with `MBEDTLS_SSL_VERIFY_NONE`. `heiman_local` runs a lightweight embedded TLSv1.2 server with an auto-generated self-signed RSA-2048 certificate (`AES256-SHA256`) and handles the gateway's JetLinks protocol directly (`/user/bind/query`, `/time-sync`, `/topo/get`, `/sys/reset/report`, `/child/getDeviceInfo`, `/properties/report`, `/event/*`, `/add/subdevice`, `/properties/write`).
3. **100% local operation:** Block the gateway's WAN/internet access at your router (not really necessary) - everything (including pairing new RF sub-devices and wireless interconnected alarming) continues to work offline.

---

## Supported Devices

> **OEM / Rebranded Hardware:** Many brands sell rebranded Heiman Sub-GHz gateways and alarms using the exact same firmware and protocol. Confirmed working on **Alpenluft** hardware - including the **Alpenluft ISA-HUB01** gateway (rebranded `WS2GW-R`) and **Alpenluft ISA-10000** smoke alarm (rebranded `HM2SA-MA-W` 868 MHz) - and expected to work with any other white-label Heiman Sub-GHz (`WS2GW-R` / `WS3GW-R`) kit that pairs with the Heiman Home app.

### Gateways
| Model | RF Band | Product ID | Status |
|---|---|---|---|
| **WS2GW-R** (incl. **Alpenluft ISA-HUB01**) | 868 MHz | `1733421468953686016` | Verified on hardware |
| **WS2GW-R** | 915 MHz | `1901601085789986816` | Same platform/protocol |
| **WS3GW-R** | 868 MHz | `1960250096146759680` | Same FCM740D+CMT2300A firmware family |
| **WS3GW-R** | 915 MHz | `1960251398905970688` | Same FCM740D+CMT2300A firmware family |
| **WS3GW-R** | 433 MHz | `2034958781083516928` | Same FCM740D+CMT2300A firmware family |
| **WS3GW-R Plus** | 868 MHz | `2097488122236645376` | Untested (same BLE v1/JetLinks family) |
| **WS6GW** | 868 MHz | `2001581958272577536` | Untested |

**Gateway entities:** Built-in Temperature & Humidity (where equipped), Permit Join (60s) button, Stop Join button, Status Light switch, Interconnected Alarm switch.

### Paired Sub-GHz RF Sub-Devices
Sub-devices are registered and created automatically as soon as they are paired or report state:

| Category | Models | Entities |
|---|---|---|
| **Smoke / Smoke+CO / Smoke+Heat Alarms** | `S1-R` (433/868/915), `S2-R` (868), `HM2SA-MA-W` (868, incl. **Alpenluft ISA-10000**), `HS1SA-R` (868), `HM2SA-1W` (433), `HM-638PHW` (915), `HM-638THW` (915), `HM2DHW-T` (868) | Smoke, Tamper, Fault, Low Battery, Battery %, Temperature, Smoke Value, Signal Quality %, Signal Level, Status Light switch, Mute / Locate / Self Test buttons |
| **Carbon Monoxide (CO) Alarms** | `C1-R`, `733ESY-W` (868), `735ESY-W` (868) | CO Alarm, CO Concentration (ppm), Tamper, Fault, Low Battery, Battery %, Signal Quality %, Signal Level, Status Light switch, Mute / Locate / Self Test buttons |
| **Heat Alarms** | `HM2HW-T` (868), standard RF Heat Alarm | Heat Alarm, Temperature, Tamper, Fault, Low Battery, Battery %, Signal Quality %, Signal Level, Status Light switch, Mute / Locate / Self Test buttons |
| **Water Leak Sensors** | `HS2WL-R` (868/915) | Water Leak, Freezing Point Alarm, Tamper, Fault, Low Battery, Battery %, Signal Quality %, Signal Level, Buzzer switch |
| **Door / Window Sensors** | `HS1DS-R` (868/915), `HS2DS-R` (868/915), `HS2VTD-R` (868/915) | Contact, Tamper, Fault, Low Battery, Battery %, Signal Quality %, Signal Level |
| **PIR Motion Sensors** | `HS1MS-R` (868/915) | Motion, Tamper, Fault, Low Battery, Battery %, Signal Quality %, Signal Level |
| **Temperature & Humidity Sensors** | `HS2HT-R` (868), `HS3HT-R` (868/915), `HS3HT-2R` (868/915) | Temperature, Humidity, Low Battery, Battery %, Signal Quality %, Signal Level |
| **Sirens** | `HS2WD-W` (868/915) | Siren switch, Siren Alarming, Mains Power, Tamper, Fault, Low Battery, Battery %, Signal Quality %, Signal Level, Mute / Locate / Self Test buttons |
| **Remote Controls** | `HM1RC-W` (915), `HM2RC-W` (868), `HM3RC-WT` | Battery %, Low Battery, Signal Quality %, Signal Level |

---

## Important Prerequisites

### 1. Free TCP Port `1884` on Home Assistant
The gateway firmware **hardcodes TCP port `1884`** (it ignores custom ports passed during BLE config).
If you run the Home Assistant **Mosquitto broker** add-on, it binds port `1884` by default for MQTT-over-WebSockets and will cause `Errno 98: address in use`.

To free port `1884`:
1. Go to **Settings → Add-ons → Mosquitto broker → Configuration → Network**.
2. Clear/disable the **`1884/tcp` (Websockets)** host port (or move it to `1885`).
3. Click **Save** and restart the Mosquitto broker add-on.

*(Alternatively, if you need Mosquitto on `1884`, bind Heiman Local to `1885` and add a router dstnat rule redirecting the gateway's `1884 → 1885`.)*

### 2. VLAN / Firewall Note
If your gateway is on an isolated IoT VLAN (e.g. `10.2.19.x`), either:
- Enter **Home Assistant's IP on that same IoT VLAN** during BLE provisioning, **or**
- Allow TCP port **`1884`** from the gateway's IP to Home Assistant in your router firewall.

### 3. Bluetooth (for in-HA BLE Provisioning)
In-HA BLE provisioning requires either a Bluetooth adapter on the HA host or an **ESPHome Bluetooth Proxy** configured with `bluetooth_proxy: active: true`. If HA has no Bluetooth, you can run `tools/ble_provision.py` from any Windows/Linux/macOS laptop with Bluetooth instead.

---

## Installation

### Option 1: HACS / Marketplace (Custom Repository)
*(HACS is labeled **Marketplace** in newer Home Assistant releases.)*

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Carko&repository=heiman-local&category=integration)

1. Open **HACS** (or **Marketplace**) in Home Assistant.
2. Click the **`⋮`** menu (top right) → **Custom repositories**.
3. Paste `https://github.com/Carko/heiman-local`, select **Integration** as the category, and click **Add**.
4. Search for **Heiman Local** and click **Download**.
5. Restart Home Assistant.

### Option 2: Manual Installation
1. Copy `custom_components/heiman_local` into your Home Assistant `config/custom_components/heiman_local` directory.
2. Restart Home Assistant.

---

## Setup & Provisioning

First, put your gateway into **BLE pairing mode**: press and hold the reset/networking button for ~5 seconds (or factory-reset and power-cycle it so it boots unconfigured and advertises `"HM"` over BLE for 180 seconds).

### Flow A: Automatic BLE Discovery in Home Assistant (Recommended)
*Requires a Bluetooth adapter on Home Assistant or an ESPHome Bluetooth Proxy (`active: true`). You do **not** need to add the Heiman Local hub manually first.*

1. Put the gateway into BLE pairing mode within Bluetooth range of Home Assistant / your proxy.
2. Home Assistant automatically discovers **Heiman WS2GW-R** under **Settings → Devices & Services**.
3. Click **Configure**, enter your Home Assistant LAN/IoT-VLAN IP (e.g. `10.2.19.2`) and your 2.4 GHz Wi-Fi SSID & password, and submit.
4. The flow provisions the gateway over BLE **and** automatically creates and starts the **Heiman Local (:1884)** hub.
5. Once connected, the gateway LED turns **solid green** and the gateway device appears automatically under **Heiman Local**.

### Flow B: Manual Hub Setup (No HA Bluetooth / Additional Gateways)
1. Go to **Settings → Devices & Services → Add Integration**, search **Heiman Local**, and submit (default bind `0.0.0.0`, port `1884`).
2. Provision your gateway (or any additional gateways) using either:
   - **HA Options Flow:** Put the gateway in BLE pairing mode, click **Configure** on the **Heiman Local** card, pick the discovered gateway from the dropdown, and enter your HA IP + Wi-Fi credentials.
   - **Standalone CLI (from any laptop with Bluetooth):**
     ```bash
     pip install bleak cryptography
     python tools/ble_provision.py --mqtt-host <HA_IP> --ssid "<2.4GHz_SSID>" --password "<PASS>" -v
     ```

### Pairing Sub-GHz RF Sensors
1. Open the gateway device in Home Assistant and press **Permit Join (60s)**.
2. Trigger pairing on your Heiman RF sensor (typically 3 quick presses or a 5 s hold on its pair button).
3. The sensor registers automatically over MQTT and appears as a new device linked to the gateway.

---

## Reverting to Heiman Cloud

Put the gateway back into BLE pairing mode and run:
```bash
python tools/ble_provision.py --revert-cloud --ssid "<2.4GHz_SSID>" --password "<PASS>"
```
(Or factory-reset the gateway and re-add it in the official Heiman Home app.)

---

## Standalone Debugging Tools

To test or inspect raw gateway MQTT traffic from a PC without Home Assistant:
```bash
python tools/run_standalone.py --host 0.0.0.0 --port 1884 -v
```
Interactive commands: `list`, `join [gw_id] [secs]`, `stop [gw_id]`, `del <gw_id> <child_id>`, `gw <gw_id> <json>`, `sub <gw_id> <child_id> <json>`, `quit`.

Run the test suite:
```bash
python -m unittest discover -s tests -v
```
