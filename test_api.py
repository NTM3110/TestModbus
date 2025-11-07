#!/usr/bin/env python3
import requests
from urllib.parse import quote

BASE_URL = "http://localhost:8888/rest"
AUTH = ("admin", "admin")

# Defaults matching your example; change as needed
SERIAL_PORT = "/dev/pts/5"
SETTINGS = "RTU:SERIAL_ENCODING_RTU:9600:DATABITS_8:PARITY_NONE:STOPBITS_1:ECHO_FALSE:FLOWCONTROL_NONE:FLOWCONTROL_NONE"
SAMPLE_INTERVAL = "1000ms"  # keep the exact string as in your XML

# ---------- helpers ---------------------------------------------------------

def _normalize_device_ids(resp):
    if isinstance(resp, dict):
        resp = resp.get("devices", [])
    ids = []
    for item in (resp or []):
        if isinstance(item, str):
            ids.append(item)
        elif isinstance(item, dict):
            ids.append(item.get("id") or item.get("deviceId"))
    seen, out = set(), []
    for i in ids:
        s = str(i).strip() if i is not None else ""
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out

def list_devices():
    r = requests.get(f"{BASE_URL}/devices", auth=AUTH, timeout=10)
    r.raise_for_status()
    return r.json()

def delete_device(device_id: str):
    url = f"{BASE_URL}/devices/{quote(device_id, safe='')}"
    r = requests.delete(url, auth=AUTH, timeout=15)
    if r.status_code not in (200, 204):
        r.raise_for_status()

def _channel_block(channel_id: str, slave_id: int, register: int):
    """
    Build a channel dict that mirrors your XML:
      <channel id="...">
        <description>...</description>
        <channelAddress>{slave}:HOLDING_REGISTER:{register}:INT16</channelAddress>
        <valueType>INTEGER</valueType>
        <samplingInterval>1000ms</samplingInterval>
        <disabled>false</disabled>
      </channel>
    """
    return {
        "id": channel_id,
        "description": f"Single cell voltage ({channel_id.rsplit('_', 1)[0]})",
        "channelAddress": f"{slave_id}:HOLDING_REGISTERS:{register}:INT16",
        "valueType": "INTEGER",
        "samplingInterval": SAMPLE_INTERVAL,
        "disabled": False,
    }

def _device_payload(device_id: str, description: str, device_address: str, settings: str, channels: list):
    """
    Build a device JSON that matches the spirit of your XML fields.
    """
    return {
        "id": device_id,
        "description": description,
        "driver": "modbus",
        "deviceAddress": device_address,
        "settings": settings,
        "channels": channels,
        # keep parity with earlier "configs" approach if your REST expects it:
        "configs": [{
            "disabled": False,
            "id": device_id,
            "samplingTimeout": 500,
            "connectRetryInterval": 500
        }]
    }

def create_device(payload: dict):
    device_id = payload["id"]
    url = f"{BASE_URL}/devices/{quote(device_id, safe='')}"
    r = requests.post(url, json=payload, auth=AUTH, timeout=20)
    if r.status_code not in (200, 201, 204):
        try:
            detail = r.json()
        except Exception:
            detail = r.text
        raise RuntimeError(f"Create {device_id} failed: {r.status_code} {detail}")

# ---------- main ------------------------------------------------------------

def main():
    strings = int(input("How many strings? "))
    cells = int(input("How many cells per string? "))

    print("Listing existing devices…")
    raw = list_devices()
    all_ids = _normalize_device_ids(raw)
    print("Found:", all_ids)

    # Delete only devices we’re about to recreate: str{n}_cell* and str{n}_total
    target_prefixes = {f"str{s}_" for s in range(1, strings + 1)}
    to_delete = [d for d in all_ids if any(d.startswith(p) for p in target_prefixes)]

    for dev_id in to_delete:
        try:
            print(f"Deleting {dev_id}…")
            delete_device(dev_id)
        except Exception as e:
            print(f"  WARN: failed to delete {dev_id}: {e}")

    print(f"Creating devices for {strings} strings × {cells} cells…")

    for s in range(1, strings + 1):
        # Per-cell devices with two channels (R and V), slave_id == cell index
        for c in range(1, cells + 1):
            dev_id = f"str{s}_cell{c}"
            desc = f"String {s} Cell {c} Modbus RTU"
            slave_id = c
            channels = [
                _channel_block(f"{dev_id}_R", slave_id, 1),
                _channel_block(f"{dev_id}_V", slave_id, 2),
            ]
            payload = _device_payload(dev_id, desc, SERIAL_PORT, SETTINGS, channels)
            create_device(payload)
            print(f"  Created {dev_id}")

        # Per-string total device with one channel, slave_id = cells + 1
        total_id = f"str{s}_total"
        total_desc = f"String {s} Total Modbus RTU"
        total_slave = cells + 1
        total_channels = [
            _channel_block(f"{total_id}_R", total_slave, 1)
        ]
        payload_total = _device_payload(total_id, total_desc, SERIAL_PORT, SETTINGS, total_channels)
        create_device(payload_total)
        print(f"  Created {total_id}")

    print("Done.")

if __name__ == "__main__":
    main()
