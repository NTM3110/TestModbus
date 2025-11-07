# slave_rtu_from_csv_per_device.py — pymodbus >= 3.1.0
# Serve Modbus registers from a CSV.
# Devices 1..5: HR1=R (Ω×10000), HR2=U (V×100), HR3=T (°C×10)
# Device 6: HR1=I (A×100, **signed 16-bit two's complement**)
#
# CSV options:
#   Required: time (seconds) and I (A)
#   Per-device: R1..R5 (Ω), U1..U5 (V), T1..T5 (°C)
#   Fallbacks:  R, U, T (mirrored to all devices). If R missing, tries R0_est_ohm then R_DEFAULT.
#
# Windows port example: PORT = "COM5"
# Linux  port example: PORT = "/dev/ttyUSB0" or pseudo TTY "/dev/pts/8"

import time, threading, os, datetime
import pandas as pd
from typing import Dict, Optional, Tuple, List
from pymodbus.server import StartSerialServer
from pymodbus.datastore import (
    ModbusServerContext, ModbusDeviceContext,
    ModbusSequentialDataBlock, ModbusSparseDataBlock,
)

# ------------ CONFIG ------------
CSV_PATH = "data-2.csv"  # set your CSV path
PORT     = "/dev/ttyV3"   # e.g. "COM5" on Windows
BAUD     = 9600
LOOP_CSV = True           # loop when reaching the end
USE_TIME_COLUMN = True    # follow 'time' spacing in seconds if present
R_DEFAULT = 0.005         # Ω if no R is provided
# --------------------------------

# ---------- Scaling (register encoding) ----------
R_SCALE = 10000   # Ω -> Ω×10000 (0.005 Ω => 50)
V_SCALE = 1000     # V -> V×1000   (2.25 V => 225)
T_SCALE = 100      # °C -> °C×10  (25.0 °C => 250)
I_SCALE = 100     # A -> A×100   (−25.0 A => −2500 -> 0xF63C)

def enc_u16(val: float, scale: float) -> int:
    """Encode non-negative to unsigned 16-bit register with clamping."""
    x = int(round(val * scale))
    if x < 0: x = 0
    if x > 0xFFFF: x = 0xFFFF
    return x

def enc_s16(val: float, scale: float) -> int:
    """Encode signed value to unsigned 16-bit register using two's complement."""
    x = int(round(val * scale))
    x = ((x + (1 << 16)) % (1 << 16))  # wrap into 0..65535
    return x

# ---------- Register blocks ----------
class MirrorHR(ModbusSparseDataBlock):
    def __init__(self): super().__init__({1:0, 2:0, 3:0})
    def set3(self, r_int, v_int, t_int):
        self.values[1] = r_int
        self.values[2] = v_int
        self.values[3] = t_int

class CurrentHR(ModbusSparseDataBlock):
    def __init__(self): super().__init__({1:0})
    def setI(self, i_int): self.values[1] = i_int

# ---------- Build devices 1..6 ----------
devices, hr_blocks = {}, []
for i in range(5):
    b = MirrorHR()
    hr_blocks.append(b)
    devices[i+1] = ModbusDeviceContext(
        di=ModbusSequentialDataBlock(1, [0]*8),
        co=ModbusSequentialDataBlock(1, [0]*8),
        hr=b,
        ir=ModbusSequentialDataBlock(1, [0]*8),
    )

current_block = CurrentHR()
devices[6] = ModbusDeviceContext(
    di=ModbusSequentialDataBlock(1, [0]*8),
    co=ModbusSequentialDataBlock(1, [0]*8),
    hr=current_block,
    ir=ModbusSequentialDataBlock(1, [0]*8),
)

context = ModbusServerContext(devices=devices, single=False)

