# slave_rtu.py  — works with pymodbus >= 3.10
from pymodbus.server import StartSerialServer
from pymodbus.datastore import (
    ModbusServerContext,
    ModbusDeviceContext,
    ModbusSequentialDataBlock,
)

# Build data blocks (sizes and initial values as you like)
di = ModbusSequentialDataBlock(1, [0] * 100)                  # discrete inputs
co = ModbusSequentialDataBlock(1, [0] * 100)                  # coils
hr = ModbusSequentialDataBlock(1, [230, 13, 25, 0] * 25)      # holding registers
ir = ModbusSequentialDataBlock(1, [0] * 100)                # input registers

# Device (slave id 1)
device = ModbusDeviceContext(di=di, co=co, hr=hr, ir=ir)
context = ModbusServerContext(devices={1: device}, single=False)

# Start RTU server (defaults to RTU framer)
StartSerialServer(
    context,
    port="/dev/pts/8",   # or /dev/ttyUSB0, etc.
    baudrate=9600, bytesize=8, parity="N", stopbits=1,
)
