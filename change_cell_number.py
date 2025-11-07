#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import sys
from urllib.parse import quote
import requests

# ======= CONFIG =======
BASE_URL = "http://localhost:8888/rest"
AUTH = ("admin", "admin")
CHANNEL_SAMPLING_INTERVAL_MS = 1000  # 1s
# ======================

# ---------- HTTP ----------
def api_get(path: str):
    r = requests.get(f"{BASE_URL}{path}", auth=AUTH, timeout=20)
    r.raise_for_status()
    return r.json()

def api_post(path: str, payload: dict, ok=(200, 201, 204, 409)):
    r = requests.post(f"{BASE_URL}{path}", json=payload, auth=AUTH, timeout=30)
    if r.status_code not in ok:
        raise RuntimeError(f"POST {path} failed {r.status_code}: {r.text}")
    return r

def api_put(path: str, payload: dict, ok=(200, 204)):
    r = requests.put(f"{BASE_URL}{path}", json=payload, auth=AUTH, timeout=30)
    if r.status_code not in ok:
        raise RuntimeError(f"PUT {path} failed {r.status_code}: {r.text}")
    return r

def api_delete(path: str, ok=(200, 204, 404)):
    r = requests.delete(f"{BASE_URL}{path}", auth=AUTH, timeout=30)
    if r.status_code not in ok:
        raise RuntimeError(f"DELETE {path} failed {r.status_code}: {r.text}")
    return r

# ---------- helpers ----------
def list_channel_ids() -> list[str]:
    data = api_get("/channels")
    items = data.get("records", data) if isinstance(data, dict) else data
    out = []
    for it in items or []:
        if isinstance(it, dict):
            cid = it.get("id") or it.get("channelId")
            if cid: out.append(str(cid))
        elif isinstance(it, str):
            out.append(it)
    return out

def read_value_or_none(channel_id: str):
    try:
        data = api_get(f"/channels/{quote(channel_id, safe='')}")
    except Exception:
        return None
    obj = data.get("record", data) if isinstance(data, dict) else {}
    return obj.get("value")

def write_record(channel_id: str, value, flag="VALID"):
    api_put(f"/channels/{quote(channel_id, safe='')}", {"record": {"flag": flag, "value": value}})

def delete_all_channels_for_string(s: int):
    prefix = f"str{s}_"
    ids = list_channel_ids()
    print(f"  Found {len(ids)} total channels.")
    for id in ids:
        print(f"Id:    {id}")
    to_del = [cid for cid in ids if cid.startswith(prefix)]
    if not to_del:
        print(f"  No channels to delete for {prefix}")
        return
    print(f"  Deleting {len(to_del)} channels for {prefix}")
    for cid in to_del:
        api_delete(f"/channels/{quote(cid, safe='')}")
    print("  Delete done.")

def _post_channel_with_device_key(channel_id: str, device_id: str, cfg: dict):
    url = f"/channels/{quote(channel_id, safe='')}"
    try:
        api_post(url, {"device": device_id, "configs": cfg})
    except RuntimeError as e:
        msg = str(e)
        if "Device statement is missing" in msg or "device statement is missing" in msg:
            api_post(url, {"deviceId": device_id, "configs": cfg})
        else:
            raise

def create_modbus_channel(s: int, ch_id: str, slave: int, reg: int, desc: str):
    dev = f"str{s}_modbus"
    cfg = {
        "id": ch_id,
        "description": desc,
        "channelAddress": f"{slave}:HOLDING_REGISTERS:{reg}:INT16",
        "valueType": "INTEGER",
        "samplingInterval": CHANNEL_SAMPLING_INTERVAL_MS,
        "disabled": False,
    }
    _post_channel_with_device_key(ch_id, dev, cfg)