# ---------- CSV loader ----------
def load_csv(path: str):
    if not os.path.exists(path):
        raise FileNotFoundError(f"CSV not found: {path}")
    df = pd.read_csv(path)

    # normalize columns (lower map)
    cols = {c.lower(): c for c in df.columns}

    def get(name: str):
        return df[cols[name]].astype(float).to_numpy() if name in cols else None

    # time and current (required)
    t = get("time")
    I = get("i")
    if I is None:
        raise ValueError("CSV must contain 'I' (current, A).")
    # per-device sets (preferred)
    Rdev, Udev, Tdev = {}, {}, {}
    for d in range(1, 6):
        r = get(f"r{d}")
        u = get(f"u{d}")
        tdev = get(f"t{d}")
        if r is not None and u is not None and tdev is not None:
            Rdev[d], Udev[d], Tdev[d] = r, u, tdev

    # fallbacks: single columns mirrored
    if len(Rdev) < 5 or len(Udev) < 5 or len(Tdev) < 5:
        # single-value fallbacks
        R_single = get("r") or get("r_ohm") or get("r0_est_ohm")
        U_single = get("u") or get("voltage") or get("u_v")
        T_single = get("t") or get("t_c") or get("temperature") or get("temp")
        if U_single is None or T_single is None:
            raise ValueError("CSV must have U and T columns or per-device U1..U5 and T1..T5.")
        if R_single is None:
            # use default R if needed
            R_single = pd.Series([R_DEFAULT]*len(U_single), dtype=float).to_numpy()

        n = min(len(I), len(U_single), len(T_single), len(R_single))
        # mirror to all five devices
        for d in range(1, 6):
            Rdev.setdefault(d, R_single[:n])
            Udev.setdefault(d, U_single[:n])
            Tdev.setdefault(d, T_single[:n])

        if t is not None:
            t = t[:n]
        I = I[:n]
    else:
        # all per-device provided -> align to min length across arrays
        n = len(I)
        for d in range(1, 6):
            n = min(n, len(Rdev[d]), len(Udev[d]), len(Tdev[d]))
        I = I[:n]
        if t is not None:
            t = t[:n]
        for d in range(1, 6):
            Rdev[d] = Rdev[d][:n]
            Udev[d] = Udev[d][:n]
            Tdev[d] = Tdev[d][:n]

    return t, I, Rdev, Udev, Tdev

t_arr, I_arr, Rdev, Udev, Tdev = load_csv(CSV_PATH)

# ---------- Tick thread ----------
def tick_from_csv():
    idx = 0
    n = len(I_arr)
    last_wall = time.time()
    last_t = float(t_arr[0]) if (USE_TIME_COLUMN and t_arr is not None) else 0.0

    while True:
        # encode and push current (signed)
        i_int = enc_s16(float(I_arr[idx]), I_SCALE)
        current_block.setI(i_int)

        # encode and push per device
        for d, b in enumerate(hr_blocks, start=1):
            r_int = enc_u16(float(Rdev[d][idx]), R_SCALE)
            v_int = enc_u16(float(Udev[d][idx]), V_SCALE)
            t_int = enc_u16(float(Tdev[d][idx]), T_SCALE)
            b.set3(r_int, v_int, t_int)

        # pacing
        if USE_TIME_COLUMN and t_arr is not None:
            if idx + 1 < n:
                next_t = float(t_arr[idx + 1])
                dt = max(0.0, next_t - last_t)
            else:
                dt = 1.0
            now = time.time()
            to_sleep = max(0.0, (last_wall + dt) - now)
            time.sleep(to_sleep)
            last_wall = time.time()
            last_t += dt
        else:
            time.sleep(1.0)

        idx += 1
        if idx >= n:
            if LOOP_CSV:
                idx = 0
                if USE_TIME_COLUMN and t_arr is not None:
                    last_t = float(t_arr[0])
                    last_wall = time.time()
            else:
                break

# ---------- Optional console logger ----------
def console_logger(sample_every=1.0):
    print("YYYYMMDD,hhmmss,unix,dev, R(ohm), U(V), T(C), I(A)", flush=True)
    while True:
        now = datetime.datetime.now()
        # print device 1 as example
        dev = 1
        # WARNING: this prints from source arrays, not the register (same values though)
        print(f"{now:%Y%m%d},{now:%H%M%S},{int(now.timestamp())},{dev},"
              f"{Rdev[dev][0]:.6f},{Udev[dev][0]:.3f},{Tdev[dev][0]:.1f},{I_arr[0]:.3f}",
              flush=True)
        time.sleep(sample_every)

if __name__ == "__main__":
    threading.Thread(target=tick_from_csv, daemon=True).start()
    # threading.Thread(target=console_logger, daemon=True).start()
    StartSerialServer(context, port=PORT, baudrate=BAUD, bytesize=8, parity="N", stopbits=1)
