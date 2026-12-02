"""Run numbering and tab-delimited data file writing."""

import os
import re
from datetime import datetime

RUN_RE = re.compile(r"run_(\d+)(?:_ref|_surfcalref)?\.txt$", re.IGNORECASE)


def _fmt(v, d=3):
    try:
        if v is None or (isinstance(v, float) and v != v):
            return "NaN"
        return f"{float(v):.{d}f}"
    except (TypeError, ValueError):
        return "NaN"


class DataLogger:
    def __init__(self, data_folder, channels):
        self.data_folder = data_folder
        self.channels = channels            # [(ch, label), ...] all channels
        self.file = self.filepath = self.run_no = None
        self.created_files = []
        os.makedirs(self.data_folder, exist_ok=True)

    def highest_run(self):
        hi = 0
        for name in os.listdir(self.data_folder):
            m = RUN_RE.search(name)
            if m:
                hi = max(hi, int(m.group(1)))
        return hi

    def _make_filename(self, run_no):
        ts = datetime.now().strftime("%Y-%m-%d_%H%M")
        return os.path.join(self.data_folder, f"{ts}_run_{run_no:04d}_SurfCalRef.txt")

    def _open(self):
        self.file = open(self.filepath, "w", encoding="utf-8", buffering=1)
        self.created_files.append(self.filepath)
        cols = ["Datetime", "ramping", "T_goal_set", "T_goal", "setpoint_active",
                "PV", "ramp_Cmin", "power_pct", "T_surface", "fit_std",
                "T_surface_std", "T_surface_u", "trend_Cmin", "n_used", "TC_error"]
        cols += [f"{lb}(ch{ch})" for ch, lb in self.channels]
        self.file.write("# " + "\t".join(cols) + "\n")

    def open_run(self, run_no):
        self.close()
        self.run_no = run_no
        self.created_files = []
        self.filepath = self._make_filename(run_no)
        self._open()
        return self.filepath

    def rollover(self):
        self.close()
        self.filepath = self._make_filename(self.run_no)
        self._open()
        return self.filepath

    def write_row(self, rec):
        if not self.file:
            return
        p = [rec["ts"].strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
             "1" if rec["ramping"] else "0",
             _fmt(rec["sp_goal"]), _fmt(rec["T_goal"]),
             _fmt(rec["sp_active"]), _fmt(rec["pv"]), _fmt(rec["ramp"]),
             _fmt(rec["op"], 1), _fmt(rec["T_surf"]), _fmt(rec["fit_std"]),
             _fmt(rec["surf_std"]), _fmt(rec["u_surf"]), _fmt(rec["trend"]),
             str(rec["n_used"]), str(int(rec["TC_error"]))]
        p += [_fmt(rec["tc"].get(ch)) for ch, _ in self.channels]
        self.file.write("\t".join(p) + "\n")

    def close(self):
        if self.file:
            try:
                self.file.close()
            except Exception:
                pass
        self.file = None

    def delete_current(self):
        self.close()
        if self.filepath and os.path.exists(self.filepath):
            try:
                os.remove(self.filepath)
            except Exception:
                pass
            self.created_files = [f for f in self.created_files
                                  if f != self.filepath]