def create_virtual_channel(s: int, ch_id: str, desc: str, valueType: str,
                           unit: str | None = None, valueTypeLength: int | None = None,
                           with_logging: bool = True):
    dev = f"str{s}_virtual"
    cfg = {
        "id": ch_id,
        "description": desc,
        "valueType": valueType,
        "disabled": False,
    }
    if unit:
        cfg["unit"] = unit
    if valueType.upper() == "STRING":
        cfg["valueTypeLength"] = valueTypeLength or 64  # REQUIRED for STRING
    if with_logging and valueType.upper() in ("DOUBLE", "FLOAT", "INTEGER", "LONG"):
        cfg["loggingInterval"] = 1000
        cfg["loggingSettings"] = "sqllogger:"
    _post_channel_with_device_key(ch_id, dev, cfg)

# ---------- recreate ----------
def recreate_for_string(s: int, cells: int,
                        string_name: str | None,
                        cell_model: str | None,
                        c_nominal: float | None):
    """
    Deletes ALL str{s}_* channels, then recreates full structure and writes overview values.
    """
    print(f"\nstr{s}: wipe & recreate to {cells} cells")

    # Preserve old overview values if not provided
    if string_name is None:
        string_name = read_value_or_none(f"str{s}_string_name") or f"String {s}"
    if cell_model is None:
        cell_model = read_value_or_none(f"str{s}_cell_model") or "Unknown"
    if c_nominal is None:
        try:
            c_nominal = float(read_value_or_none(f"str{s}_Cnominal"))
        except (TypeError, ValueError):
            c_nominal = 100.0  # sensible default

    # 1) Delete everything under str{s}_
    delete_all_channels_for_string(s)

    # 2) Overview channels
    create_virtual_channel(s, f"str{s}_cell_number", "number of cells", valueType="INTEGER")
    create_virtual_channel(s, f"str{s}_Cnominal",    "C nominal",       valueType="DOUBLE", unit="Ah")
    create_virtual_channel(s, f"str{s}_string_name", "String name",     valueType="STRING", valueTypeLength=64, with_logging=False)
    create_virtual_channel(s, f"str{s}_cell_model",  "Cell Model",      valueType="STRING", valueTypeLength=64, with_logging=False)

    # 3) Per-cell virtual + modbus
    for c in range(1, cells + 1):
        base = f"str{s}_cell{c}"
        # virtual
        create_virtual_channel(s, f"{base}_SOC", "State of Charge", valueType="DOUBLE", unit="%")
        create_virtual_channel(s, f"{base}_SOH", "State of Health", valueType="DOUBLE", unit="%")
        # modbus (your original mapping)
        create_modbus_channel(s, f"{base}_R", slave=c, reg=0, desc=f"Single cell voltage (R) ({base})")
        create_modbus_channel(s, f"{base}_V", slave=c, reg=1, desc=f"Single cell temperature (V) ({base})")
        create_modbus_channel(s, f"{base}_T", slave=c, reg=2, desc=f"Single cell internal resistance (T) ({base})")

    # 4) String total current
    create_modbus_channel(s, f"str{s}_total_I", slave=6, reg=0, desc=f"String {s} total current (I)")

    # 5) Write overview values (including NEW cell count)
    write_record(f"str{s}_cell_number", int(cells))
    write_record(f"str{s}_Cnominal", float(c_nominal))
    write_record(f"str{s}_string_name", string_name)
    write_record(f"str{s}_cell_model", cell_model)

    print(f"  Recreated {cells} cells; overview written.")

# ---------- CLI ----------
if __name__ == "__main__":
    try:
        s = int(input("String index (e.g., 1 for str1): ").strip())
        cells = int(input("New cell number: ").strip())
    except Exception as e:
        print(f"Invalid input: {e}", file=sys.stderr); sys.exit(1)

    # Optional overrides (press Enter to reuse existing values)
    name_in = input("String name (blank = keep/existing): ").strip() or None
    model_in = input("Cell model (blank = keep/existing): ").strip() or None
    cnom_in = input("C nominal Ah (blank = keep/existing): ").strip()
    cnom_in = float(cnom_in) if cnom_in else None

    recreate_for_string(s, cells, name_in, model_in, cnom_in)
