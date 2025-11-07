# slave_rtu_multi_int_trending.py — pymodbus >= 3.1.0
# Smooth, gradual drift (triangle-wave style) with light jitter.
# Devices 1..5: HR1=R (Ω×10000), HR2=V (V×100), HR3=T (°C×10, flat)
# Device 6: HR1=I (A×100) — shared current

import time, threading, datetime, random
from pymodbus.server import StartSerialServer
from pymodbus.datastore import (
    ModbusServerContext, ModbusDeviceContext,
    ModbusSequentialDataBlock, ModbusSparseDataBlock,
)

PORT = "/dev/pts/8"
BAUD = 9600

# ---------- Scaling ----------
R_SCALE = 10000  # Ω -> Ω×10000
V_SCALE = 1000    # V -> V×100
T_SCALE = 10     # °C -> °C×10
I_SCALE = 100    # A -> A×100

# ---------- Drift model (triangle wave + tiny jitter) ----------
class Drift:
    def __init__(self, lo, hi, step_per_tick, start=None, jitter=0.0):
        self.lo, self.hi = lo, hi
        self.step = step_per_tick
        self.dir = 1.0
        self.x = start if start is not None else (lo + hi) / 2
        self.jitter = jitter
    def next(self):
        self.x += self.dir * self.step
        if self.x >= self.hi:
            self.x = self.hi; self.dir = -1.0
        elif self.x <= self.lo:
            self.x = self.lo; self.dir = 1.0
        if self.jitter:
            self.x += random.uniform(-self.jitter, self.jitter)
            self.x = max(self.lo, min(self.hi, self.x))
        return self.x
    def peek(self): return self.x

# Tune ranges/steps to resemble your long sample
# R slowly climbs from ~0.55 toward ~0.65 then back, very gentle jitter
R_drift = [Drift(lo=0.550, hi=0.650, step_per_tick=0.00035, start=0.550, jitter=0.00015) for _ in range(5)]
# V gradually decreases from ~2.226 toward ~1.90 then back up, with tiny jitter
V_drift = [Drift(lo=1.900, hi=2.230, step_per_tick=0.0009, start=2.226, jitter=0.0015) for _ in range(5)]
# I gradually decreases from ~30.05 toward ~25.80 then back up (shared for all devices)
I_drift = Drift(lo=25.80, hi=30.10, step_per_tick=0.012, start=30.00, jitter=0.02)
# T stays essentially flat
T_value = 25.0

# ---------- Blocks that mirror precomputed registers ----------
class MirrorHR(ModbusSparseDataBlock):
    def __init__(self): super().__init__({1:0, 2:0, 3:0})
    def set3(self, r_int, v_int, t_int):
        self.values[1] = r_int
        self.values[2] = v_int
        self.values[3] = t_int

class CurrentHR(ModbusSparseDataBlock):
    def __init__(self): super().__init__({1:0})
    def setI(self, i_int): self.values[1] = i_int

# ---------- Assemble devices ----------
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

# ---------- Live values for CSV ----------
last_R = [d.peek() for d in R_drift]
last_V = [d.peek() for d in V_drift]
last_I = I_drift.peek()
last_T = T_value

# ---------- Ticker updates once per second ----------
def tick():
    global last_I
    while True:
        # Shared current
        iA = I_drift.next()
        last_I = iA
        current_block.setI(max(0, min(0xFFFF, int(round(iA * I_SCALE)))))

        # Each device R,V (+ flat T)
        for idx in range(5):
            r = R_drift[idx].next()
            v = V_drift[idx].next()
            t = T_value
            last_R[idx], last_V[idx], last_T = r, v, t

            r_int = max(0, min(0xFFFF, int(round(r * R_SCALE))))
            v_int = max(0, min(0xFFFF, int(round(v * V_SCALE))))
            t_int = max(0, min(0xFFFF, int(round(t * T_SCALE))))
            hr_blocks[idx].set3(r_int, v_int, t_int)

        time.sleep(1)

# ---------- Optional CSV logger in your exact format (device 1 + shared I) ----------
def csv_logger():
    print("YYYYMMDD,hhmmss,unixtimestamp,resistance,voltage,current", flush=True)
    while True:
        now = datetime.datetime.now()
        print(f"{now:%Y%m%d},{now:%H%M%S},{int(now.timestamp())},{last_R[0]:.6f},{last_V[0]:.3f},{last_I:.3f}", flush=True)
        time.sleep(1)

if __name__ == "__main__":
    threading.Thread(target=tick, daemon=True).start()
    threading.Thread(target=csv_logger, daemon=True).start()
    StartSerialServer(context, port=PORT, baudrate=BAUD, bytesize=8, parity="N", stopbits=1)
