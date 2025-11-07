#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sys
import time
from urllib.parse import quote
import requests

# =============== CONFIG =================
BASE_URL = "http://localhost:8888/rest"
AUTH = ("admin", "admin")

# Modbus transport
SERIAL_PORT = "/dev/pts/4"
SETTINGS = "RTU:SERIAL_ENCODING_RTU:9600:DATABITS_8:PARITY_NONE:STOPBITS_1:ECHO_FALSE:FLOWCONTROL_NONE:FLOWCONTROL_NONE"

DEVICE_SAMPLING_TIMEOUT_MS = 500
DEVICE_RETRY_INTERVAL_MS = 500
CHANNEL_SAMPLING_INTERVAL_MS = 1000  # 1 s
# =======================================

# -------- HTTP helpers --------
def api_get(path: str):
    r = requests.get(f"{BASE_URL}{path}", auth=AUTH, timeout=15)
    r.raise_for_status()
    return r.json()

def api_post(path: str, payload: dict, ok=(200, 201, 204, 409)):
    r = requests.post(f"{BASE_URL}{path}", json=payload, auth=AUTH, timeout=20)
    if r.status_code not in ok:
        raise RuntimeError(f"POST {path} failed {r.status_code}: {r.text}")
    return r

def api_delete(path: str, ok=(200, 204, 404)):
    r = requests.delete(f"{BASE_URL}{path}", auth=AUTH, timeout=20)
    if r.status_code not in ok:
        raise RuntimeError(f"DELETE {path} failed {r.status_code}: {r.text}")
    return r
# ------------------------------

# -------- Inventory --------
def list_device_ids():
    data = api_get("/devices")
    items = data.get("devices", data) if isinstance(data, dict) else data
    ids = []
    for it in items or []:
        if isinstance(it, dict):
            cid = it.get("id") or it.get("deviceId")
            if cid:
                ids.append(str(cid))
        elif isinstance(it, str):
            ids.append(it)
    return ids

def delete_device(device_id: str):
    api_delete(f"/devices/{quote(device_id, safe='')}")
# ---------------------------

# -------- Device creators --------
def create_modbus_device(device_id: str, description: str):
    payload = {
        "driver": "modbus",
        "configs": {
            "id": device_id,
            "description": description,
            "deviceAddress": SERIAL_PORT,
            "settings": SETTINGS,
            "samplingTimeout": DEVICE_SAMPLING_TIMEOUT_MS,
            "connectRetryInterval": DEVICE_RETRY_INTERVAL_MS,
            "disabled": False,
        },
    }
    api_post(f"/devices/{quote(device_id, safe='')}", payload)

def create_virtual_device(device_id: str, description: str):
    payload = {
        "driver": "virtual",
        "configs": {
            "id": device_id,
            "description": description,
            "disabled": False,
        },
    }
    api_post(f"/devices/{quote(device_id, safe='')}", payload)
# ---------------------------------

# -------- Channel creators (with compatibility retry) --------
def _post_channel_with_device_key(channel_id: str, device_id: str, configs: dict):
    """
    POST /channels/{id} with 'device' key; if server says 'Device statement is missing',
    retry once with 'deviceId'.
    """
    url = f"/channels/{quote(channel_id, safe='')}"
    try:
        api_post(url, {"device": device_id, "configs": configs})
    except RuntimeError as e:
        msg = str(e)
        if "Device statement is missing" in msg or "device statement is missing" in msg:
            # retry with deviceId for odd server builds
            api_post(url, {"deviceId": device_id, "configs": configs})
        else:
            raise

def create_modbus_channel(channel_id: str, device_id: str, slave_id: int, register: int,
                          description: str, value_type: str = "INTEGER"):
    """
    Your original working shape: top-level 'device', nested 'configs'.
    """
    cfg = {
        "id": channel_id,
        "description": description,
        "channelAddress": f"{slave_id}:HOLDING_REGISTERS:{register}:INT16",
        "valueType": value_type,
        "samplingInterval": CHANNEL_SAMPLING_INTERVAL_MS,
        "disabled": False,
    }
    _post_channel_with_device_key(channel_id, device_id, cfg)

