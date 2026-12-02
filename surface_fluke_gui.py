"""Surface Temperature Calibrator - GUI (Windows).  python surface_fluke_gui.py"""

import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

from config import load_config
from ui_bridge import UIBridge
from controller import App
from gui_plot import GuiPlot, FitPlot, WINDOWS
from schematic import Schematic

FS, FS_CONSOLE = 11, 10
FONT, FONT_B = ("Consolas", FS), ("Consolas", FS, "bold")


def _f(v, d=2):
    try:
        return "NaN" if v is None or v != v else f"{float(v):.{d}f}"
    except (TypeError, ValueError):
        return "NaN"


class GuiApp:
    MAX_LINES = 2000

    def __init__(self, root, cfg):
        self.root = root
        self.ui = UIBridge()
        self.app = App(cfg, self.ui)
        self._closing = False
        a = self.app
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{sw // 2}x{sh - 80}+{sw // 2}+0")
        root.minsize(700, 650)
        root.title("Surface Temperature Calibrator" +
                   ("  -  *** TEST MODE ***" if a.test_mode else ""))
        root.option_add("*Font", FONT)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=5)
        root.rowconfigure(1, weight=0)
        root.rowconfigure(2, weight=4)

        # ----- tabs -----
        self.nb = ttk.Notebook(root)
        self.nb.grid(row=0, column=0, sticky="nsew")
        t1, t2, t3 = tk.Frame(self.nb), tk.Frame(self.nb), tk.Frame(self.nb)
        self.nb.add(t1, text="Trace")
        self.nb.add(t2, text="T(x) fit")
        self.nb.add(t3, text="Schematic")
        self._scale_bar(t1)
        a.plot = GuiPlot(t1, a.surface, a.heater)
        self.fitplot = FitPlot(t2)
        self.schem = Schematic(t3, a.surface, a.heater)
        self.schem.pack(fill=tk.BOTH, expand=True)
        a.views = [self.fitplot, self.schem]
        self.nb.bind("<<NotebookTabChanged>>", self._tab)
        a.on_plot_fit = lambda: self.nb.select(1)

        self._controls()
        self._console()
        self.ui.bind(self._log, self._yesno, self._ask_run)
        a.on_quit = self.on_close
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        a.startup()
        a.start_sampler()
        a.handle_command("plot live")
        self._last_plot = self._last_mirror = time.time()
        root.after(100, self._tick)

    # ---------- layout ----------
    def _scale_bar(self, parent):
        b = tk.Frame(parent)
        b.pack(side=tk.BOTTOM, fill=tk.X)
        self.y_auto = tk.BooleanVar(value=True)
        tk.Checkbutton(b, text="Auto Y", variable=self.y_auto,
                       command=self._apply_scale).pack(side=tk.LEFT)
        tk.Label(b, text="Y min").pack(side=tk.LEFT)
        self.e_ymin = tk.Entry(b, width=7)
        self.e_ymin.pack(side=tk.LEFT)
        tk.Label(b, text="Y max").pack(side=tk.LEFT)
        self.e_ymax = tk.Entry(b, width=7)
        self.e_ymax.pack(side=tk.LEFT)
        tk.Button(b, text="Apply", command=self._apply_scale).pack(side=tk.LEFT, padx=3)

    def _apply_scale(self):
        ylim = None
        if not self.y_auto.get():
            try:
                lo, hi = float(self.e_ymin.get()), float(self.e_ymax.get())
                if lo >= hi:
                    raise ValueError
                ylim = (lo, hi)
            except ValueError:
                self.app.say("  Y scale: enter numeric Y min < Y max.")
                return
        with self.app._lock:
            self.app.plot.set_ylim(ylim, self.app.history)

    def _controls(self):
        c = tk.Frame(self.root, bd=1, relief=tk.GROOVE)
        c.grid(row=1, column=0, sticky="ew")
        a = self.app
        self.v_status, self.v_tc = tk.StringVar(), tk.StringVar()
        self.v_surf, self.v_seq = tk.StringVar(), tk.StringVar(value="Seq: -")
        self.v_save, self.v_flags = tk.StringVar(value="Saving: -"), tk.StringVar()
        top = tk.Frame(c)
        top.pack(fill=tk.X, padx=(4, 12))
        tk.Label(top, textvariable=self.v_surf, font=("Consolas", FS + 3, "bold"),
                 anchor="w").pack(side=tk.LEFT)
        tk.Label(top, textvariable=self.v_flags, fg="red",
                 font=FONT_B).pack(side=tk.RIGHT)
        for v, f in ((self.v_status, FONT_B), (self.v_tc, FONT),
                     (self.v_seq, FONT), (self.v_save, FONT)):
            tk.Label(c, textvariable=v, anchor="w", font=f).pack(
                fill=tk.X, padx=(4, 12))

        r1 = tk.Frame(c)
        r1.pack(fill=tk.X, padx=4, pady=2)
        tk.Label(r1, text="T_goal").pack(side=tk.LEFT)
        self.e_sp = tk.Entry(r1, width=6)
        self.e_sp.pack(side=tk.LEFT)
        tk.Button(r1, text="Set", command=lambda: self._cmd("sp", self.e_sp)
                  ).pack(side=tk.LEFT, padx=2)
        tk.Label(r1, text=" Ramp to").pack(side=tk.LEFT)
        self.e_tgt = tk.Entry(r1, width=6)
        self.e_tgt.pack(side=tk.LEFT)
        tk.Label(r1, text="at").pack(side=tk.LEFT)
        self.e_rate = tk.Entry(r1, width=5)
        self.e_rate.insert(0, "5")
        self.e_rate.pack(side=tk.LEFT)
        tk.Label(r1, text="C/min").pack(side=tk.LEFT)
        tk.Button(r1, text="Ramp", command=self._ramp).pack(side=tk.LEFT, padx=2)
        tk.Button(r1, text="Stop ramp",
                  command=lambda: a.handle_command("sstop")).pack(side=tk.LEFT)
        tk.Button(r1, text="Exit", bg="#ffb0b0", command=self.on_close
                  ).pack(side=tk.RIGHT, padx=(2, 8))

        r2 = tk.Frame(c)
        r2.pack(fill=tk.X, padx=4, pady=1)
        tk.Label(r2, text="PV_factor").pack(side=tk.LEFT)
        self.e_m = tk.Entry(r2, width=6)
        self.e_m.pack(side=tk.LEFT)
        tk.Button(r2, text="Set", command=lambda: self._cmd("PV_factor", self.e_m)
                  ).pack(side=tk.LEFT, padx=2)
        tk.Button(r2, text="PV_factor auto",
                  command=lambda: a.handle_command("PV_factor auto")).pack(side=tk.LEFT)
        tk.Button(r2, text="Heater ON", bg="#b0ffb0",
                  command=lambda: a.handle_command("on")).pack(side=tk.LEFT, padx=(10, 2))
        tk.Button(r2, text="Heater OFF", bg="#ffb0b0",
                  command=lambda: a.handle_command("off")).pack(side=tk.LEFT)

        r3 = tk.Frame(c)
        r3.pack(fill=tk.X, padx=4, pady=(1, 3))
        self.b_save = tk.Button(r3, text="Save", width=9, command=self._toggle_save)
        self.b_save.pack(side=tk.LEFT)
        for txt, cmd in (("Run seq...", "seq"), ("Next step", "next sp"),
                         ("Cancel seq", "cancel seq")):
            tk.Button(r3, text=txt, command=lambda c_=cmd: a.handle_command(c_)
                      ).pack(side=tk.LEFT, padx=(4 if txt[0] == "R" else 0, 0))
        tk.Label(r3, text=" Plot").pack(side=tk.LEFT)
        self.cb_mode = ttk.Combobox(r3, values=["off", "snapshot", "live"], width=8,
                                    state="readonly")
        self.cb_mode.set("live")
        self.cb_mode.pack(side=tk.LEFT)
        self.cb_mode.bind("<<ComboboxSelected>>",
                          lambda e: a.handle_command("plot " + self.cb_mode.get()))
        tk.Label(r3, text=" Window").pack(side=tk.LEFT)
        self.cb_win = ttk.Combobox(r3, values=list(WINDOWS), width=7, state="readonly")
        self.cb_win.set("All")
        self.cb_win.pack(side=tk.LEFT)
        self.cb_win.bind("<<ComboboxSelected>>",
                         lambda e: a.plot.set_window(self.cb_win.get()))
        tk.Button(r3, text="From now", command=self._from_now).pack(side=tk.LEFT, padx=2)

    def _console(self):
        f = tk.Frame(self.root)
        f.grid(row=2, column=0, sticky="nsew")
        f.rowconfigure(0, weight=1)
        f.columnconfigure(0, weight=1)
        self.txt = tk.Text(f, height=6, state="disabled", wrap="word",
                           font=("Consolas", FS_CONSOLE), bg="#fafafa")
        sb = tk.Scrollbar(f, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        self.txt.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        ef = tk.Frame(f)
        ef.grid(row=1, column=0, columnspan=2, sticky="ew")
        tk.Label(ef, text=">").pack(side=tk.LEFT)
        self.entry = tk.Entry(ef, font=("Consolas", FS_CONSOLE))
        self.entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.entry.bind("<Return>", self._on_enter)
        self.entry.bind("<Up>", self._hist_up)
        self.entry.bind("<Down>", self._hist_down)
        self.entry.focus_set()
        self.cmd_hist, self.hpos = [], 0

    # ---------- console ----------
    def _log(self, msg):
        self.txt.configure(state="normal")
        self.txt.insert("end", msg + "\n")
        n = int(self.txt.index("end-1c").split(".")[0])
        if n > self.MAX_LINES:
            self.txt.delete("1.0", f"{n - self.MAX_LINES}.0")
        self.txt.configure(state="disabled")
        self.txt.see("end")

    def _on_enter(self, _e):
        cmd = self.entry.get().strip()
        self.entry.delete(0, "end")
        if cmd:
            self.cmd_hist.append(cmd)
            self.hpos = len(self.cmd_hist)
            self._log("> " + cmd)
            self.app.handle_command(cmd)

    def _hist_up(self, _e):
        if self.cmd_hist and self.hpos > 0:
            self.hpos -= 1
            self.entry.delete(0, "end")
            self.entry.insert(0, self.cmd_hist[self.hpos])

    def _hist_down(self, _e):
        self.entry.delete(0, "end")
        if self.hpos < len(self.cmd_hist) - 1:
            self.hpos += 1
            self.entry.insert(0, self.cmd_hist[self.hpos])
        else:
            self.hpos = len(self.cmd_hist)

    # ---------- dialogs ----------
    def _yesno(self, prompt, default=True):
        return messagebox.askyesno("Confirm", prompt,
                                   default="yes" if default else "no")

    def _ask_run(self, highest):
        default = highest + 1
        while True:
            ans = simpledialog.askstring(
                "Run number",
                f"Latest run no is {highest:04d}.\ny = new run ({default:04d}), "
                f"n = reuse {max(highest, 1):04d}, or enter a number:",
                initialvalue="y", parent=self.root)
            if ans is None:
                return default
            ans = ans.strip().lower()
            if ans in ("", "y", "yes"):
                return default
            if ans in ("n", "no"):
                return None
            try:
                return int(ans)
            except ValueError:
                messagebox.showwarning("Run number", "Not a valid number.")

    # ---------- handlers ----------
    def _cmd(self, name, entry):
        v = entry.get().strip()
        if v:
            self.app.handle_command(f"{name} {v}")

    def _ramp(self):
        t, r = self.e_tgt.get().strip(), self.e_rate.get().strip()
        if t and r:
            self.app.handle_command(f"sramp {t} {r}")

    def _toggle_save(self):
        self.app.handle_command("stopsave" if self.app.saving else "save")

    def _from_now(self):
        with self.app._lock:
            self.app.plot.reset_from_now(self.app.history)

    def _tab(self, _e=None):
        self.fitplot.active = self.nb.index(self.nb.select()) == 1
        self.app.plot_tick() if self.fitplot.active else None

    # ---------- tick ----------
    def _tick(self):
        if self._closing:
            return
        now = time.time()
        self.ui.pump()
        self._update_status()
        if now - self._last_plot >= self.app.plot_interval:
            self._last_plot = now
            self.app.plot_tick()
        if (self.app.mirror_interval > 0
                and now - self._last_mirror >= self.app.mirror_interval):
            self._last_mirror = now
            self.app.mirror_tick()
        self.root.after(100, self._tick)

    def _update_status(self):
        a = self.app
        st = a.get_status()
        r = st["rec"]
        if r:
            sd = r["surf_std"]
            self.v_surf.set(
                f"T surf {_f(r['T_surf'], 3)} ± {_f(sd, 3)}  "
                f"fit sd {_f(r['fit_std'], 3)}  u_surf {_f(r['u_surf'], 3)}  "
                f"trend {_f(r['trend'], 3)} C/min  n={r['n_used']}")
            self.v_status.set(
                f"{r['ts'].strftime('%H:%M:%S')}  "
                f"T_goal {_f(st['goal'], 1)}  T_goal(PV) {_f(r['T_goal'], 1)}  "
                f"SPact {_f(r['sp_active'], 0)}  PV {_f(r['pv'], 1)}  "
                f"Power {_f(r['op'], 1)}% (limit {st['limit']:.0f}%)  "
                f"T_heater {_f(r['T_heater'], 1)}")
            self.v_tc.set("  ".join(f"{s['label']} {_f(r['tc'][s['ch']])}"
                                    for s in a.surface))
        self.v_seq.set(f"Seq: T_goal set {_f(st['goal'], 1)} C | m={st['m']:.3f} | "
                       f"{st['seq']}")
        path = a.logger.filepath if st["saving"] else None
        self.v_save.set(f"Saving: {path}" if path else "Saving: -")
        flags = [x for x, on in (("TEST", st["test"]), ("RAMP", st["ramp_active"]),
                                 ("REC", st["saving"]), ("AUTOTUNE", st["autotune"]),
                                 ("HEATER WARN", st["warn"]),
                                 ("HEATER LOCKED", st["locked"]),
                                 ("TC ERR", bool(r and r["TC_error"]))) if on]
        self.v_flags.set(" ".join(flags))
        self.b_save.configure(text="Stop save" if st["saving"] else "Save",
                              bg="#ffb0b0" if st["saving"] else self.root.cget("bg"))
        if self.cb_mode.get() != st["plot_mode"]:
            self.cb_mode.set(st["plot_mode"])

    def on_close(self):
        if self._closing:
            return
        a = self.app
        if a.seq and a.seq.active:
            if not messagebox.askyesno("Quit", "A sequence is running. Cancel it "
                                       "and quit?", default="no"):
                return
            a.seq.active = False
            a.ramp.stop()
        if a.saving and not messagebox.askyesno(
                "Quit", "Data is being saved. Stop saving and quit?", default="no"):
            return
        self._closing = True
        try:
            a.shutdown()
        finally:
            self.root.destroy()


def main():
    cfg = load_config()
    root = tk.Tk()
    GuiApp(root, cfg)
    root.mainloop()


if __name__ == "__main__":
    main()