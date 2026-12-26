"""Persistent JSON settings store (`data/settings.json`)."""
import copy
import datetime
import json
import os

DATA_DIR = os.environ.get("STUDIO_DATA", os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data")))
SCREEN_IDS = ("clock", "flights", "radar", "messages", "images", "video")

DEFAULT_SETTINGS = {
    "brightness": 75,
    "transition": "slide",
    "quiet_hours": {"enabled": False, "start": "23:00", "end": "07:00"},
    "hosts": [],
    "playlist": [
        {"id": "clock", "enabled": True, "duration": 12},
        {"id": "flights", "enabled": True, "duration": 16},
        {"id": "radar", "enabled": True, "duration": 14},
        {"id": "messages", "enabled": True, "duration": 14},
        {"id": "images", "enabled": False, "duration": 12},
        {"id": "video", "enabled": False, "duration": 12},
    ],
    "clock": {
        "format_24h": False,
        "show_date": True,
        "show_seconds_bar": True,
        "color": "#FFFFFF",
        "accent": "#5AC3FF",
    },
    "messages": {
        "active_id": "welcome",
        "cycle": False,
        "items": [
            {
                "id": "welcome",
                "title": "FLIGHTWALL STUDIO",
                "text": "Welcome to FlightWall Studio! Edit this text or upload images & short clips in the dashboard.",
                "mode": "scroll",
                "color": "#FFFFFF",
                "accent": "#FFAA14",
                "align": "center",
                "speed": 30,
                "border": True,
            },
            {
                "id": "ready",
                "title": "STATUS",
                "text": "Cleared for takeoff! All systems green.",
                "mode": "static",
                "color": "#3CE16E",
                "accent": "#5AC3FF",
                "align": "center",
                "speed": 28,
                "border": True,
            },
        ],
    },
    "images": {"active_id": "", "slideshow": True, "slide_seconds": 8, "fit": "cover"},
    "video": {"active_id": "", "loop": True},
    "flights": {
        "lat": 40.6892,
        "lon": -74.0445,
        "radius_miles": 15,
        "demo_mode": True,
        "tracked": ["UAL123", "DAL402"],
        "min_alt": 0,
        "max_alt": 50000,
        "military_only": False,
        "airline_filter": "",
        "fields": {"route": True, "aircraft": True, "altitude": True, "speed": True, "distance": True},
    },
}


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


class ConfigStore:
    def __init__(self, data_dir: str = DATA_DIR):
        self.data_dir = data_dir
        os.makedirs(self.data_dir, exist_ok=True)
        self.path = os.path.join(self.data_dir, "settings.json")
        self.settings = self._load()

    def _load(self) -> dict:
        seed = copy.deepcopy(DEFAULT_SETTINGS)
        cfg_path = os.path.join(self.data_dir, "config.json")
        if not os.path.exists(self.path) and os.path.exists(cfg_path):
            try:
                with open(cfg_path, encoding="utf-8") as f:
                    cfg = json.load(f)
                if "lat" in cfg and "lon" in cfg:
                    seed["flights"]["lat"] = float(cfg["lat"])
                    seed["flights"]["lon"] = float(cfg["lon"])
                    seed["flights"]["demo_mode"] = False
                if isinstance(cfg.get("hosts"), list):
                    seed["hosts"] = [str(h) for h in cfg["hosts"]]
            except (OSError, ValueError):
                pass
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    seed = deep_merge(seed, json.load(f))
            except (OSError, ValueError):
                pass
        seed["playlist"] = self._normalize_playlist(seed.get("playlist"))
        return seed

    @staticmethod
    def _normalize_playlist(items) -> list[dict]:
        by_id = {p["id"]: copy.deepcopy(p) for p in DEFAULT_SETTINGS["playlist"]}
        ordered, seen = [], set()
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                sid = item.get("id")
                if sid in by_id and sid not in seen:
                    seen.add(sid)
                    entry = by_id[sid]
                    entry["enabled"] = bool(item.get("enabled", entry["enabled"]))
                    entry["duration"] = max(4, min(120, int(item.get("duration", entry["duration"]))))
                    ordered.append(entry)
        for sid in SCREEN_IDS:
            if sid not in seen:
                ordered.append(by_id[sid])
        return ordered

    def save(self):
        self.settings["playlist"] = self._normalize_playlist(self.settings.get("playlist"))
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.settings, f, indent=2)
        os.replace(tmp, self.path)

    def is_quiet_hours(self, now: datetime.datetime | None = None) -> bool:
        qh = self.settings.get("quiet_hours") or {}
        if not qh.get("enabled"):
            return False
        s_str, e_str = qh.get("start", "23:00"), qh.get("end", "07:00")
        if s_str == e_str:
            return False
        try:
            sh, sm = map(int, s_str.split(":"))
            eh, em = map(int, e_str.split(":"))
        except ValueError:
            return False
        now = now or datetime.datetime.now()
        cur = now.hour * 60 + now.minute
        sm_t, em_t = sh * 60 + sm, eh * 60 + em
        return (sm_t <= cur < em_t) if sm_t < em_t else (cur >= sm_t or cur < em_t)
