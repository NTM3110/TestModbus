# slave_rtu_multi_int_ranges.py — current scaled A×100
# Devices 1..5:
#   HR1: R = Ω×10000   (~0.54..0.57 Ω -> 5400..5700)
#   HR2: V = V×100     (~2.18..2.26 V -> 218..226)
#   HR3: T = °C×10     (~24.7..25.3 °C -> 247..253)
# Device 6:
#   HR1: I_shared = A×100  (~29.6..30.1 A -> 2960..3010)  ONE register
#
# CSV logger prints engineering values (Ω, V, A) like your screenshot.

import time, random, threading, datetime
from pymodbus.server import StartSerialServer
from pymodbus.datastore import (
    ModbusServerContext, ModbusDeviceContext,
    ModbusSparseDataBlock, ModbusSequentialDataBlock,
)

PORT = "/dev/pts/4"
BAUD = 9600

# ---- integer scales
R_SCALE = 10000   # Ω -> Ω×10000
V_SCALE = 100     # V -> V×100
T_SCALE = 10      # °C -> °C×10
I_SCALE = 100     # A -> A×100  << CHANGED

# ---- smooth random walk helpers tuned to your ranges
class Walk:
    def __init__(self, lo, hi, step, start=None):
        self.lo, self.hi, self.step = lo, hi, step
        self.x = start if start is not None else random.uniform(lo, hi)
    def next(self):
        self.x = max(self.lo, min(self.hi, self.x + random.uniform(-self.step, self.step)))
        return self.x
    def peek(self): return self.x

# Independent walks to mimic your CSV look
R_walks = [Walk(0.540, 0.570, 0.0012, start=0.550+random.uniform(-0.004,0.004)) for _ in range(5)]
V_walks = [Walk(2.180, 2.260, 0.0060, start=2.220+random.uniform(-0.02,0.02)) for _ in range(5)]
T_walks = [Walk(24.7, 25.3, 0.05, start=25.0) for _ in range(5)]
I_shared_walk = Walk(29.6, 30.1, 0.06, start=29.9)  # device 6

# expose last engineering values for CSV logger
last_R = [w.peek() for w in R_walks]
last_V = [w.peek() for w in V_walks]
last_I = I_shared_walk.peek()

class RVTBlock(ModbusSparseDataBlock):
    """HR1: R (Ω×10000), HR2: V (V×100), HR3: T (°C×10)"""
    def __init__(self, idx): super().__init__({}); self.idx = idx
    def getValues(self, address, count=1):
        r = R_walks[self.idx].next()
        v = V_walks[self.idx].next()
        t = T_walks[self.idx].next()
        last_R[self.idx] = r; last_V[self.idx] = v
        regs = {
            1: max(0, min(0xFFFF, int(round(r * R_SCALE)))),
            2: max(0, min(0xFFFF, int(round(v * V_SCALE)))),
            3: max(0, min(0xFFFF, int(round(t * T_SCALE)))),
        }
        return [regs.get(address + off, 0) for off in range(count)]

class CurrentOneReg(ModbusSparseDataBlock):
    """Device 6: HR1 = current (A×100) ~ 2960..3010"""
    def getValues(self, address, count=1):
        global last_I
        iA = I_shared_walk.next()
        last_I = iA
        reg = max(0, min(0xFFFF, int(round(iA * I_SCALE))))  # A×100
        regs = {1: reg}
        return [regs.get(address + off, 0) for off in range(count)]

# ---- assemble devices
devices = {}
for i in range(5):
    devices[i+1] = ModbusDeviceContext(
        di=ModbusSequentialDataBlock(1, [0]*8),
        co=ModbusSequentialDataBlock(1, [0]*8),
        hr=RVTBlock(i),
        ir=ModbusSequentialDataBlock(1, [0]*8),
    )

devices[6] = ModbusDeviceContext(
    di=ModbusSequentialDataBlock(1, [0]*8),
    co=ModbusSequentialDataBlock(1, [0]*8),
    hr=CurrentOneReg(),
    ir=ModbusSequentialDataBlock(1, [0]*8),
)

context = ModbusServerContext(devices=devices, single=False)

# ---- optional CSV logger (device 1 + shared current)
def csv_logger():
    print("YYYYMMDD,hhmmss,unixtimestamp,resistance,voltage,current", flush=True)
    while True:
        now = datetime.datetime.now()
        ts = int(now.timestamp())
        date = now.strftime("%Y%m%d"); hms = now.strftime("%H%M%S")
        r = last_R[0]; v = last_V[0]; i = last_I
        print(f"{date},{hms},{ts},{r:.6f},{v:.3f},{i:.3f}", flush=True)
        time.sleep(1)

if __name__ == "__main__":
    threading.Thread(target=csv_logger, daemon=True).start()
    StartSerialServer(context, port=PORT, baudrate=BAUD, bytesize=8, parity="N", stopbits=1)
