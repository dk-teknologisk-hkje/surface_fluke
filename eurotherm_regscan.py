"""Eurotherm 32xx register finder (READ ONLY).

  python eurotherm_regscan.py list            read known/candidate registers
  python eurotherm_regscan.py snap a.json     save snapshot of registers 0-LAST
  python eurotherm_regscan.py diff a.json     compare now vs snapshot

Finding a register (e.g. OP.Hi, autotune AT):
  1. python eurotherm_regscan.py snap before.json
  2. Change ONE parameter on the front panel (OP.Hi 80 -> 70, or start AT)
  3. python eurotherm_regscan.py diff before.json
  The address(es) that changed are the register. Restore the front panel value.
"""

import sys
import json
import minimalmodbus

from config import load_config
from eurotherm32 import PARITY_MAP

LAST = 400
CANDIDATES = {
    1: "PV", 2: "Target SP", 3: "Output power (OP)", 5: "Working SP",
    6: "Prop band", 8: "Integral time", 9: "Derivative time",
    12: "Cutback high?", 13: "Cutback low?", 30: "OP.Hi? (try)",
    31: "OP.Lo? (try)", 35: "SP rate limit", 199: "Instrument mode",
    270: "Autotune AT? (try)",
}


def connect(cfg):
    s, m = cfg["eurotherm_serial"], cfg["eurotherm_modbus"]
    i = minimalmodbus.Instrument(s["port"], int(m["slave_address"]),
                                 mode=minimalmodbus.MODE_RTU)
    i.serial.baudrate = int(s["baudrate"])
    i.serial.parity = PARITY_MAP[s["parity"].strip().upper()]
    i.serial.bytesize = int(s["bytesize"])
    i.serial.stopbits = int(s["stopbits"])
    i.serial.timeout = 0.3
    i.clear_buffers_before_each_transaction = True
    return i


def scan(i, last=LAST):
    out = {}
    for r in range(0, last + 1):
        try:
            out[r] = i.read_register(r, 0, signed=True)
        except Exception:
            pass
    return out


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    i = connect(load_config())
    cmd = sys.argv[1]
    try:
        if cmd == "list":
            for r, name in CANDIDATES.items():
                try:
                    print(f"{r:>4}  {name:<24} {i.read_register(r, 0, signed=True)}")
                except Exception as e:
                    print(f"{r:>4}  {name:<24} no reply ({type(e).__name__})")
        elif cmd == "snap" and len(sys.argv) > 2:
            d = scan(i)
            json.dump(d, open(sys.argv[2], "w"))
            print(f"Saved {len(d)} readable registers to {sys.argv[2]}")
        elif cmd == "diff" and len(sys.argv) > 2:
            old = {int(k): v for k, v in json.load(open(sys.argv[2])).items()}
            new = scan(i)
            for r in sorted(set(old) | set(new)):
                if old.get(r) != new.get(r):
                    print(f"reg {r:>4}: {old.get(r)} -> {new.get(r)}"
                          f"   {CANDIDATES.get(r, '')}")
            print("(Live values like PV/OP also change; ignore those.)")
        else:
            print(__doc__)
    finally:
        i.serial.close()


if __name__ == "__main__":
    main()