def create_virtual_channel(channel_id: str, device_id: str,
                           description="(calculated by demo app)", unit="%"):
    """
    Minimal, sticky fields for virtual + address stub to satisfy serializers.
    No PUTs, no device-scoped URL.
    """
    cfg = {
        "id": channel_id,
        "description": description,
        "unit": unit,
        "valueType": "DOUBLE",
        "disabled": False,
        "loggingInterval": 1000,
        "loggingSettings": "sqllogger:",  # helps some builds persist metadata
        # (optional) you can add sampling/logging later via separate endpoints if needed
    }
    _post_channel_with_device_key(channel_id, device_id, cfg)

def create_virtual_overview_description_channel(channel_id: str, device_id: str,
                           valueType: str, description:str, unit:str):
    """
    Minimal, sticky fields for virtual + address stub to satisfy serializers.
    No PUTs, no device-scoped URL.
    """
    cfg = {
        "id": channel_id,
        "description": description,
        "unit": unit,
        "valueType": valueType,
        "disabled": False,  # helps some builds persist metadata
        # (optional) you can add sampling/logging later via separate endpoints if needed
    }
    _post_channel_with_device_key(channel_id, device_id, cfg)
# -------------------------------------------------------------

# -------- Orchestration --------
def recreate_modbus_for_string(s: int, cells: int):
    dev_id = f"str{s}_modbus"
    print(f"→ Creating Modbus device {dev_id}")
    create_modbus_device(dev_id, f"String {s} Modbus RTU")

    # Some servers need a moment before the first channel POST
    time.sleep(0.05)

    # Per-cell channels
    for c in range(1, cells + 1):
        base = f"str{s}_cell{c}"
        create_modbus_channel(f"{base}_R",  dev_id, slave_id=c,     register=0,
                              description=f"Single cell voltage (R) ({base})")
        create_modbus_channel(f"{base}_V",  dev_id, slave_id=c,     register=1,
                              description=f"Single cell temperature (V) ({base})")
        # Use register 2 for R so it doesn't overlap with T
        create_modbus_channel(f"{base}_T",  dev_id, slave_id=c,     register=2,
                              description=f"Single cell internal resistance (T) ({base})")

    # Pack current on slave = cells+1, reg=3
    create_modbus_channel(f"str{s}_total_I", dev_id, slave_id=cells + 1, register=0,
                          description=f"String {s} total current (I)")
    print(f"   Created {3*cells + 1} Modbus channels")

def recreate_virtual_for_string(s: int, cells: int):
    dev_id = f"str{s}_virtual"
    print(f"→ Creating Virtual device {dev_id}")
    create_virtual_device(dev_id, f"String {s} calculated channels")
    time.sleep(0.05)  # tiny settle time

    create_virtual_overview_description_channel(f"str{s}_cell_number",device_id=dev_id, valueType="INTEGER", description="number of cells")
    create_virtual_overview_description_channel(f"str{s}_Cnominal",device_id=dev_id, valueType="DOUBLE", description="C nominal", unit="Ah")
    create_virtual_overview_description_channel(f"str{s}_string_name",device_id=dev_id, valueType="STRING", description="String name")
    create_virtual_overview_description_channel(f"str{s}_cell_model",device_id=dev_id, valueType="STRING", description="Cell Model")

    
    created = 0
    for c in range(1, cells + 1):
        base = f"str{s}_cell{c}"
        create_virtual_channel(f"{base}_SOC", device_id=dev_id)
        create_virtual_channel(f"{base}_SOH", device_id=dev_id)
        created += 2
    print(f"   Created {created} virtual channels (SOC/SOH) and Cnominal")
# -------------------------------

def main():
    try:
        strings = int(input("How many strings? "))
        cells   = int(input("How many cells per string? "))
    except Exception:
        print("Please enter integer values for strings and cells.", file=sys.stderr)
        sys.exit(1)

    # Clean up any existing str*_modbus / str*_virtual for these strings
    existing = set(list_device_ids())
    to_delete = sorted(
        did for s in range(1, strings + 1)
        for did in (f"str{s}_modbus", f"str{s}_virtual")
        if did in existing
    )
    if to_delete:
        print(f"Cleaning up {len(to_delete)} existing devices: {to_delete}")
        for did in to_delete:
            try:
                delete_device(did)  # also removes their channels
                print(f"  deleted {did}")
            except Exception as e:
                print(f"  WARN: failed to delete {did}: {e}")

    # Recreate
    for s in range(1, strings + 1):
        recreate_modbus_for_string(s, cells)
        recreate_virtual_for_string(s, cells)

    print("\nAll done ✅")

if __name__ == "__main__":
    main()
