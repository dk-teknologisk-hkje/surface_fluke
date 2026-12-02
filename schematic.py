"""Drawn schematic: calibration block seen from the side, TCs at depth,
live values. TC1 nearest the surface."""

import tkinter as tk


def _f(v, d=2):
    return "NaN" if v is None or v != v else f"{v:.{d}f}"


class Schematic(tk.Canvas):
    def __init__(self, parent, surface, heater):
        super().__init__(parent, bg="#e0e0e0", highlightthickness=0)
        self.surface, self.heater = surface, heater
        self.bind("<Configure>", lambda e: self.refresh(None))
        self._app = None

    def refresh(self, app):
        if app is not None:
            self._app = app
        app = self._app
        self.delete("all")
        W, H = max(self.winfo_width(), 400), max(self.winfo_height(), 300)
        rec = app.last_rec if app else None
        # geometry
        bx0, bx1 = W * 0.30, W * 0.70
        top, cal_h, heat_h = H * 0.22, H * 0.38, H * 0.12
        # calibration block
        self.create_rectangle(bx0, top, bx1, top + cal_h, fill="#a8a8a8",
                              outline="#444", width=2)
        self.create_text(bx1 + 8, top + cal_h / 2, anchor="w",
                         text="Calibration\nblock", fill="#444")
        # heating block + heater
        hb = top + cal_h
        self.create_rectangle(bx0, hb, bx1, hb + heat_h, fill="#c98a5a",
                              outline="#444", width=2)
        self.create_text(bx1 + 8, hb + heat_h / 2, anchor="w",
                         text="Heating block\nPV " + _f(rec["pv"] if rec else None, 1),
                         fill="#444")
        warn = app and (app.heater_warn or app.heater_locked)
        self.create_rectangle(bx0, hb + heat_h, bx1, hb + heat_h + H * 0.07,
                              fill="#ff6060" if warn else "#e8c040", outline="#444")
        self.create_text(bx1 + 8, hb + heat_h + H * 0.035, anchor="w",
                         text="Heater  " + _f(rec["T_heater"] if rec else None, 1)
                         + " C" + (f"  {rec['op']:.0f}%" if rec and rec["op"] == rec["op"] else ""))
        # surface value (top, arrow to surface)
        ts = rec["T_surf"] if rec else None
        sd = rec["surf_std"] if rec else None
        self.create_text(W / 2, 14, text="T surface (°C)", font=("Consolas", 12, "bold"))
        self.create_rectangle(W / 2 - 80, 26, W / 2 + 80, 54, fill="#f4f4f4", outline="#666")
        self.create_text(W / 2, 40, font=("Consolas", 13, "bold"),
                         text=_f(ts, 3) + (f" ± {sd:.3f}" if sd is not None and sd == sd else ""))
        self.create_line(W / 2, 54, W / 2, top, arrow=tk.LAST, width=2)
        # TC positions: depth scaled to block height (max depth = bottom - 5%)
        dmax = max((abs(s["depth"]) for s in self.surface), default=1) / 0.9
        for i, s in enumerate(self.surface):
            y = top + abs(s["depth"]) / dmax * cal_h
            side_left = i % 2 == 0
            x_in = (bx0 + bx1) / 2
            x_lab = bx0 - 20 if side_left else bx1 + 20
            self.create_line(bx0 if side_left else bx1, y, x_in, y, width=3, fill="#222")
            self.create_oval(x_in - 4, y - 4, x_in + 4, y + 4, fill="white")
            v = rec["tc"].get(s["ch"]) if rec else None
            self.create_line(x_lab, y, bx0 if side_left else bx1, y, fill="#555")
            self.create_text(x_lab + (-4 if side_left else 4), y - 8,
                             anchor="e" if side_left else "w",
                             font=("Consolas", 11, "bold"),
                             text=f"{s['label']}: {_f(v)} C")
            self.create_text(x_lab + (-4 if side_left else 4), y + 9,
                             anchor="e" if side_left else "w", fill="#444",
                             font=("Consolas", 8),
                             text=f"ch {s['ch']}  x={s['depth']:g} mm")