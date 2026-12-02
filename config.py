"""Configuration + persistent state for the Surface Calibrator."""

import os
import configparser

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(SCRIPT_DIR, "config.ini")
STATE_FILE = os.path.join(SCRIPT_DIR, "state.ini")


def load_config(path=CONFIG_FILE):
    cfg = configparser.ConfigParser(inline_comment_prefixes=("#",))
    if not cfg.read(path):
        raise FileNotFoundError(f"Could not read config file: {path}")
    return cfg


def get_channels(cfg):
    """Enabled channels only, as [(channel, label), ...]. The heater channel
    is always kept (protection). Disabled channels are not scanned."""
    out = []
    for sec in cfg.sections():
        if sec.lower().startswith("channel_"):
            s = cfg[sec]
            heater = s.get("role", "").strip().lower() == "heater"
            if not heater and not s.getboolean("enabled", True):
                continue
            ch = sec.split("_", 1)[1]
            out.append((ch, s.get("label", f"Ch {ch}")))
    out.sort(key=lambda x: int(x[0]))
    return out


def get_sensors(cfg):
    """Return (heater, surface): heater is a sensor dict or None, surface is a
    list of sensor dicts. Dict: ch, label, depth, coef=(c0,c1,c2,c3)."""
    heater, surface = None, []
    for ch, label in get_channels(cfg):
        s = cfg[f"channel_{ch}"]
        d = {"ch": ch, "label": label,
             "depth": s.getfloat("depth_mm", 0.0),
             "u_cal": s.getfloat("u_cal", 0.0),
             "coef": tuple(s.getfloat(f"c{i}", 0.0) for i in range(4))}
        if s.get("role", "").strip().lower() == "heater":
            heater = d
        else:
            surface.append(d)
    return heater, surface


def resolve_path(path):
    path = path.strip()
    return path if os.path.isabs(path) else os.path.normpath(
        os.path.join(SCRIPT_DIR, path))


# ---------- persistent state (PV_factor) ----------
def load_state():
    st = configparser.ConfigParser()
    st.read(STATE_FILE)
    return st["state"] if st.has_section("state") else {}


def save_state(**kv):
    st = configparser.ConfigParser()
    st.read(STATE_FILE)
    if not st.has_section("state"):
        st.add_section("state")
    for k, v in kv.items():
        st["state"][k] = str(v)
    with open(STATE_FILE, "w") as f:
        st.write(f)