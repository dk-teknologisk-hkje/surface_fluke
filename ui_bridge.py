"""Thread-safe bridge between worker threads and the Tk main thread.

- log(msg)        : any thread -> console text
- call_in_gui(fn) : any thread -> run fn on the GUI thread (non-blocking)
- yesno(prompt, default=True) / ask_run(highest) : prompts. Run directly on
  the GUI thread; from other threads they are queued and the caller blocks
  until the user answers.
The GUI calls bind(...) once, then pump() every ~50 ms via Tk's after().
"""

import queue
import threading


class UIBridge:
    def __init__(self):
        self.q = queue.Queue()
        self._gui_ident = None
        self.log_sink = print          # replaced by the GUI console writer
        self.yesno_handler = None      # fn(prompt, default) -> bool
        self.run_handler = None        # fn(highest) -> int | None

    # ---------- setup (GUI thread) ----------
    def bind(self, log_sink, yesno_handler, run_handler):
        self._gui_ident = threading.get_ident()
        self.log_sink = log_sink
        self.yesno_handler = yesno_handler
        self.run_handler = run_handler

    def _on_gui(self):
        return threading.get_ident() == self._gui_ident

    # ---------- fire-and-forget ----------
    def log(self, msg):
        if self._on_gui():
            self.log_sink(str(msg))
        else:
            self.q.put(("log", str(msg)))

    def call_in_gui(self, fn):
        if self._on_gui():
            fn()
        else:
            self.q.put(("call", fn))

    # ---------- blocking prompts ----------
    def _ask(self, fn, *args):
        if self._on_gui():
            return fn(*args)
        done = threading.Event()
        box = {}
        self.q.put(("ask", fn, args, box, done))
        done.wait()
        return box.get("result")

    def yesno(self, prompt, default=True):
        return bool(self._ask(self.yesno_handler, prompt, default))

    def ask_run(self, highest):
        """Returns run number (int), or None meaning 'reuse highest'."""
        return self._ask(self.run_handler, highest)

    # ---------- GUI-thread pump ----------
    def pump(self):
        while True:
            try:
                item = self.q.get_nowait()
            except queue.Empty:
                return
            kind = item[0]
            try:
                if kind == "log":
                    self.log_sink(item[1])
                elif kind == "call":
                    item[1]()
                elif kind == "ask":
                    _, fn, args, box, done = item
                    try:
                        box["result"] = fn(*args)
                    finally:
                        done.set()
            except Exception as e:
                self.log_sink(f"  [ui error] {e}")