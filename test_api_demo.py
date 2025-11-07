import requests
from urllib.parse import quote

BASE = "http://localhost:8888/rest"
AUTH = ("admin", "admin")

def create_device(device_id, port, settings, desc):
    url = f"{BASE}/devices/{quote(device_id, safe='')}"
    payload = {
        "driver": "modbus",
        "configs": {
            "id": device_id,
            "deviceAddress": port,
            "settings": settings,
            "samplingTimeout": 500,
            "connectRetryInterval": 500,
            "disabled": False,
            "description": desc
        }
    }
    r = requests.post(url, json=payload, auth=AUTH, timeout=15)
    if r.status_code not in (200, 201, 204):
        raise RuntimeError(f"device {device_id}: {r.status_code} {r.text}")

def create_channel(channel_id, device_id, slave_id, register, desc, sampling_ms=1000):
    url = f"{BASE}/channels/{quote(channel_id, safe='')}"
    payload = {
        "device": device_id,
        "configs": {
            "id": channel_id,
            "description": desc,
            "channelAddress": f"{slave_id}:HOLDING_REGISTER:{register}:INT16",
            "valueType": "INTEGER",
            "samplingInterval": sampling_ms,
            "disabled": False
        }
    }
    r = requests.post(url, json=payload, auth=AUTH, timeout=15)
    if r.status_code not in (200, 201, 204):
        raise RuntimeError(f"channel {channel_id}: {r.status_code} {r.text}")

# example for str1_cell1
settings = "RTU:SERIAL_ENCODING_RTU:9600:DATABITS_8:PARITY_NONE:STOPBITS_1:ECHO_FALSE:FLOWCONTROL_NONE:FLOWCONTROL_NONE"
create_device("str1_cell1", "/dev/pts/5", settings, "String 1 Cell 1 Modbus RTU")
create_channel("str1_cell1_R", "str1_cell1", slave_id=1, register=1, desc="Single cell voltage (str1_cell1)")
create_channel("str1_cell1_V", "str1_cell1", slave_id=1, register=2, desc="Single cell voltage (str1_cell1)")
