"""Controller (logic only) for the Surface Temperature Calibrator GUI."""

import os
import time
import shutil
import threading
import math
from collections import deque
from datetime import datetime, timedelta
from tkinter import filedialog

from config import (get_channels, get_sensors, resolve_path,
                    load_state, save_state)
from datalogger import DataLogger
from diaglog import DiagLog
from sequence import parse_sequence, SequenceRunner
import surface as sf

NAN = float("nan")

HELP = """Commands (T_goal = wanted surface-related temperature):
  sp <T_goal>                 set T_goal (setpoint calculated)
  sramp <T_goal> <rate>       software ramp; rate = C/min of the SETPOINT
  sstop                       stop ramp
  PV_factor <m> | auto        set m (<=0.9) / m so that T_goal = T_surface
  average <n>                 average n samples before the fit
  ShowCal [ch [Traw]]         show TC correction (ch = channel or label)
  ShowSurface                 show TC values, x, u_cal, T surface, u_surf
  pid                         read PID
  pid <PB> <Ti> <Td>          write PID (confirm + read-back)
  pid auto                    start controller autotune | 'pid stop' aborts
  on | off                    heater output
  seq [n] | next sp | cancel seq
  save | stopsave
  plot <off|snapshot|live> [now] | plot_fit
  silent | verbose | 1        console row output
  mode | h | q
  Parameters:
  T_goal     = surface-temperature goal;  T_goal(PV) = estimate using PV
  SPact      = set-point of heating block; PV = actual value of the block
  T_surf     = extrapolated surface temperature; u_surf = its standard uncertainty
"""


def _f(v, d=2):
    try:
        return "NaN" if v is None or v != v else f"{float(v):.{d}f}"
    except (TypeError, ValueError):
        return "NaN"


def _should_copy(src, dst):
    if not os.path.exists(dst):
        return True
    try:
        s, d = os.stat(src), os.stat(dst)
    except OSError:
        return True
    return s.st_mtime > d.st_mtime or s.st_size > d.st_size


