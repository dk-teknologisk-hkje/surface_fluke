"""Eurotherm 32xx wrapper (Modbus RTU) + software ramp.
Extra vs. 3216 version: output power, output power limit, PID write, autotune."""

import time
import minimalmodbus
import serial

PARITY_MAP = {"N": serial.PARITY_NONE, "E": serial.PARITY_EVEN,
              "O": serial.PARITY_ODD}


def _opt_int(s):
    s = (s or "").strip()
    return int(s) if s else None


class Eurotherm32:
    def __init__(self, cfg):
        s, m = cfg["eurotherm_serial"], cfg["eurotherm_modbus"]
        r, l = cfg["eurotherm_registers"], cfg["eurotherm_limits"]
        self.reg_pv = int(r["process_value"])
        self.reg_sp = int(r["target_setpoint"])
        self.reg_op = int(r["output_power"])
        self.reg_wsp = int(r["working_setpoint"])
        self.reg_mode = int(r["instrument_mode"])
        self.reg_pb = int(r["pid_prop_band"])
        self.reg_ti = int(r["pid_integral_time"])
        self.reg_td = int(r["pid_derivative_time"])
        self.reg_oplim = _opt_int(r.get("output_limit_register"))
        self.reg_at = _opt_int(r.get("autotune_register"))
        self.p_dec = int(r.get("power_decimals", "1"))
        self.t_dec = int(r.get("temp_decimals", "1"))
        self.sp_max = float(l["setpoint_max"])
        self.sp_hard_max = float(l["setpoint_hard_max"])
        self.sp_min = float(l["setpoint_min"])
        self._p = dict(port=s["port"], slave=int(m["slave_address"]),
                       baudrate=int(s["baudrate"]),
                       parity=s["parity"].strip().upper(),
                       bytesize=int(s["bytesize"]),
                       stopbits=int(s["stopbits"]),
                       timeout=float(s["timeout"]))
        self.instr = None
        self.connect()

    @property
    def has_power_limit(self):
        return self.reg_oplim is not None

    # ---------- connection ----------
    def connect(self):
        p = self._p
        self.instr = minimalmodbus.Instrument(
            p["port"], p["slave"], mode=minimalmodbus.MODE_RTU)
        ser = self.instr.serial
        ser.baudrate, ser.parity = p["baudrate"], PARITY_MAP[p["parity"]]
        ser.bytesize, ser.stopbits = p["bytesize"], p["stopbits"]
        ser.timeout = p["timeout"]
        self.instr.clear_buffers_before_each_transaction = True

    def reconnect(self):
        self.close()
        self.connect()

    def close(self):
        try:
            self.instr.serial.close()
        except Exception:
            pass

    # ---------- reads ----------
    def read_pv(self):
        return self.instr.read_register(self.reg_pv, self.t_dec, signed=True)

    def read_setpoint(self):
        return self.instr.read_register(self.reg_sp, self.t_dec, signed=True)

    def read_working_setpoint(self):
        return self.instr.read_register(self.reg_wsp, self.t_dec, signed=True)

    def read_power(self):
        return self.instr.read_register(self.reg_op, self.p_dec, signed=True)

    def read_mode(self):
        return self.instr.read_register(self.reg_mode, 0, signed=False)

    def read_all(self):
        return {"pv": self.read_pv(), "sp": self.read_setpoint(),
                "wsp": self.read_working_setpoint(),
                "op": self.read_power(), "mode": self.read_mode()}

    def read_pid(self):
        rd = lambda r: self.instr.read_register(r, 0, signed=False)
        return rd(self.reg_pb), rd(self.reg_ti), rd(self.reg_td)

    def read_power_limit(self):
        if not self.has_power_limit:
            raise RuntimeError("output_limit_register not configured")
        return self.instr.read_register(self.reg_oplim, self.p_dec)

    # ---------- writes ----------
    def _clamp_setpoint(self, value):
        value = float(value)
        if value > self.sp_hard_max:
            raise ValueError(f"Setpoint {value} exceeds HARD max {self.sp_hard_max}")
        if value > self.sp_max:
            raise ValueError(f"Setpoint {value} exceeds max {self.sp_max}")
        if value < self.sp_min:
            raise ValueError(f"Setpoint {value} below min {self.sp_min}")
        return value

    def write_setpoint(self, value):
        value = self._clamp_setpoint(value)
        self.instr.write_register(self.reg_sp, round(value, self.t_dec),
                                  self.t_dec, signed=True)

    def write_power_limit(self, pct):
        """Write the high output-power limit (OP.Hi), in %."""
        if not self.has_power_limit:
            raise RuntimeError("output_limit_register not configured")
        pct = max(0.0, min(100.0, float(pct)))
        self.instr.write_register(self.reg_oplim, pct, self.p_dec)

    def write_pid(self, pb, ti, td):
        for reg, v in ((self.reg_pb, pb), (self.reg_ti, ti), (self.reg_td, td)):
            self.instr.write_register(reg, int(round(float(v))), 0, signed=False)

    def start_autotune(self, on=True):
        if self.reg_at is None:
            raise RuntimeError("autotune_register not configured")
        self.instr.write_register(self.reg_at, 1 if on else 0, 0)

    def read_autotune(self):
        if self.reg_at is None:
            return None
        return self.instr.read_register(self.reg_at, 0)

    def set_auto(self):
        self.instr.write_register(self.reg_mode, 0, 0, signed=False)

    def set_off(self):
        self.instr.write_register(self.reg_mode, 1, 0, signed=False)


class SoftwareRamp:
    """Software ramp of the Eurotherm SETPOINT (rate in C/min of setpoint)."""

    def __init__(self):
        self.active = False
        self.target = self.rate = self.start_sp = None
        self.start_time = self.last_written = None

    def start(self, dev, target, rate):
        target = dev._clamp_setpoint(target)
        rate = float(rate)
        if rate <= 0:
            raise ValueError("Ramp rate must be > 0")
        cur = float(dev.read_setpoint())
        self.active, self.target, self.rate = True, target, rate
        self.start_sp, self.start_time, self.last_written = cur, time.time(), None
        return cur

    def stop(self):
        self.active = False

    def update(self, dev):
        if not self.active:
            return None
        delta = self.rate * (time.time() - self.start_time) / 60.0
        if self.target >= self.start_sp:
            cmd = min(self.start_sp + delta, self.target)
        else:
            cmd = max(self.start_sp - delta, self.target)
        ci = int(round(cmd))
        if ci != self.last_written:
            dev.write_setpoint(ci)
            self.last_written = ci
        if ci == int(round(self.target)):
            self.active = False
        return cmd