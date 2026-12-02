"""
Diagnostic logging for the Carbolite + Fluke project.

Writes a timestamped log to the log folder. Thread-safe: both the sampler
thread and the command thread may call it.

Log levels used: INFO, WARN, ERROR, COMMS.
"""

import os
import threading
from datetime import datetime


class DiagLog:
    def __init__(self, folder, prefix="carbolite_fluke"):
        self.folder = folder
        self.lock = threading.Lock()
        os.makedirs(self.folder, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        self.path = os.path.join(self.folder, f"{prefix}_{ts}.log")
        self.file = open(self.path, "a", encoding="utf-8", buffering=1)
        self._write("INFO", "=== diagnostic log started ===")

    def _write(self, level, msg):
        line = (f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]}  "
                f"[{level:<5}] {msg}")
        with self.lock:
            try:
                self.file.write(line + "\n")
            except Exception:
                pass

    def info(self, msg):
        self._write("INFO", msg)

    def warn(self, msg):
        self._write("WARN", msg)

    def error(self, msg):
        self._write("ERROR", msg)

    def comms(self, msg):
        """Communication-specific events (reads, retries, reconnects)."""
        self._write("COMMS", msg)

    def close(self):
        self._write("INFO", "=== diagnostic log closed ===")
        with self.lock:
            try:
                self.file.close()
            except Exception:
                pass