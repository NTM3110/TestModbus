#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sys
import time
import re
from urllib.parse import quote
import requests

# =============== CONFIG =================
BASE_URL = "http://localhost:8888/rest"
AUTH = ("admin", "admin")

# Modbus transport
SERIAL_PORT = "/dev/pts/9"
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

def api_put(path: str, payload: dict, ok=(200, 204)):
    r = requests.put(f"{BASE_URL}{path}", json=payload, auth=AUTH, timeout=20)
    if r.status_code not in ok:
        raise RuntimeError(f"PUT {path} failed {r.status_code}: {r.text}")
    return r

def api_delete(path: str, ok=(200, 204, 404)):
    r = requests.delete(f"{BASE_URL}{path}", auth=AUTH, timeout=20)
    if r.status_code not in ok:
        raise RuntimeError(f"DELETE {path} failed {r.status_code}: {r.text}")
    return r

def write_channel_record(channel_id: str, value, flag: str = "VALID"):
    payload = {"record": {"flag": flag, "value": value}}
    api_put(f"/channels/{quote(channel_id, safe='')}", payload)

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
# -------- Global cleanup for ALL strings --------
def cleanup_all_string_devices():
    """
    Deletes ALL devices that look like strX_modbus or strX_virtual,
    regardless of how many strings the user will configure next.
    """
    existing = list_device_ids()
    pat = re.compile(r"^str\d+_(modbus|virtual)$", re.IGNORECASE)
    to_delete = sorted([d for d in existing if pat.match(d)])

    if not to_delete:
        print("Cleaning up 0 existing devices.")
        return

    print(f"Cleaning up {len(to_delete)} existing devices: {to_delete}")
    for did in to_delete:
        try:
            delete_device(did)  # server should also remove their channels
            print(f"  deleted {did}")
        except Exception as e:
            print(f"  WARN: failed to delete {did}: {e}")

