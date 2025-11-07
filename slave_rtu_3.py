# slave_rtu_multi_float_shared_current.py — pymodbus >= 3.1.0
# 5 devices with R,T as floats; V = I_shared * R
# Device 6 exposes I_shared as a single float (HR1–HR2).
import time, random, struct
from pymodbus.server import StartSerialServer
from pymodbus.datastore import (
    ModbusServerContext, ModbusDeviceContext,
    ModbusSparseDataBlock, ModbusSequentialDataBlock,
)

# ===== Config =====
PORT = "/dev/pts/4"
BAUD = 9600
WORD_ORDER = "LE"  # "LE" (modpoll -t4:float) or "BE" (use modpoll -f)

# ===== Helpers =====
def float_to_regs(value: float, word_order: str = WORD_ORDER):
    b = struct.pack("<f", float(value))
    lo = int.from_bytes(b[0:2], "little")
    hi = int.from_bytes(b[2:4], "little")
    return [lo, hi] if word_order == "LE" else [hi, lo]

class RandomWalk:
    def __init__(self, lo, hi, step, start=None):
        self.lo, self.hi, self.step = lo, hi, step
        self.x = start if start is not None else random.uniform(lo, hi)
    def next(self):
        self.x = max(self.lo, min(self.hi, self.x + random.uniform(-self.step, self.step)))
        return self.x
    def peek(self):
        return self.x

class CurrentProvider:
    """
    Shared current source (A). Updates at most once per second so all devices
    see the same current within a 'tick'.
    """
    def __init__(self, lo=3.0, hi=7.5, step=0.05, start=4.5):
        self.walk = RandomWalk(lo, hi, step, start=start)
        self.last_value = start
        self.last_tick = 0
    def get(self):
        now_tick = int(time.time())
        if now_tick != self.last_tick:
            self.last_value = self.walk.next()
            self.last_tick = now_tick
        return self.last_value

# ===== Live blocks =====
class RVFloatBlock(ModbusSparseDataBlock):
    """
    HR1-2: Resistance (Ω) float
    HR3-4: Voltage (V) = I_shared * R float
    HR5-6: Temperature (°C) float
    """
    def __init__(self, r_walk, t_walk, current_provider, taps):
        super().__init__({})
        self.rw, self.tw = r_walk, t_walk
        self.I = current_provider
        self.taps = taps  # {'r_last': list, 'v_last': list, 'i': idx}

    def getValues(self, address, count=1):
        r = self.rw.next()       # Ω
        I = self.I.get()         # A (shared)
        v = I * r                # V
        t = self.tw.next()       # °C

        # expose latest values for optional monitoring
        i = self.taps["i"]
        self.taps["r_last"][i] = r
        self.taps["v_last"][i] = v

        regs = {}
        regs[1], regs[2] = float_to_regs(r)
        regs[3], regs[4] = float_to_regs(v)
        regs[5], regs[6] = float_to_regs(t)
        return [regs.get(address + off, 0) for off in range(count)]

class SharedCurrentBlock(ModbusSparseDataBlock):
    """
    Device 6:
      HR1-2: I_shared (A) as float
    """
    def __init__(self, current_provider):
        super().__init__({})
        self.I = current_provider
    def getValues(self, address, count=1):
        regs = {}
        regs[1], regs[2] = float_to_regs(self.I.get())
        return [regs.get(address + off, 0) for off in range(count)]

# ===== Assemble devices =====
devices = {}
r_last = [0.0]*5
v_last = [0.0]*5
def getter(arr, k): return lambda: arr[k]

I_shared = CurrentProvider(lo=3.0, hi=7.5, step=0.05, start=4.5)

for i in range(5):
    r_walk = RandomWalk(0.30, 0.60, 0.01, start=random.uniform(0.32, 0.58))
    t_walk = RandomWalk(24.5, 25.5, 0.05, start=25.0)
    taps = {"r_last": r_last, "v_last": v_last, "i": i}
    hr_block = RVFloatBlock(r_walk, t_walk, I_shared, taps)
    devices[i+1] = ModbusDeviceContext(
        di=ModbusSequentialDataBlock(1, [0]*8),
        co=ModbusSequentialDataBlock(1, [0]*8),
        hr=hr_block,
        ir=ModbusSequentialDataBlock(1, [0]*8),
    )

# Device 6: shared current (one float)
devices[6] = ModbusDeviceContext(
    di=ModbusSequentialDataBlock(1, [0]*8),
    co=ModbusSequentialDataBlock(1, [0]*8),
    hr=SharedCurrentBlock(I_shared),
    ir=ModbusSequentialDataBlock(1, [0]*8),
)

context = ModbusServerContext(devices=devices, single=False)

if __name__ == "__main__":
    StartSerialServer(
        context, port=PORT, baudrate=BAUD,
        bytesize=8, parity="N", stopbits=1
    )
