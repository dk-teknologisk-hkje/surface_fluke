"""Fluke 1586A Super-DAQ reader (USB virtual COM port).

Robustness features for long unattended runs:
  - configure() aborts any half-finished scan and clears status/buffers.
  - read_scan() flushes stale bytes and RAISES on empty/short replies so the
    caller's reconnect logic can recover instead of silently logging NaN.
  - clear_memory() sends *CLS only (firmware 1.01 has no data-memory clear).
"""

import time
import serial
from config import get_channels

TERM = "\r\n"

PARITY_MAP = {"N": serial.PARITY_NONE, "E": serial.PARITY_EVEN, "O": serial.PARITY_ODD}
STOPBITS_MAP = {"1": serial.STOPBITS_ONE, "2": serial.STOPBITS_TWO}
DATABITS_MAP = {"7": serial.SEVENBITS, "8": serial.EIGHTBITS}


class Fluke1586A:
    def __init__(self, cfg):
        self.cfg = cfg
        self.ser = None
        self.channels = get_channels(cfg)            # [(ch, label), ...]
        self.scan_channels = [c for c, _ in self.channels]
        self.unit = cfg["fluke_measurement"].get("unit", "C")
        self.decimals = cfg["fluke_measurement"].getint("decimals", 3)
        self._read_count = 0
        # clear instrument scan memory every N reads (0 = never).
        # NOTE: firmware 1.01 has no data-memory clear command, so this only
        # sends *CLS. Leave at 0 unless you have a firmware that supports it.
        self.mem_clear_every = cfg["fluke_measurement"].getint(
            "mem_clear_every", 0)
        self.connect()

    # ---------- connection ----------
    def connect(self):
        c = self.cfg["fluke_connection"]
        self.ser = serial.Serial(
            port=c.get("port"),
            baudrate=c.getint("baudrate"),
            bytesize=DATABITS_MAP[c.get("databits", "8")],
            parity=PARITY_MAP[c.get("parity", "N").upper()],
            stopbits=STOPBITS_MAP[c.get("stopbits", "1")],
            timeout=c.getfloat("timeout", 10),
        )
        time.sleep(0.2)
        self.ser.reset_input_buffer()
        self.ser.reset_output_buffer()

    def reconnect(self):
        try:
            self.ser.close()
        except Exception:
            pass
        self.connect()
        self.configure()

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass

    # ---------- low level ----------
    def write(self, cmd):
        self.ser.write((cmd + TERM).encode("ascii"))

    def query(self, cmd):
        self.write(cmd)
        return self.ser.readline().decode("ascii", errors="replace").strip()

    # ---------- high level ----------
    def identify(self):
        return self.query("*IDN?")

    def configure(self):
        """Minimal setup. Thermocouple type, coefficients, reference junction,
        unit and line frequency are set MANUALLY on the instrument.
        Only: clear state, set speed (optional), define the scan list."""
        meas = self.cfg["fluke_measurement"]
        self.write("*CLS")
        self.write("ABORt")
        time.sleep(0.3)
        self.ser.reset_input_buffer()
        self.ser.reset_output_buffer()

        speed = meas.get("speed", "").strip().upper()
        if speed:                                   # empty = leave as is
            for ch, _ in self.channels:
                self.write(f"SENSe:TEMPerature:SPEed {speed},(@{ch})")

        chan_str = "(@" + ",".join(self.scan_channels) + ")"
        self.write(f"ROUTe:SCAN {chan_str}")
        time.sleep(0.2)

    def clear_memory(self):
        """No usable data-memory clear on this firmware (1.01).
        *CLS clears status/errors only, which is still worth doing."""
        try:
            self.write("*CLS")
        except Exception:
            pass

    def read_scan(self):
        """Trigger one scan and return dict {channel: value}.
        Raises IOError on a bad/empty reply so the caller can reconnect."""
        # Flush any stale bytes so we stay in sync with the instrument.
        self.ser.reset_input_buffer()

        resp = self.query("READ?")
        if not resp:
            raise IOError("Fluke: empty response to READ?")

        tokens = [t.strip() for t in resp.split(",") if t.strip() != ""]
        if len(tokens) < len(self.scan_channels):
            raise IOError(f"Fluke: short response ({len(tokens)} of "
                          f"{len(self.scan_channels)} channels): {resp!r}")

        out = {}
        for i, ch in enumerate(self.scan_channels):
            try:
                out[ch] = float(tokens[i])
            except ValueError:
                out[ch] = float("nan")

        # Periodic housekeeping (only *CLS on this firmware).
        self._read_count += 1
        if self.mem_clear_every and self._read_count % self.mem_clear_every == 0:
            self.clear_memory()

        return out