class App:
    def __init__(self, cfg, ui):
        self.cfg, self.ui = cfg, ui
        r, h = cfg["run"], cfg["heater"]
        self.test_mode = r.getboolean("test_mode", False)
        self.scan_interval = r.getfloat("scan_interval", 2.0)
        self.plot_interval = r.getfloat("plot_interval", 5.0)
        self.mirror_interval = r.getfloat("mirror_interval_min", 20.0) * 60.0
        self.silent = r.getboolean("silent", True)
        self.average = max(1, r.getint("average", 1))
        self.reconnect_attempts = r.getint("reconnect_attempts", 3)
        self.stability_limit_hr = r.getfloat("stability_limit_hr", 5.0)
        self.t_lab = r.getfloat("T_lab", 20.0)
        self.fit_history_n = r.getint("fit_history_n", 10)

        st = load_state()
        try:
            self.m = sf.check_m(float(st.get("pv_factor",
                                             r.getfloat("PV_factor", 0.0))))
        except ValueError:
            self.m = 0.0

        self.t_cut = h.getfloat("T_heater_cutoff", 600)
        self.t_max = h.getfloat("T_heater_max", 700)
        self.p_max = h.getfloat("heater_power_max", 80)
        self.bad_limit = h.getint("heater_bad_reads", 5)

        self.channels = get_channels(cfg)
        self.heater, self.surface = get_sensors(cfg)
        self.coefs = {c: tuple(cfg[f"channel_{c}"].getfloat(f"c{i}", 0.0)
                               for i in range(4)) for c, _ in self.channels}
        self.depths = [s["depth"] for s in self.surface]
        self.surf_std_default = r.getfloat("surf_std_default", 0.1)
        self.u_cal_avg = (sum(s["u_cal"] for s in self.surface) / len(self.surface)
                          if self.surface else 0.0)

        data_folder = resolve_path(cfg["paths"]["data_folder"])
        if self.test_mode:
            from simulator import make_sim_devices
            self.eu, self.fl = make_sim_devices(cfg, r.getfloat("test_speedup", 1.0))
            self.data_folder = os.path.join(data_folder, "test_data")
            self.mirror_interval = 0
        else:
            from eurotherm32 import Eurotherm32
            from fluke import Fluke1586A
            self.eu, self.fl = Eurotherm32(cfg), Fluke1586A(cfg)
            self.data_folder = data_folder
        from eurotherm32 import SoftwareRamp
        self.ramp = SoftwareRamp()
        self.seq_folder = resolve_path(cfg["paths"]["sequence_folder"])
        self.mirror_folder = resolve_path(cfg["paths"]["mirror_folder"])
        self.logger = DataLogger(self.data_folder, self.channels)
        lf = cfg["paths"].get("log_folder", "").strip()
        self.dlog = DiagLog(resolve_path(lf) if lf else
                            os.path.join(data_folder, "logs"))

        # heater protection state
        self.heater_locked = False
        self.heater_warn = False
        self._heater_bad = 0
        self._last_limit = None
        self.heater_limit = self.p_max
        self.autotuning = False

        self._fl_streak, self._fl_limit = 0, 5
        self._fl_bad = self._fl_reads = self._eu_bad = self._eu_reads = 0

        self.goal = sf.goal_from_pv(float(self.eu.read_setpoint()),
                                    self.m, self.t_lab)
        self.history, self.avg_buf = [], []
        self.fit_hist = deque(maxlen=self.fit_history_n)
        self.last_fit = None
        self.trend = sf.TrendCalc(r.getfloat("trend_window_s", 120.0))
        self.saving, self.seq = False, None
        self.one_line = self.quit = False
        self.last_rec = None
        self.plot = None            # trace plot (GuiPlot), set by GUI
        self.views = []             # objects with refresh(app), set by GUI
        self.on_plot_fit = None     # callback set by GUI
        self.on_quit = None

        self._lock = threading.Lock()
        self._io_lock = threading.Lock()
        self._sampler_stop = threading.Event()
        self._sampler = None

    def say(self, msg):
        self.ui.log(msg)

    def sp_for(self, goal):
        return sf.setpoint_from_goal(goal, self.m, self.t_lab)

    # ---------- startup / shutdown ----------
    def startup(self):
        self.say("Surface Temperature Calibrator" +
                 ("  *** TEST MODE ***" if self.test_mode else ""))
        try:
            self.say(f"Fluke: {self.fl.identify()}")
            self.fl.configure()
        except Exception as e:
            self.say(f"Fluke setup warning: {e}")
            self.dlog.error(f"Fluke setup: {e}")
        try:
            self.say("Eurotherm PID: PB=%s Ti=%s Td=%s" % self.eu.read_pid())
        except Exception as e:
            self.say(f"Eurotherm PID read warning: {e}")
        if not self.eu.has_power_limit:
            self.say("  WARNING: output_limit_register not set -> fallback: "
                     f"output forced OFF above {self.t_max:.0f} C (no soft limit).")
        self.say(f"PV_factor m = {self.m:g}   T_lab = {self.t_lab:g}")
        self.say(f"Data folder: {self.data_folder}\nLog file: {self.dlog.path}")
        self.say("Type 'h' for help.")
        self.dlog.info(f"Startup test={self.test_mode} m={self.m} "
                       f"channels={self.channels}")

    def start_sampler(self):
        self._sampler_stop.clear()
        self._sampler = threading.Thread(target=self._sampler_loop, daemon=True)
        self._sampler.start()

    def shutdown(self):
        self._sampler_stop.set()
        if self._sampler:
            self._sampler.join(timeout=3.0)
        self.ramp.stop()
        try:
            with self._io_lock:
                if self.eu.has_power_limit:
                    self.eu.write_power_limit(0)
                self.eu.set_off()
            self.dlog.info("Output set OFF at exit.")
        except Exception as e:
            self.dlog.error(f"Could not set output OFF at exit: {e}")
        if self.saving:
            self.logger.close()
        # ... rest unchanged (eu.close(), fl.close(), dlog ...)

    # ---------- reads (caller holds _io_lock) ----------
    def _read_eu(self):
        self._eu_reads += 1
        for att in range(self.reconnect_attempts + 1):
            try:
                return self.eu.read_all()
            except Exception as e:
                self.dlog.comms(f"Eurotherm attempt {att}: {type(e).__name__}: {e}")
                if att < self.reconnect_attempts:
                    try:
                        self.eu.reconnect()
                    except Exception as re:
                        self.dlog.error(f"Eurotherm reconnect failed: {re}")
                else:
                    self._eu_bad += 1
                    self.say(f"  Eurotherm read error (giving up): {e}")
        return {"pv": NAN, "sp": NAN, "wsp": NAN, "op": NAN, "mode": None}

    def _read_fluke(self):
        nan = {c: NAN for c, _ in self.channels}
        self._fl_reads += 1
        for att in range(self.reconnect_attempts + 1):
            try:
                res = self.fl.read_scan()
                self._fl_streak = 0
                return res
            except Exception as e:
                self.dlog.comms(f"Fluke attempt {att}: {type(e).__name__}: {e}")
                if att < self.reconnect_attempts:
                    try:
                        self.fl.reconnect()
                    except Exception as re:
                        self.dlog.error(f"Fluke reconnect failed: {re}")
                else:
                    self._fl_bad += 1
                    self.say(f"  Fluke read error (giving up): {e}")
        self._fl_streak += 1
        self.dlog.error(f"Fluke cycle failed streak={self._fl_streak}")
        if self._fl_streak >= self._fl_limit:
            self.dlog.warn("Fluke watchdog -> full reconnect.")
            self.say("  Fluke watchdog: forcing full reconnect.")
            try:
                self.fl.reconnect()
                self.fl.clear_memory()
            except Exception as e:
                self.dlog.error(f"Fluke watchdog failed: {e}")
            self._fl_streak = 0
        return nan

    def sample(self):
        ts = datetime.now()
        raw = self._read_fluke()
        eu = self._read_eu()
        tc = {c: sf.correct(raw.get(c, NAN), self.coefs[c])
              for c, _ in self.channels}
        return {"ts": ts, "pv": eu["pv"], "sp_active": eu["sp"],
                "op": eu["op"], "tc": tc,
                "T_heater": tc.get(self.heater["ch"], NAN) if self.heater else NAN,
                "ramp": self.ramp.rate if self.ramp.active else 0.0,
                "ramping": self.ramp.active}

    # ---------- averaging + fit ----------
    def _finalize(self, buf):
        n = len(buf)
        if n % 2:
            mid = buf[n // 2]["ts"]
        else:
            mid = buf[n // 2 - 1]["ts"] + (buf[n // 2]["ts"] - buf[n // 2 - 1]["ts"]) / 2

        def mean(vals):
            v = [x for x in vals if x == x]
            return sum(v) / len(v) if v else NAN

        tc = {c: mean([r["tc"][c] for r in buf]) for c, _ in self.channels}
        err = any(r["tc"][s["ch"]] != r["tc"][s["ch"]]
                  for r in buf for s in self.surface)
        pv = mean([r["pv"] for r in buf])
        if not err and self.surface:
            fit = sf.fit_surface(self.depths, [tc[s["ch"]] for s in self.surface])
            self.last_fit = fit
            self.trend.add(mid.timestamp(), fit["t_surf"])
            self.fit_hist.append({"ts": mid, "x": list(self.depths),
                                  "T": [tc[s["ch"]] for s in self.surface],
                                  "a": fit["a"], "b": fit["b"], "n": fit["n"]})
        fit = self.last_fit or {"t_surf": NAN, "fit_std": NAN, "surf_std": NAN, "n": 0}
        sd = fit["surf_std"]
        if fit["n"] >= 1 and sd != sd:          # n < 3 -> default
            sd = self.surf_std_default
        u_surf = math.sqrt(sd ** 2 + self.u_cal_avg ** 2) if sd == sd else NAN
        return {"ts": mid, "pv": pv, "sp_active": mean([r["sp_active"] for r in buf]),
                "op": mean([r["op"] for r in buf]),
                "sp_goal": self.goal,
                "T_goal": sf.goal_from_pv(pv, self.m, self.t_lab) if pv == pv else NAN,
                "ramp": buf[-1]["ramp"], "ramping": any(r["ramping"] for r in buf),
                "tc": tc, "T_heater": mean([r["T_heater"] for r in buf]),
                "T_surf": fit["t_surf"], "fit_std": fit["fit_std"],
                "surf_std": sd, "u_surf": u_surf, "trend": self.trend.trend(),
                "n_used": fit["n"], "TC_error": 1 if err else 0,
                "heater_limit": self.heater_limit}

    # ---------- heater protection ----------
    def _protect(self, rec):
        if not self.heater:
            return
        th = rec["T_heater"]
        if th != th:
            self._heater_bad += 1
            if self._heater_bad >= self.bad_limit and not self.heater_locked:
                self._lockout(f"TC_heater invalid for {self._heater_bad} reads")
            return
        self._heater_bad = 0
        self.heater_warn = th > self.t_cut
        lim = sf.heater_power_limit(th, self.t_cut, self.t_max, self.p_max)
        self.heater_limit = lim
        if th >= self.t_max and not self.heater_locked:
            self._lockout(f"T_heater {th:.0f} >= {self.t_max:.0f} C")
            return
        if self.eu.has_power_limit and not self.heater_locked:
            if self._last_limit is None or abs(lim - self._last_limit) >= 0.5:
                with self._io_lock:
                    self.eu.write_power_limit(lim)
                self._last_limit = lim
                if th > self.t_cut:
                    self.dlog.warn(f"Power limit -> {lim:.1f}% (T_heater {th:.0f})")

    def _lockout(self, reason):
        self.heater_locked = True
        self.ramp.stop()
        try:
            with self._io_lock:
                if self.eu.has_power_limit:
                    self.eu.write_power_limit(0)
                self.eu.set_off()
        except Exception as e:
            self.dlog.error(f"Lockout write failed: {e}")
        if self.seq and self.seq.active:
            self.seq.active = False
        self.say(f"  *** HEATER CUT-OFF: {reason}. Output OFF; press ON to restart.")
        self.dlog.error(f"HEATER CUT-OFF: {reason}")
        
    def cmd_showcal(self, rest):
        """ShowCal [ch [Traw]] - show polynomial correction (validation)."""
        chans = [c for c, _ in self.channels]
        if rest:
            arg = rest[0].lower()
            hit = [c for c, lb in self.channels
                   if c == rest[0] or lb.lower() == arg]
            if not hit:
                self.say(f"  Unknown channel '{rest[0]}'. Available: "
                         + ", ".join(f"{c} ({lb})" for c, lb in self.channels))
                return
            chans = hit
        traw_in = float(rest[1]) if len(rest) > 1 else None
        labels = dict(self.channels)
        rec = self.last_rec
        self.say("  ch    label       Traw        c0        c1        c2"
                 "        c3     DeltaT         T")
        for c in chans:
            coef = self.coefs[c]
            if traw_in is not None:
                traw = traw_in
            elif rec and rec["tc"].get(c) == rec["tc"].get(c):
                traw = sf.uncorrect(rec["tc"][c], coef)
            else:
                self.say(f"  {c:<5} {labels[c]:<10}  no measurement yet")
                continue
            t = sf.correct(traw, coef)
            self.say(f"  {c:<5} {labels[c]:<10} {traw:9.3f} "
                     f"{coef[0]:9.3g} {coef[1]:9.3g} {coef[2]:9.3g} "
                     f"{coef[3]:9.3g} {t - traw:9.4f} {t:9.3f}")
                     
    def cmd_showsurface(self):
        """ShowSurface - show TC values, depths, u_cal and surface result."""
        r = self.last_rec
        if not r:
            self.say("  No measurement yet.")
            return
        self.say("  TC        ch      x(mm)   T(corr)   u_cal")
        for s in self.surface:
            self.say(f"  {s['label']:<8} {s['ch']:<6} {s['depth']:8.2f} "
                     f"{_f(r['tc'][s['ch']], 3):>9} {s['u_cal']:7.3f}")
        fit = sf.fit_surface(self.depths,
                             [r["tc"][s["ch"]] for s in self.surface])
        self.say(f"  n used           = {fit['n']}")
        self.say(f"  T surface        = {_f(fit['t_surf'], 3)} C")
        self.say(f"  fit sd (data)    = {_f(fit['fit_std'], 3)} C  (not in u_surf)")
        self.say(f"  u_fit (surf std) = {_f(r['surf_std'], 3)} C"
                 + ("  (default, n<3)" if fit["n"] < 3 else ""))
        self.say(f"  u_cal_avg        = {self.u_cal_avg:.3f} C")
        self.say(f"  T surface = {_f(r['T_surf'], 3)} +/- {_f(r['u_surf'], 3)} C"
                 f"   (u_surf = sqrt(u_fit^2 + u_cal_avg^2))")
                     
    def _poll_autotune(self):
        if not self.autotuning:
            return
        try:
            with self._io_lock:
                at = self.eu.read_autotune()
                if not at:
                    self.autotuning = False
                    pid = self.eu.read_pid()
            if not self.autotuning:
                self.say("  Autotune finished. PID: PB=%s Ti=%s Td=%s" % pid)
                self.dlog.info("Autotune finished. PID=%s" % (pid,))
        except Exception as e:
            self.dlog.error(f"Autotune poll: {e}")

    # ---------- output rows ----------
    def emit(self, rec):
        self.history.append(rec)
        self.last_rec = rec
        if self.saving:
            self.logger.write_row(rec)
        if (not self.silent) or self.one_line:
            self.one_line = False
            tcs = " ".join(f"{lb}={_f(rec['tc'][c])}" for c, lb in self.channels)
            self.say(f"[{rec['ts'].strftime('%H:%M:%S')}] PV={_f(rec['pv'])} "
                     f"Ts={_f(rec['T_surf'])} sd={_f(rec['surf_std'], 3)} "
                     f"tr={_f(rec['trend'], 3)} err={rec['TC_error']} | {tcs}")

    # ---------- sampler thread ----------
    def _sampler_loop(self):
        last = 0.0
        while not self._sampler_stop.is_set():
            now = time.time()
            if self.ramp.active:
                try:
                    with self._io_lock:
                        self.ramp.update(self.eu)
                except Exception as e:
                    self.say(f"  ramp update error: {e}")
            if now - last >= self.scan_interval:
                last = now
                with self._io_lock:
                    rec = self.sample()
                self.avg_buf.append(rec)
                if len(self.avg_buf) >= self.average:
                    buf, self.avg_buf = self.avg_buf, []
                    with self._lock:
                        out = self._finalize(buf)
                    try:
                        self._protect(out)
                    except Exception as e:
                        self.dlog.error(f"Protect error: {e}")
                    if self.seq and self.seq.active:
                        try:
                            self.seq.update(out)
                        except Exception as e:
                            self.say(f"  sequence error: {e}")
                            self.dlog.error(f"Sequence error: {e}")
                    with self._lock:
                        self.emit(out)
                self._poll_autotune()
            self._sampler_stop.wait(0.05)

    # ---------- status / periodic ----------
    def get_status(self):
        seq_txt = "-"
        if self.seq and self.seq.active:
            seq_txt = self.seq.progress()
        return {"rec": self.last_rec, "saving": self.saving, "seq": seq_txt,
                "ramp_active": self.ramp.active, "goal": self.goal,
                "m": self.m, "locked": self.heater_locked,
                "warn": self.heater_warn, "autotune": self.autotuning,
                "limit": self.heater_limit, "test": self.test_mode,
                "plot_mode": self.plot.mode if self.plot else "off"}

    def plot_tick(self):
        with self._lock:
            if self.plot and self.plot.mode == "live":
                self.plot.redraw(self.history)
            for v in self.views:
                v.refresh(self)

    def mirror_tick(self):
        try:
            self._auto_mirror()
        except Exception as e:
            self.dlog.error(f"Auto-mirror error: {e}")

    # ---------- commands ----------
    def handle_command(self, cmd):
        if not cmd:
            return
        self.dlog.info(f"CMD: {cmd}")
        p = cmd.split()
        key, rest = p[0].lower(), p[1:]
        two = key + " " + p[1].lower() if len(p) > 1 else ""
        try:
            if key == "q":
                self.cmd_quit()
            elif key == "h":
                self.say(HELP)
            elif key == "plot":
                self.cmd_plot(rest)
            elif key == "plot_fit":
                if self.on_plot_fit:
                    self.on_plot_fit()
            elif key in ("seq", "sequence"):
                self.cmd_sequence(rest)
            elif two == "next sp":
                if self.seq and self.seq.active:
                    self.seq.next_sp = True
                else:
                    self.say("  No active sequence.")
            elif two == "cancel seq":
                self.cmd_cancel_seq()
            elif key == "save":
                self.cmd_save()
            elif key == "stopsave":
                self.cmd_stopsave()
            elif key == "silent":
                self.silent = True
            elif key == "verbose":
                self.silent = False
            elif key == "1":
                self.one_line = True
            elif key == "average" and rest:
                self.average = max(1, int(rest[0]))
                self.avg_buf = []
                self.say(f"  Average -> {self.average} samples.")
            elif key == "sp" and rest:
                self.cmd_sp(float(rest[0]))
            elif key == "sramp" and len(rest) == 2:
                self.cmd_sramp(float(rest[0]), float(rest[1]))
            elif key == "sstop":
                self.ramp.stop()
                self.say("  Ramp stopped (setpoint held).")
            elif key == "pv_factor" and rest:
                self.cmd_pvfactor(rest[0])
            elif key in ("on", "auto"):
                self.cmd_output(True)
            elif key == "off":
                self.cmd_output(False)
            elif key == "pid":
                self.cmd_pid(rest)
            elif key == "mode":
                with self._io_lock:
                    m = self.eu.read_mode()
                self.say(f"  reg mode = {m} (0=Auto/On, 1=Off)")
            elif key == "showcal":
                self.cmd_showcal(rest)
            elif key == "showsurface":
                self.cmd_showsurface()
            else:
                self.say("  Unknown command. Type 'h'.")
        except Exception as e:
            self.say(f"  command error: {e}")
            self.dlog.error(f"Command '{cmd}' error: {e}")

    def cmd_sp(self, goal):
        sp = self.sp_for(goal)
        with self._io_lock:
            self.ramp.stop()
            self.eu.write_setpoint(sp)
        self.goal = float(goal)
        self.say(f"  T_goal -> {goal:g} C (setpoint {sp:.0f}).")

    def cmd_sramp(self, goal, rate):
        sp = self.sp_for(goal)
        with self._io_lock:
            start = self.ramp.start(self.eu, sp, rate)
        self.goal = float(goal)
        self.say(f"  Ramp: setpoint {start:.0f} -> {sp:.0f} @ {rate:g} C/min "
                 f"(T_goal {goal:g}).")

    def cmd_pvfactor(self, arg):
        if arg.lower() == "auto":
            r = self.last_rec
            if not r or r["T_surf"] != r["T_surf"]:
                self.say("  No valid T_surface yet.")
                return
            m = sf.auto_m(r["pv"], r["T_surf"], self.t_lab)
        else:
            m = sf.check_m(float(arg))
        self.m = m
        save_state(pv_factor=m)
        self.say(f"  PV_factor m = {m:.4f} (saved).")
        self.dlog.info(f"PV_factor -> {m}")

    def cmd_output(self, on):
        if on:
            r = self.last_rec
            if (self.heater_locked and r and r["T_heater"] == r["T_heater"]
                    and r["T_heater"] > self.t_cut):
                self.say(f"  Refused: T_heater above {self.t_cut:.0f} C.")
                return
            self.heater_locked = False
            self._heater_bad = 0
            self._last_limit = None
        with self._io_lock:
            self.eu.set_auto() if on else self.eu.set_off()
        self.say("  Output ON (AUTO)." if on else "  Output OFF.")

    def cmd_pid(self, rest):
        if not rest:
            with self._io_lock:
                self.say("  PID: PB=%s Ti=%s Td=%s" % self.eu.read_pid())
        elif rest[0].lower() == "auto":
            if (self.seq and self.seq.active) or self.ramp.active:
                self.say("  Refused: sequence/ramp running.")
            elif self.ui.yesno("Start controller autotune?"):
                with self._io_lock:
                    self.eu.start_autotune(True)
                self.autotuning = True
                self.say("  Autotune started.")
                self.dlog.info("Autotune started.")
        elif rest[0].lower() == "stop":
            with self._io_lock:
                self.eu.start_autotune(False)
            self.autotuning = False
            self.say("  Autotune aborted.")
        elif len(rest) == 3:
            a, b, c = (float(x) for x in rest)
            if self.ui.yesno(f"Write PID PB={a:g} Ti={b:g} Td={c:g}?"):
                with self._io_lock:
                    self.eu.write_pid(a, b, c)
                    rb = self.eu.read_pid()
                self.say("  PID read-back: PB=%s Ti=%s Td=%s" % rb)
                self.dlog.info("PID written, read-back %s" % (rb,))
        else:
            self.say("  Usage: pid | pid <PB> <Ti> <Td> | pid auto | pid stop")

    def cmd_quit(self):
        if self.seq and self.seq.active:
            self.say("  Sequence active -> cancelling it (not quitting).")
            self.cmd_cancel_seq()
        else:
            self.quit = True
            if self.on_quit:
                self.on_quit()

    def cmd_plot(self, rest):
        if not self.plot:
            return
        if not rest:
            self.say(f"  plot mode = {self.plot.mode}")
            return
        mode = rest[0].lower()
        if mode not in ("off", "snapshot", "live"):
            self.say("  Usage: plot <off|snapshot|live> [now]")
            return
        with self._lock:
            self.plot.set_mode(mode, self.history,
                               from_now=len(rest) > 1 and rest[1].lower() == "now")

    # ---------- saving ----------
    def cmd_save(self):
        if self.saving:
            self.say("  Already saving.")
            return
        hi = self.logger.highest_run()
        run = self.ui.ask_run(hi)
        if run is None:
            run = hi if hi > 0 else 1
        with self._lock:
            path = self.logger.open_run(run)
            self.saving = True
        self.say(f"  Saving to: {path}")
        self.dlog.info(f"Saving -> {path}")

    def cmd_stopsave(self):
        if not self.saving:
            self.say("  Not saving.")
            return
        with self._lock:
            self.logger.close()
            self.saving = False
        self.say("  Saving stopped.")

    # ---------- mirroring ----------
    def _mirror_files(self, files, force=True):
        if self.test_mode or not files:
            return
        try:
            os.makedirs(self.mirror_folder, exist_ok=True)
        except Exception as e:
            self.say(f"  Mirror failed: {e}")
            self.dlog.error(f"Mirror failed: {e}")
            return
        ok = 0
        for src in files:
            if not os.path.exists(src):
                continue
            dst = os.path.join(self.mirror_folder, os.path.basename(src))
            try:
                if force or _should_copy(src, dst):
                    shutil.copy2(src, dst)
                    ok += 1
            except Exception as e:
                self.dlog.error(f"Mirror copy failed: {e}")
        if force:
            self.say(f"  Mirrored {ok} file(s) to {self.mirror_folder}")

    def _auto_mirror(self):
        if self.saving:
            self._mirror_files(list(self.logger.created_files), force=False)

    # ---------- sequence ----------
    def cmd_sequence(self, rest):
        if self.seq and self.seq.active:
            self.say("  A sequence is already running.")
            return
        if self.autotuning:
            self.say("  Refused: autotune running.")
            return
        if self.heater_locked:
            self.say("  Heater locked out: press ON first.")
            return
        reps = int(rest[0]) if rest else 1
        os.makedirs(self.seq_folder, exist_ok=True)
        path = filedialog.askopenfilename(
            title="Select sequence file", initialdir=self.seq_folder,
            filetypes=[("Sequence files", "sequence*.txt"),
                       ("Text files", "*.txt"), ("All files", "*.*")])
        if not path:
            return
        steps = parse_sequence(path)
        self.say(f"  Loaded {len(steps)} step(s) from {path}")
        if not self.saving and self.ui.yesno("Start saving data to file?"):
            self.cmd_save()
        self.seq = SequenceRunner(steps, reps, self)
        self.dlog.info(f"Sequence started: {path}, {reps} repeat(s).")
        self.seq.start()

    def cmd_cancel_seq(self):
        if not (self.seq and self.seq.active):
            self.say("  No active sequence.")
            return
        self.seq.active = False
        self.ramp.stop()
        self.say("  Sequence cancelled (setpoint held).")
        files = list(self.logger.created_files)
        if self.saving:
            keep = self.ui.yesno("Keep saved data?")
            with self._lock:
                if keep:
                    self.logger.close()
                else:
                    self.logger.delete_current()
                    files = []
                self.saving = False
            if files and self.ui.yesno(f"Mirror data to {self.mirror_folder}?"):
                self._mirror_files(files)

    def on_sequence_end(self):
        """Called from the sampler thread when the sequence completes."""
        files = list(self.logger.created_files)
        if self.saving:
            with self._lock:
                self.logger.close()
                self.saving = False
            self.say("  Saving stopped (sequence ended).")
        if files and not self.test_mode:
            self.ui.call_in_gui(lambda: self._end_prompt(files))

    def _end_prompt(self, files):
        if self.ui.yesno(f"Sequence complete.\nMirror data to {self.mirror_folder}?"):
            self._mirror_files(files)