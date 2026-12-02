"""Sequence parsing + state machine.
Columns: T_goal  ramp(C/min of setpoint)  surf_tol  trend_tol  std_tol  time_min
Settling requires |T_surf-T_goal|<=surf_tol, |trend|<=trend_tol and
surf_std<=std_tol (std check skipped if n_used<3)."""

import time

INIT, RAMPING, SETTLING, MEASURING, DONE = ("INIT", "RAMPING", "SETTLING",
                                            "MEASURING", "DONE")


class Step:
    def __init__(self, goal, ramp, surf_tol, trend_tol, std_tol, measure_min):
        self.goal = float(goal)
        self.ramp_rate = float(ramp)
        self.surf_tol = float(surf_tol)
        self.trend_tol = float(trend_tol)
        self.std_tol = float(std_tol)
        self.measure_min = float(measure_min)

    def __repr__(self):
        return (f"T_goal={self.goal:.1f} ramp={self.ramp_rate:g} "
                f"surf_tol={self.surf_tol} trend_tol={self.trend_tol} "
                f"std_tol={self.std_tol} time={self.measure_min}min")


def parse_sequence(path):
    steps = []
    with open(path, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            tok = line.replace(",", " ").replace("\t", " ").split()
            if len(tok) < 6:
                continue
            try:
                float(tok[0])
            except ValueError:
                continue
            steps.append(Step(*tok[:6]))
    if not steps:
        raise ValueError("No valid steps found in sequence file.")
    return steps


def _fmt_min(seconds):
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _ok(value, tol, target=0.0):
    try:
        return value == value and abs(float(value) - target) <= float(tol)
    except (TypeError, ValueError):
        return False


class SequenceRunner:
    def __init__(self, steps, repeats, app):
        self.steps, self.repeats, self.app = steps, max(1, int(repeats)), app
        self.step_i = self.rep = 0
        self.state, self.active, self.next_sp = INIT, True, False
        self.settle_start = self.measure_start = None
        self.stability_limit_s = app.stability_limit_hr * 3600.0

    @property
    def step(self):
        return self.steps[self.step_i]

    def start(self):
        self.app.say(f"\n  Sequence started: {len(self.steps)} step(s), "
                     f"{self.repeats} repeat(s).")
        with self.app._io_lock:
            self.app.eu.set_auto()
        self._start_step()

    def _start_step(self):
        st, a = self.step, self.app
        a.goal = st.goal
        sp = a.sp_for(st.goal)
        a.say(f"  -> Step {self.step_i + 1}/{len(self.steps)} (repeat "
              f"{self.rep + 1}/{self.repeats}): {st}  [setpoint {sp:.0f}]")
        if st.ramp_rate > 0:
            try:
                with a._io_lock:
                    a.ramp.start(a.eu, sp, st.ramp_rate)
                self.state = RAMPING
                return
            except Exception as e:
                a.say(f"     ramp start failed ({e}); stepping instantly.")
        a.ramp.stop()
        with a._io_lock:
            a.eu.write_setpoint(sp)
        self.state, self.settle_start = SETTLING, time.time()

    def _advance(self):
        self.step_i += 1
        if self.step_i >= len(self.steps):
            self.step_i = 0
            self.rep += 1
            if self.rep >= self.repeats:
                self._finish()
                return
            if self.app.saving:
                with self.app._lock:
                    path = self.app.logger.rollover()
                self.app.say(f"  New file for repeat {self.rep + 1}: {path}")
        self._start_step()

    def _finish(self):
        self.state, self.active = DONE, False
        self.app.say("  Sequence complete. Setpoint left as-is.")
        self.app.on_sequence_end()

    def update(self, rec):
        if not self.active:
            return
        a, st = self.app, self.step
        if self.next_sp:
            self.next_sp = False
            a.say("  'next sp' -> advancing.")
            a.ramp.stop()
            self._advance()
            return
        if self.state == RAMPING:
            if not a.ramp.active:
                self.state, self.settle_start = SETTLING, time.time()
                a.say("  Ramp complete -> settling / tolerance check.")
        elif self.state == SETTLING:
            surf_ok = _ok(rec["T_surf"], st.surf_tol, a.goal)
            trend_ok = _ok(rec["trend"], st.trend_tol)
            std_ok = (rec["n_used"] < 3) or _ok(rec["surf_std"], st.std_tol)
            if surf_ok and trend_ok and std_ok and not rec["TC_error"]:
                self.state, self.measure_start = MEASURING, time.time()
                a.say(f"  Tolerances met -> measuring for {st.measure_min} min.")
            elif time.time() - self.settle_start > self.stability_limit_s:
                a.say(f"  Stability limit ({a.stability_limit_hr} h) reached "
                      f"-> measuring anyway.")
                self.state, self.measure_start = MEASURING, time.time()
        elif self.state == MEASURING:
            if time.time() - self.measure_start >= st.measure_min * 60.0:
                self._advance()

    def status(self):
        if not self.active:
            return "sequence: inactive"
        return (f"step {self.step_i + 1}/{len(self.steps)} "
                f"rep {self.rep + 1}/{self.repeats} {self.state}")

    def progress(self):
        if not self.active:
            return "-"
        head = self.status()
        now = time.time()
        if self.state == SETTLING and self.settle_start:
            head += f" (limit in {_fmt_min(self.stability_limit_s - (now - self.settle_start))})"
        elif self.state == MEASURING and self.measure_start:
            head += (f" ({_fmt_min(self.step.measure_min * 60 - (now - self.measure_start))}"
                     f" left)")
        return head