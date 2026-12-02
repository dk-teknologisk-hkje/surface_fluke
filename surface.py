"""Pure calculations: TC correction, surface fit, trend, T_goal mapping,
heater power limit."""

import math
from collections import deque

NAN = float("nan")
M_MAX = 0.9


# ---------- thermocouple correction ----------
def correct(traw, coef):
    """T = Traw + c0 + c1*Traw + c2*Traw^2 + c3*Traw^3"""
    if traw is None or traw != traw:
        return NAN
    c0, c1, c2, c3 = coef
    return traw + c0 + c1 * traw + c2 * traw ** 2 + c3 * traw ** 3


# ---------- surface extrapolation ----------
def fit_surface(depths, temps):
    """Linear fit T = a + b*x, surface = a (x = 0).
    Returns dict: t_surf, fit_std, surf_std, slope, n, a, b.
      n=1 : T_surf = value, stds NaN
      n=2 : exact line, stds NaN
      n>=3: fit_std = sqrt(SSR/(n-2)); surf_std = std error of intercept"""
    pts = [(x, t) for x, t in zip(depths, temps) if t == t]
    n = len(pts)
    res = {"t_surf": NAN, "fit_std": NAN, "surf_std": NAN,
           "slope": NAN, "n": n, "a": NAN, "b": NAN}
    if n == 0:
        return res
    if n == 1:
        res["t_surf"] = res["a"] = pts[0][1]
        return res
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    xm, ym = sum(xs) / n, sum(ys) / n
    sxx = sum((x - xm) ** 2 for x in xs)
    if sxx == 0:
        return res
    b = sum((x - xm) * (y - ym) for x, y in zip(xs, ys)) / sxx
    a = ym - b * xm
    res.update(t_surf=a, a=a, b=b, slope=b)
    if n >= 3:
        ssr = sum((y - (a + b * x)) ** 2 for x, y in zip(xs, ys))
        s = math.sqrt(ssr / (n - 2))
        res["fit_std"] = s
        res["surf_std"] = s * math.sqrt(1.0 / n + xm ** 2 / sxx)
    return res


# ---------- trend (running window) ----------
class TrendCalc:
    def __init__(self, window_s=120.0):
        self.window_s = float(window_s)
        self.buf = deque()                     # (epoch_s, value)

    def add(self, t, value):
        if value == value:
            self.buf.append((t, value))
        while self.buf and t - self.buf[0][0] > self.window_s:
            self.buf.popleft()

    def trend(self):
        """Slope in C/min over the window (NaN if < 3 points)."""
        n = len(self.buf)
        if n < 3:
            return NAN
        t0 = self.buf[0][0]
        xs = [(t - t0) / 60.0 for t, _ in self.buf]
        ys = [v for _, v in self.buf]
        xm, ym = sum(xs) / n, sum(ys) / n
        sxx = sum((x - xm) ** 2 for x in xs)
        if sxx == 0:
            return NAN
        return sum((x - xm) * (y - ym) for x, y in zip(xs, ys)) / sxx


# ---------- T_goal <-> setpoint ----------
def check_m(m):
    if m > M_MAX:
        raise ValueError(f"PV_factor must be <= {M_MAX} (got {m}).")
    return float(m)


def goal_from_pv(pv, m, t_lab):
    return pv - m * (pv - t_lab)


def setpoint_from_goal(goal, m, t_lab):
    """Inverse of goal_from_pv: SP (=PV at steady state) for a wanted T_goal."""
    return (goal - m * t_lab) / (1.0 - m)


def auto_m(pv, t_surf, t_lab):
    """m such that T_goal == T_surface."""
    if abs(pv - t_lab) < 5.0:
        raise ValueError("PV too close to T_lab for PV_factor auto.")
    return check_m((pv - t_surf) / (pv - t_lab))


# ---------- heater power limit ----------
def heater_power_limit(t_heater, cutoff, tmax, pmax):
    """pmax up to cutoff, linear to 0 at tmax, 0 above."""
    if t_heater != t_heater:
        return 0.0
    if t_heater <= cutoff:
        return pmax
    if t_heater >= tmax:
        return 0.0
    return pmax * (tmax - t_heater) / (tmax - cutoff)

def uncorrect(t, coef):
    """Invert T = Traw + c0 + c1*Traw + c2*Traw^2 + c3*Traw^3 (Newton)."""
    if t is None or t != t:
        return NAN
    c0, c1, c2, c3 = coef
    x = t - c0
    for _ in range(50):
        f = x + c0 + c1 * x + c2 * x ** 2 + c3 * x ** 3 - t
        d = 1 + c1 + 2 * c2 * x + 3 * c3 * x ** 2
        if d == 0:
            break
        dx = f / d
        x -= dx
        if abs(dx) < 1e-10:
            break
    return x