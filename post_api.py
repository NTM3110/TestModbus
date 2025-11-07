#!/usr/bin/env python3
import requests
from urllib.parse import quote

BASE_URL = "http://localhost:8888/rest"
AUTH = ("admin", "admin")

SERIAL_PORT = "/dev/pts/5"
SETTINGS = "RTU:SERIAL_ENCODING_RTU:9600:DATABITS_8:PARITY_NONE:STOPBITS_1:ECHO_FALSE:FLOWCONTROL_NONE:FLOWCONTROL_NONE"

DEVICE_SAMPLING_TIMEOUT_MS = 500
DEVICE_RETRY_INTERVAL_MS = 500
CHANNEL_SAMPLING_INTERVAL_MS = 1000  # 1s

# -------- helpers -----------------------------------------------------------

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

# -------- creators (device first, then channels) ----------------------------

def create_device(device_id: str, description: str, device_address: str, settings: str):
    url = f"{BASE_URL}/devices/{quote(device_id, safe='')}"
    payload = {
        "driver": "modbus",
        "configs": {
            "id": device_id,
            "description": description,
            "deviceAddress": device_address,
            "settings": settings,
            "samplingTimeout": DEVICE_SAMPLING_TIMEOUT_MS,
            "connectRetryInterval": DEVICE_RETRY_INTERVAL_MS,
            "disabled": False
        }
    }
    r = requests.post(url, json=payload, auth=AUTH, timeout=20)
    if r.status_code not in (200, 201, 204):
        raise RuntimeError(f"Create device {device_id} failed: {r.status_code} {r.text}")

def create_channel(channel_id: str, device_id: str, slave_id: int, register: int,
                   description: str, value_type: str = "INTEGER"):
    """
    channelAddress format (plural): {slave}:HOLDING_REGISTERS:{register}:INT16
    """
    url = f"{BASE_URL}/channels/{quote(channel_id, safe='')}"
    payload = {
        "device": device_id,
        "configs": {
            "id": channel_id,
            "description": description,
            "channelAddress": f"{slave_id}:HOLDING_REGISTERS:{register}:INT16",
            "valueType": value_type,
            "samplingInterval": CHANNEL_SAMPLING_INTERVAL_MS,
            "disabled": False
        }
    }
    r = requests.post(url, json=payload, auth=AUTH, timeout=20)
    if r.status_code not in (200, 201, 204):
        raise RuntimeError(f"Create channel {channel_id} failed: {r.status_code} {r.text}")

# -------- main --------------------------------------------------------------

def main():
    strings = int(input("How many strings? "))
    cells = int(input("How many cells per string? "))

    print("Listing existing devices…")
    raw = list_devices()
    all_ids = _normalize_device_ids(raw)
    print("Found:", all_ids)

    # Delete only str{n} devices we’ll recreate
    to_delete = [d for d in all_ids if d.startswith("str") and d[3:].isdigit() or d.startswith(tuple(f"str{s}" for s in range(1, strings+1)))]
    # Make unique and safe
    to_delete = sorted({d for d in to_delete if any(d == f"str{s}" for s in range(1, strings + 1))})

    for dev_id in to_delete:
        try:
            print(f"Deleting {dev_id}…")
            delete_device(dev_id)
        except Exception as e:
            print(f"  WARN: failed to delete {dev_id}: {e}")

    print(f"Creating {strings} string device(s) with {cells} cells each…")

    for s in range(1, strings + 1):
        dev_id = f"str{s}"
        desc = f"String {s} Modbus RTU"

        # 1) device
        create_device(dev_id, desc, SERIAL_PORT, SETTINGS)
        print(f"  Created device {dev_id}")

        # 2) per-cell channels (R & V): slave_id == cell index
        for c in range(1, cells + 1):
            base = f"str{s}_cell{c}"
            create_channel(
                channel_id=f"{base}_V",
                device_id=dev_id,
                slave_id=c,
                register=0,
                description=f"Single cell voltage (V) ({base})"
            )
            create_channel(
                channel_id=f"{base}_T",
                device_id=dev_id,
                slave_id=c,
                register=1,
                description=f"Single cell temperature (T) ({base})"
            )
            create_channel(
                channel_id=f"{base}_R",
                device_id=dev_id,
                slave_id=c,
                register=1,
                description=f"Single cell internal resistance (R) ({base})"
            )
        print(f"    + channels for {cells} cells on {dev_id}")

        # 3) total current channel: slave_id = cells + 1, register = 3
        create_channel(
            channel_id=f"str{s}_total_I",
            device_id=dev_id,
            slave_id=cells + 1,
            register=3,
            description=f"String {s} total current (I)"
        )
        print(f"    + channel str{s}_total_I")

    print("Done.")

if __name__ == "__main__":
    main()