# -------- Device creators --------
def create_modbus_device(device_id: str, description: str, serial_port: str, settings: str):
    payload = {
        "driver": "modbus",
        "configs": {
            "id": device_id,
            "description": description,
            "deviceAddress": serial_port,   # <-- per-string
            "settings": settings,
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
    url = f"/channels/{quote(channel_id, safe='')}"
    try:
        api_post(url, {"device": device_id, "configs": configs})
    except RuntimeError as e:
        msg = str(e)
        if "Device statement is missing" in msg or "device statement is missing" in msg:
            api_post(url, {"deviceId": device_id, "configs": configs})
        else:
            raise

def create_modbus_channel(channel_id: str, device_id: str, slave_id: int, register: int,
                          description: str, value_type: str = "INTEGER"):
    # KEEPING YOUR ORIGINAL LAYOUT (do not align anything)
    cfg = {
        "id": channel_id,
        "description": description,
        "channelAddress": f"{slave_id}:HOLDING_REGISTERS:{register}:INT16",
        "valueType": value_type,
        "samplingInterval": CHANNEL_SAMPLING_INTERVAL_MS,
        "loggingInterval": 1000,
        "loggingSettings": "sqllogger:",
        "disabled": False,
    }
    _post_channel_with_device_key(channel_id, device_id, cfg)

def create_virtual_channel(channel_id: str, device_id: str,
                           description="(calculated by demo app)", unit="%"):
    cfg = {
        "id": channel_id,
        "description": description,
        "unit": unit,
        "valueType": "DOUBLE",
        "disabled": False,
        "loggingInterval": 1000,
        "loggingSettings": "sqllogger:",
    }
    _post_channel_with_device_key(channel_id, device_id, cfg)

def create_virtual_overview_description_channel(channel_id: str, device_id: str,
                                                valueType: str, description: str,
                                                unit: str | None = None,
                                                valueTypeLength: int | None = None):
    cfg = {
        "id": channel_id,
        "description": description,
        "valueType": valueType,
        "disabled": False,
        "loggingInterval": 1000,
        "loggingSettings": "sqllogger:",
    }
    if unit:
        cfg["unit"] = unit
    if valueType.upper() == "STRING":
        cfg["valueTypeLength"] = valueTypeLength or 64  # default length

    _post_channel_with_device_key(channel_id, device_id, cfg)

# -------------------------------------------------------------

# -------- Orchestration --------
def recreate_modbus_for_string(s: int, cells: int, serial_port: str, settings: str):
    dev_id = f"str{s}_modbus"
    print(f"→ Creating Modbus device {dev_id} @ {serial_port}")
    create_modbus_device(dev_id, f"String {s} Modbus RTU", serial_port, settings)
    time.sleep(0.05)

    # Per-cell channels (YOUR ORIGINAL ORDER: R at reg 0, V at reg 1, T at reg 2)
    for c in range(1, cells + 1):
        base = f"str{s}_cell{c}"
        create_modbus_channel(f"{base}_R",  dev_id, slave_id=c, register=0,
                              description=f"Single cell voltage (R) ({base})")
        create_modbus_channel(f"{base}_V",  dev_id, slave_id=c, register=1,
                              description=f"Single cell temperature (V) ({base})")
        create_modbus_channel(f"{base}_T",  dev_id, slave_id=c, register=2,
                              description=f"Single cell internal resistance (T) ({base})")

    # Pack current (kept as before)
    create_modbus_channel(f"str{s}_total_I", dev_id, slave_id=6, register=0,
                          description=f"String {s} total current (I)")
    print(f"   Created {3*cells + 1} Modbus channels")

def recreate_virtual_for_string(s: int, cells: int,
                                string_name: str,
                                cell_brand: str,
                                cell_model: str,
                                rated_capacity_ah: float,
                                nominal_voltage: float,
                                cutoff_voltage: float,
                                float_voltage: float):
    dev_id = f"str{s}_virtual"
    print(f"→ Creating Virtual device {dev_id}")
    create_virtual_device(dev_id, f"String {s} calculated channels")
    time.sleep(0.05)

    # Overview channels
    ch_name   = f"str{s}_string_name"
    ch_count  = f"str{s}_cell_number"
    ch_brand  = f"str{s}_cell_brand"
    ch_model  = f"str{s}_cell_model"
    ch_cnom   = f"str{s}_Cnominal"
    ch_vnom  = f"str{s}_Vnominal"
    ch_vcutoff = f"str{s}_Vcutoff"
    ch_vfloat = f"str{s}_Vfloat"
    
    #Calculation channels
    ch_stringVol = f"str{s}_string_vol"
    ch_maxVoltageID = f"str{s}_max_voltage_cell_id"
    ch_minVoltageID = f"str{s}_min_voltage_cell_id"
    ch_maxTempID = f"str{s}_max_temp_cell_id"
    ch_minTempID = f"str{s}_min_temp_cell_id"
    ch_maxRstID = f"str{s}_max_rst_cell_id"
    ch_minRstID = f"str{s}_min_rst_cell_id"
    ch_maxVoltageValue = f"str{s}_max_voltage_value"
    ch_minVoltageValue = f"str{s}_min_voltage_value"
    ch_maxTempValue = f"str{s}_max_temp_value"
    ch_minTempValue = f"str{s}_min_temp_value"
    ch_maxRstValue = f"str{s}_max_rst_value"
    ch_minRstValue = f"str{s}_min_rst_value"
    ch_averageVoltage = f"str{s}_average_vol"
    ch_averageTemp = f"str{s}_average_temp"
    ch_averageRst = f"str{s}_average_rst"
    ch_stringSOC = f"str{s}_string_SOC"
    ch_stringSOH = f"str{s}_string_SOH"

    #Gia tri mo ta

    create_virtual_overview_description_channel(ch_count, device_id=dev_id,
                                                valueType="INTEGER", description="number of cells")
    create_virtual_overview_description_channel(ch_cnom, device_id=dev_id,
                                                valueType="DOUBLE", description="C nominal", unit="Ah")
    create_virtual_overview_description_channel(ch_name,  device_id=dev_id,
                                                valueType="STRING", description="String name", valueTypeLength=64)
    create_virtual_overview_description_channel(ch_brand, device_id=dev_id,
                                                valueType="STRING", description="Cell Brand", valueTypeLength=64)
    create_virtual_overview_description_channel(ch_model, device_id=dev_id,
                                                valueType="STRING", description="Cell Model", valueTypeLength=64)
    create_virtual_overview_description_channel(ch_vnom, device_id=dev_id,
                                                valueType="DOUBLE", description="V nominal", unit="V")
    create_virtual_overview_description_channel(ch_vcutoff, device_id=dev_id,
                                                valueType="DOUBLE", description="V cutoff", unit="V")
    create_virtual_overview_description_channel(ch_vfloat, device_id=dev_id,
                                                valueType="DOUBLE", description="V float", unit="V")
    #Gia tri tinh toan
    create_virtual_overview_description_channel(ch_stringVol, device_id=dev_id,
                                                valueType="DOUBLE", description="String Voltage", unit="V")
    create_virtual_overview_description_channel(ch_maxVoltageID, device_id=dev_id,
                                                valueType="INTEGER", description="Max Voltage Cell ID")
    create_virtual_overview_description_channel(ch_minVoltageID, device_id=dev_id,
                                                valueType="INTEGER", description="Min Voltage Cell ID")
    create_virtual_overview_description_channel(ch_maxTempID, device_id=dev_id,
                                                valueType="INTEGER", description="Max Temperature Cell ID")
    create_virtual_overview_description_channel(ch_minTempID, device_id=dev_id,
                                                valueType="INTEGER", description="Min Temperature Cell ID")
    create_virtual_overview_description_channel(ch_maxRstID, device_id=dev_id,
                                                valueType="INTEGER", description="Max Internal Resistance Cell ID")
    create_virtual_overview_description_channel(ch_minRstID, device_id=dev_id,
                                                valueType="INTEGER", description="Min Internal Resistance Cell ID")
    create_virtual_overview_description_channel(ch_averageVoltage, device_id=dev_id,
                                                valueType="DOUBLE", description="Average Cell Voltage", unit="V")
    create_virtual_overview_description_channel(ch_averageTemp, device_id=dev_id,
                                                valueType="DOUBLE", description="Average Cell Temperature", unit="C")
    create_virtual_overview_description_channel(ch_averageRst, device_id=dev_id,
                                                valueType="DOUBLE", description="Average Cell Internal Resistance", unit="miliOhm")
    create_virtual_overview_description_channel(ch_maxVoltageValue, device_id=dev_id,
                                                valueType="DOUBLE", description="Max Cell Voltage", unit="V")
    create_virtual_overview_description_channel(ch_minVoltageValue, device_id=dev_id,
                                                valueType="DOUBLE", description="Min Cell Voltage", unit="V")
    create_virtual_overview_description_channel(ch_maxTempValue, device_id=dev_id,
                                                valueType="DOUBLE", description="Max Cell Temperature", unit="C")
    create_virtual_overview_description_channel(ch_minTempValue, device_id=dev_id,
                                                valueType="DOUBLE", description="Min Cell Temperature", unit="C")
    create_virtual_overview_description_channel(ch_maxRstValue, device_id=dev_id,
                                                valueType="DOUBLE", description="Max Cell Internal Resistance", unit="miliOhm")
    create_virtual_overview_description_channel(ch_minRstValue, device_id=dev_id,
                                                valueType="DOUBLE", description="Min Cell Internal Resistance", unit="miliOhm")
    create_virtual_overview_description_channel(ch_averageVoltage, device_id=dev_id,
                                                valueType="DOUBLE", description="Average Cell Voltage", unit="V")
    create_virtual_overview_description_channel(ch_averageTemp, device_id=dev_id,
                                                valueType="DOUBLE", description="Average Cell Temperature", unit="C")
    create_virtual_overview_description_channel(ch_averageRst, device_id=dev_id,
                                                valueType="DOUBLE", description="Average Cell Internal Resistance", unit="miliOhm") 
    create_virtual_overview_description_channel(ch_stringSOC, device_id=dev_id,
                                                valueType="DOUBLE", description="String State of Charge", unit="%")
    create_virtual_overview_description_channel(ch_stringSOH, device_id=dev_id,
                                                valueType="DOUBLE", description="String State of Health", unit="%")
    

    # Write values exactly like your Postman example
    write_channel_record(ch_name,   string_name)        # STRING
    write_channel_record(ch_count,  int(cells))         # INTEGER
    write_channel_record(ch_brand,  cell_brand)         # STRING
    write_channel_record(ch_model,  cell_model)         # STRING
    write_channel_record(ch_cnom,   float(rated_capacity_ah))  # DOUBLE
    write_channel_record(ch_vnom,   float(nominal_voltage))     # DOUBLE
    write_channel_record(ch_vcutoff, float(cutoff_voltage))      # DOUBLE
    write_channel_record(ch_vfloat, float(float_voltage))       # DOUBLE


    # Also create SOC/SOH channels per cell (no initial values needed)
    created = 0
    for c in range(1, cells + 1):
        base = f"str{s}_cell{c}"
        create_virtual_channel(f"{base}_SOC", device_id=dev_id, description="State of Charge", unit="%")
        create_virtual_channel(f"{base}_SOH", device_id=dev_id, description="State of Health", unit="%")
        created += 2
    print(f"   Created {created} virtual channels (SOC/SOH) and wrote overview values")

# -------------------------------

def main():
    # ---- Global cleanup occurs BEFORE we ask the user anything ----
    cleanup_all_string_devices()

    try:
        strings = int(input("How many strings? "))
    except Exception:
        print("Please enter an integer.", file=sys.stderr)
        sys.exit(1)

    # Recreate per string with individual metadata
    for s in range(1, strings + 1):
        print(f"\n--- Configure String {s} ---")
        try:
            cells = int(input("  Cell number for this string: ").strip())
        except Exception:
            print("  Invalid number, aborting.", file=sys.stderr); sys.exit(2)

        serial_port = input(f"  Serial port for this string [{SERIAL_PORT}]: ").strip() or SERIAL_PORT
        string_name = input("  String name: ").strip() or f"String {s}"
        cell_brand  = input("  Cell brand: ").strip() or "Unknown"
        cell_model  = input("  Cell model: ").strip() or "Unknown"
        try:
            c_nom = float(input("  Cell rated capacity (Ah): ").strip())
        except Exception:
            print("  Invalid capacity, aborting.", file=sys.stderr); sys.exit(3)
        v_nom = float(input("  Cell nominal voltage (V): ").strip())
        v_cutoff = float(input("  Cell cutoff voltage (V): ").strip())
        v_float  = float(input("  Cell float voltage (V): ").strip())

        recreate_modbus_for_string(s, cells, serial_port, SETTINGS) 
        recreate_virtual_for_string(s, cells, string_name, cell_brand, cell_model, c_nom, v_nom, v_cutoff, v_float)

    print("\nAll done ✅")

if __name__ == "__main__":
    main()
