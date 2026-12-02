"""Eurotherm setup without front panel.
  python eurotherm_setup.py status
  python eurotherm_setup.py on | off          (mode AUTO / standby)
  python eurotherm_setup.py sp 100            (target setpoint, C)
  python eurotherm_setup.py limit 40          (OP.Hi in %, reg 30)
  python eurotherm_setup.py at on | at off    (autotune, reg 270)
"""
import sys
from config import load_config
from eurotherm_regscan import connect

cfg = load_config()
r = cfg["eurotherm_registers"]
TD = int(r.get("temp_decimals", "1"))
PD = int(r.get("power_decimals", "1"))
REG = dict(pv=1, sp=2, op=3, wsp=5, mode=199, hi=30, lo=31, at=270)
i = connect(cfg)


def rd(reg, dec=0):
    return i.read_register(reg, dec, signed=True)


def wr(reg, val, dec=0, name=""):
    old = rd(reg, dec)
    if input(f"Write {name} reg {reg}: {old} -> {val}? (y/n) ").lower() != "y":
        return
    i.write_register(reg, val, dec, signed=True)
    print(f"  read-back: {rd(reg, dec)}   (original was {old})")


def status():
    print(f"PV {rd(1, TD)}  SP {rd(2, TD)}  WSP {rd(5, TD)}  OP {rd(3, PD)} %")
    print(f"Mode {rd(199)} (0=auto, 1=standby)  OP.Hi {rd(30, PD)}  "
          f"OP.Lo {rd(31, PD)}  AT {rd(270)}")
    print(f"PB {rd(6)}  Ti {rd(8)}  Td {rd(9)}")


a = sys.argv[1:] or ["status"]
try:
    if a[0] == "status":
        status()
    elif a[0] == "on":
        wr(199, 0, 0, "mode")
    elif a[0] == "off":
        wr(199, 1, 0, "mode")
    elif a[0] == "sp":
        wr(2, float(a[1]), TD, "setpoint")
    elif a[0] == "limit":
        wr(30, float(a[1]), PD, "OP.Hi")
    elif a[0] == "at":
        wr(270, 1 if a[1] == "on" else 0, 0, "autotune")
    else:
        print(__doc__)
finally:
    i.serial.close()