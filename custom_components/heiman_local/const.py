"""Constants and device catalog for Heiman Local (WS2GW-R)."""

from __future__ import annotations

DOMAIN = "heiman_local"

DEFAULT_PORT = 1884
DEFAULT_BIND_HOST = "0.0.0.0"
DEFAULT_HTTP_PLACEHOLDER = "https://127.0.0.1"

CONF_BIND_HOST = "bind_host"
CONF_PORT = "port"
CONF_ADVERTISED_HOST = "advertised_host"
CONF_WIFI_SSID = "wifi_ssid"
CONF_WIFI_PASSWORD = "wifi_password"
CONF_BLE_ADDRESS = "ble_address"

# BLE GATT UUIDs (16-bit expanded to standard Bluetooth Base UUID)
BLE_LOCAL_NAME = "HM"
BLE_SERVICE_UUID = "0000ffff-0000-1000-8000-00805f9b34fb"
BLE_CHAR_WRITE_UUID = "0000ff01-0000-1000-8000-00805f9b34fb"
BLE_CHAR_INDICATE_UUID = "0000ff02-0000-1000-8000-00805f9b34fb"
BLE_CHAR_NOTIFY_UUID = "0000ff03-0000-1000-8000-00805f9b34fb"
BLE_ADV_SERVICE_DATA_PID_UUID = "00003030-0000-1000-8000-00805f9b34fb"

# Gateway Product IDs (verified from WS2GW-R firmware & Heiman Home v1.3.6 Constant$PRODUCT_ID)
GATEWAY_PRODUCT_IDS: dict[str, str] = {
    "1733421468953686016": "WS2GW-R (868 MHz)",
    "1901601085789986816": "WS2GW-R (915 MHz)",
    "1960250096146759680": "WS3GW-R (868 MHz)",
    "1960251398905970688": "WS3GW-R (915 MHz)",
    "2034958781083516928": "WS3GW-R (433 MHz)",
    "2097488122236645376": "WS3GW-R Plus (868 MHz)",
    "2001581958272577536": "WS6GW (868 MHz)",
}

# Sub-device Product ID -> (category, model_label)
# Verified from WS2GW-R firmware 0x02b174 & Heiman Home v1.3.6 Constant$PRODUCT_ID
SUBDEVICE_PRODUCT_MAP: dict[str, tuple[str, str]] = {
    # Door / Window Sensors
    "1925003173451423744": ("door", "Door Sensor (HS2DS-R)"),
    "1925003570375188480": ("door", "Door Sensor (HS2DS-R 915)"),
    "1965376700627861504": ("door", "Door Sensor (HS1DS-R 868)"),
    "1965377218767011840": ("door", "Door Sensor (HS1DS-R 915)"),
    "2110634019704168448": ("door", "Door Sensor (HS2VTD-R 868)"),
    "2110903679611723776": ("door", "Door Sensor (HS2VTD-R 915)"),
    # PIR Motion Sensors
    "1925004253962854400": ("pir", "PIR Motion Sensor (HS1MS-R)"),
    "1925004411995840512": ("pir", "PIR Motion Sensor (HS1MS-R 915)"),
    # Smoke & Smoke+CO Alarms
    "1734821218500292608": ("smoke", "Smoke Alarm"),
    "1901600411274600448": ("smoke", "Smoke Alarm (S1-R)"),
    "2029440661815095296": ("smoke", "Smoke Alarm (S1-R 433)"),
    "2036989410490941440": ("smoke", "Smoke Alarm (S1-R 868)"),
    "2085336228925919232": ("smoke", "Smoke Alarm (S2-R 868)"),
    "1985526736966012928": ("smoke", "Smoke Alarm (HM2SA-MA-W 868)"),
    "1985528410954682368": ("smoke", "Smoke Alarm (HS1SA-R 868)"),
    "2029438274199154688": ("smoke", "Smoke Alarm (HM2SA-1W 433)"),
    "1981621464757325824": ("smoke", "Smoke Alarm (HM-638PHW 915)"),
    "1981624170880323584": ("smoke", "Smoke & CO Alarm (HM-638THW 915)"),
    "2062106468273979392": ("smoke", "Smoke & Heat Alarm (HM2DHW-T 868)"),
    # CO Alarms
    "1734839831990972416": ("co", "CO Alarm"),
    "1901598716138250240": ("co", "CO Alarm (C1-R)"),
    "1967757059159400448": ("co", "CO Alarm (733ESY-W 868)"),
    "1967757734438150144": ("co", "CO Alarm (735ESY-W 868)"),
    # Heat Alarms
    "1734847105526476800": ("heat", "Heat Alarm"),
    "2062094377441918976": ("heat", "Heat Alarm (HM2HW-T 868)"),
    # Water Leak Sensors
    "1925003834175938560": ("water", "Water Leak Sensor (HS2WL-R)"),
    "1925004014149328896": ("water", "Water Leak Sensor (HS2WL-R 915)"),
    # Sirens
    "1925005054206697472": ("siren", "Siren (HS2WD-W)"),
    "1925005204111122432": ("siren", "Siren (HS2WD-W 915)"),
    # Temp & Humidity Sensors
    "1925004641457823744": ("th", "Temp & Humidity Sensor (HS3HT-R)"),
    "1925004843489058816": ("th", "Temp & Humidity Sensor (HS3HT-R 915)"),
    "1965377788072476672": ("th", "Temp & Humidity Sensor (HS3HT-2R 868)"),
    "1965378125911080960": ("th", "Temp & Humidity Sensor (HS3HT-2R 915)"),
    "2062109414017564672": ("th", "Temp & Humidity Sensor (HS2HT-R 868)"),
    # Remote Controls
    "1734848075006291968": ("remote", "Remote Control"),
    "1831136861127036928": ("remote", "Remote Control (HM3RC-WT)"),
    "1985517560701276160": ("remote", "Remote Control (HM2RC-W 868)"),
    "2009433923451023360": ("remote", "Remote Control (HM1RC-W 915)"),
}

# Device categories for entity creation
CATEGORY_GATEWAY = "gateway"
CATEGORY_SMOKE = "smoke"
CATEGORY_CO = "co"
CATEGORY_HEAT = "heat"
CATEGORY_WATER = "water"
CATEGORY_DOOR = "door"
CATEGORY_PIR = "pir"
CATEGORY_TH = "th"
CATEGORY_SIREN = "siren"
CATEGORY_REMOTE = "remote"
CATEGORY_UNKNOWN = "unknown"

# Dispatcher signals
SIGNAL_GATEWAY_ADDED = f"{DOMAIN}_gateway_added"
SIGNAL_GATEWAY_UPDATED = f"{DOMAIN}_gateway_updated"
SIGNAL_SUBDEVICE_ADDED = f"{DOMAIN}_subdevice_added"
SIGNAL_SUBDEVICE_UPDATED = f"{DOMAIN}_subdevice_updated"
