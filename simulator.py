"""Simulated Eurotherm + Fluke (test mode). Block PV lags the setpoint;
heater TC = PV + 1.5*power; surface = lab + 0.85*(PV-lab); linear gradient."""

import math
import random
import time

from config import get_channels, get_sensors


class SimPlant:
    def __init__(self, speedup=1.0, lab=20.0, tau=240.0):
        self.k, self.lab, self.tau = max(0.01, float(speedup)), lab, tau
        self.pv = self.sp = lab
        self.on, self.limit, self.op = True, 100.0, 0.0
        self.at, self._t = 0, time.time()

    def step(self):
        now = time.time()
        dt = (now - self._t) * self.k
        self._t = now
        self.op = max(0.0, min(self.limit, 2.0 * (self.sp - self.pv))) if self.on else 0.0
        target = self.sp if self.on and self.op > 0 else self.lab
        dpv = (target - self.pv) * (1 - math.exp(-dt / self.tau))
        if dpv > 0:
            dpv = min(dpv, self.limit / 100.0 * 0.15 * dt)
        self.pv += dpv
        if self.at and now - getattr(self, "_at0", now) > 20:
            self.at = 0

    @property
    def heater(self):
        return self.pv + 1.5 * self.op

    def t_at(self, x_mm):
        ts = self.lab + 0.85 * (self.pv - self.lab)
        return ts + (self.pv - ts) * (-x_mm) / 25.0


class SimEurotherm:
    has_power_limit = True

    def __init__(self, cfg, plant):
        l = cfg["eurotherm_limits"]
        self.p = plant
        self.sp_max, self.sp_hard_max = float(l["setpoint_max"]), float(l["setpoint_hard_max"])
        self.sp_min = float(l["setpoint_min"])
        self.pid = [20, 360, 60]

    def _clamp_setpoint(self, v):
        v = float(v)
        if v > self.sp_hard_max or v > self.sp_max:
            raise ValueError(f"Setpoint {v} exceeds max {self.sp_max}")
        if v < self.sp_min:
            raise ValueError(f"Setpoint {v} below min {self.sp_min}")
        return v

    def read_setpoint(self):
        return float(self.p.sp)

    def read_all(self):
        self.p.step()
        return {"pv": round(self.p.pv, 1), "sp": float(self.p.sp),
                "wsp": float(self.p.sp), "op": round(self.p.op, 1),
                "mode": 0 if self.p.on else 1}

    def read_mode(self):
        return 0 if self.p.on else 1

    def read_pid(self):
        return tuple(self.pid)

    def write_pid(self, pb, ti, td):
        self.pid = [int(pb), int(ti), int(td)]

    def write_setpoint(self, v):
        self.p.step()
        self.p.sp = float(int(round(self._clamp_setpoint(v))))

    def write_power_limit(self, pct):
        self.p.limit = max(0.0, min(100.0, float(pct)))

    def read_power_limit(self):
        return self.p.limit

    def start_autotune(self, on=True):
        self.p.at = 1 if on else 0
        self.p._at0 = time.time()

    def read_autotune(self):
        self.p.step()
        return self.p.at

    def set_auto(self):
        self.p.step()
        self.p.on = True

    def set_off(self):
        self.p.step()
        self.p.on = False

    def reconnect(self):
        pass

    def close(self):
        pass


class SimFluke:
    def __init__(self, cfg, plant):
        self.p = plant
        self.channels = get_channels(cfg)
        self.scan_channels = [c for c, _ in self.channels]
        self.heater, self.surface = get_sensors(cfg)
        self.depth = {s["ch"]: s["depth"] for s in self.surface}

    def identify(self):
        return "SIMULATED,Fluke 1586A (test mode),0,0.0"

    def configure(self):
        pass

    def clear_memory(self):
        pass

    def reconnect(self):
        pass

    def close(self):
        pass

    def read_scan(self):
        time.sleep(0.15)
        self.p.step()
        out = {}
        for c in self.scan_channels:
            base = self.p.heater if (self.heater and c == self.heater["ch"]) \
                else self.p.t_at(self.depth.get(c, 0.0))
            out[c] = base + random.gauss(0, 0.03)
        return out


def make_sim_devices(cfg, speedup=1.0):
    plant = SimPlant(speedup)
    return SimEurotherm(cfg, plant), SimFluke(cfg, plant)