"""Trace plot + T(x) fit plot (GUI thread only)."""

import tkinter as tk
from datetime import timedelta
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import (FigureCanvasTkAgg,
                                               NavigationToolbar2Tk)

TC_COLORS = ["tab:blue", "tab:green", "tab:orange", "tab:purple", "tab:brown"]
WINDOWS = {"30 min": 30 * 60, "2 h": 2 * 3600, "All": None}


class GuiPlot:
    """Trace: surface TCs, T_surface, PV, T_goal(set), T_heater."""

    def __init__(self, parent, surface, heater):
        self.surface, self.heater = surface, heater
        self.mode, self.from_index, self.window_s = "off", 0, None
        self.ylim, self._hist = None, []
        self.fig = Figure(figsize=(8, 4), dpi=100)
        self.ax = self.fig.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.fig, master=parent)
        self.canvas.get_tk_widget().pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        bar = tk.Frame(parent)
        bar.pack(side=tk.BOTTOM, fill=tk.X)
        NavigationToolbar2Tk(self.canvas, bar).update()
        self._empty()

    def _empty(self):
        self.ax.clear()
        self.ax.set_xlabel("Time")
        self.ax.set_ylabel("Temperature (°C)")
        self.ax.grid(True, alpha=0.3)
        self.canvas.draw_idle()

    def set_ylim(self, ylim, hist):
        self.ylim = ylim
        self.redraw(hist)

    def set_window(self, label):
        self.window_s = WINDOWS.get(label)
        self.redraw(self._hist)

    def reset_from_now(self, hist):
        self.from_index = len(hist)
        self.redraw(hist)

    def set_mode(self, mode, hist, from_now=False):
        self.mode = mode
        if mode == "off":
            self._empty()
            return
        self.from_index = len(hist) if from_now else 0
        self.redraw(hist)

    def redraw(self, hist):
        self._hist = hist
        if self.mode == "off":
            return
        d = hist[self.from_index:]
        if d and self.window_s:
            cut = d[-1]["ts"] - timedelta(seconds=self.window_s)
            d = [r for r in d if r["ts"] >= cut]
        if not d:
            return
        t = [r["ts"] for r in d]
        ax = self.ax
        ax.clear()
        ax.plot(t, [r["sp_goal"] for r in d], color="grey", ls="--",
                label="T_goal set")                       # 1) was solid black
        ax.plot(t, [r["sp_active"] for r in d], "k-",
                label="SPact")                            # 1) was grey dashed
        ax.plot(t, [r["pv"] for r in d], color="orange", ls="--",
                label="PV")                               # 2) same colour as heater, dashed
        ax.plot(t, [r["T_surf"] for r in d], color="red", ls="-", lw=2.5,
                label="T surface")                        # 3) solid blue
        if self.heater:
            ax.plot(t, [r["T_heater"] for r in d], color="orange",
                    ls=":", label="T heater")
        # (TC1-TC4 loop removed)
        ax.set_xlabel("Time")
        ax.set_ylabel("Temperature (°C)")
        ax.legend(loc="upper left", fontsize=7)
        ax.grid(True, alpha=0.3)
        if self.ylim:
            ax.set_ylim(*self.ylim)
        self.fig.autofmt_xdate()
        self.fig.tight_layout()
        self.canvas.draw_idle()


class FitPlot:
    """T(x) for the latest n fits; newest bold."""

    def __init__(self, parent):
        self.fig = Figure(figsize=(8, 4), dpi=100)
        self.ax = self.fig.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.fig, master=parent)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        self.active = False

    def refresh(self, app):
        if not self.active or not app.fit_hist:
            return
        ax = self.ax
        ax.clear()
        h = list(app.fit_hist)
        for i, f in enumerate(h):
            last = i == len(h) - 1
            al = 1.0 if last else 0.15 + 0.4 * i / max(1, len(h))
            ax.plot(f["x"], f["T"], "o", color="tab:blue", alpha=al,
                    ms=7 if last else 4)
            if f["a"] == f["a"] and f["n"] >= 2:
                xs = [min(f["x"]), 0]
                ax.plot(xs, [f["a"] + f["b"] * x for x in xs], "-",
                        color="tab:red" if last else "grey", alpha=al,
                        lw=2 if last else 1)
            ax.plot([0], [f["a"]], "s", color="k", alpha=al,
                    ms=8 if last else 4)
        ax.axvline(0, color="grey", lw=0.5)
        ax.set_xlabel("Depth x (mm), surface = 0")
        ax.set_ylabel("Temperature (°C)")
        ax.set_title(f"T(x): latest {len(h)} fit(s); square = T surface")
        ax.grid(True, alpha=0.3)
        self.canvas.draw_idle()