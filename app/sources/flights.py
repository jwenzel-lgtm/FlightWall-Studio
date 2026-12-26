"""Overhead flight data via free adsb.fi + adsbdb route lookup, plus built-in Demo Mode."""
import asyncio
import math
import re
import time

ADSB_API = "https://opendata.adsb.fi/api"
ROUTE_API = "https://api.adsbdb.com/v0"


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 3958.7613
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def compass_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def demo_planes(now: float, radius: float = 15.0) -> list[dict]:
    """Smoothly moving sample flights so users can preview without live radar."""
    t = now / 18.0
    samples = [
        {"hex": "demo01", "callsign": "UAL123", "airline": "United", "aircraft": "B738", "from": "EWR", "to": "LAX", "alt": 14200, "speed": 345, "track": 265, "base_dist": 3.4, "base_bearing": 42, "military": False, "tracked": True},
        {"hex": "demo02", "callsign": "DAL402", "airline": "Delta", "aircraft": "A321", "from": "JFK", "to": "MIA", "alt": 9800, "speed": 290, "track": 195, "base_dist": 6.1, "base_bearing": 140, "military": False, "tracked": True},
        {"hex": "demo03", "callsign": "BAW178", "airline": "British Airways", "aircraft": "B77W", "from": "LHR", "to": "JFK", "alt": 24500, "speed": 470, "track": 235, "base_dist": 9.8, "base_bearing": 305, "military": False, "tracked": False},
        {"hex": "demo04", "callsign": "RCH412", "airline": "US Air Force", "aircraft": "C17", "from": "WRI", "to": "RMS", "alt": 18600, "speed": 410, "track": 65, "base_dist": 11.2, "base_bearing": 215, "military": True, "tracked": False},
    ]
    out = []
    for idx, p in enumerate(samples):
        ang = (p["base_bearing"] + (t * (10 + idx * 3))) % 360
        dist = max(1.2, min(radius * 0.92, p["base_dist"] + math.sin(t + idx) * 1.4))
        out.append({
            **p,
            "miles": round(dist, 1),
            "bearing": round(ang, 1),
            "track": round((p["track"] + math.sin(t + idx) * 8) % 360),
            "alt": p["alt"] + int(math.sin(t + idx) * 400),
        })
    return sorted(out, key=lambda x: x["miles"])


class FlightSource:
    def __init__(self):
        self.planes: list[dict] = []
        self.last_ok: float = 0.0
        self.error: str = ""
        self.source_label: str = "Demo"
        self._routes: dict[str, dict | None] = {}
        self._refresh_event = asyncio.Event()

    def trigger_refresh(self):
        self._refresh_event.set()

    def filtered(self, cfg: dict) -> list[dict]:
        demo = bool(cfg.get("demo_mode", True))
        radius = max(2.0, min(80.0, float(cfg.get("radius_miles", 15))))
        tracked_set = {re.sub(r"[\s-]", "", str(x).upper()) for x in (cfg.get("tracked") or []) if str(x).strip()}
        raw = demo_planes(time.time(), radius) if demo else list(self.planes)
        min_alt = int(cfg.get("min_alt", 0) or 0)
        max_alt = int(cfg.get("max_alt", 60000) or 60000)
        mil_only = bool(cfg.get("military_only", False))
        airline_q = str(cfg.get("airline_filter") or "").strip().upper()

        result = []
        for p in raw:
            cs = (p.get("callsign") or "").upper()
            is_tracked = cs in tracked_set
            item = {**p, "tracked": is_tracked}
            if mil_only and not item.get("military"):
                continue
            alt = item.get("alt") or 0
            if not is_tracked and (alt < min_alt or alt > max_alt):
                continue
            if airline_q:
                hay = f"{cs} {(item.get('airline') or '').upper()} {(item.get('from') or '').upper()} {(item.get('to') or '').upper()}"
                if airline_q not in hay:
                    continue
            result.append(item)
        result.sort(key=lambda x: (not x["tracked"], x.get("miles", 999)))
        return result

    def status(self, cfg: dict) -> dict:
        demo = bool(cfg.get("demo_mode", True))
        age = None if demo or not self.last_ok else round(time.time() - self.last_ok)
        stale = (not demo) and (age is None or age > 90)
        return {
            "mode": "demo" if demo else "live",
            "source": "Demo Mode" if demo else "adsb.fi",
            "count": len(self.filtered(cfg)),
            "age_sec": age,
            "stale": stale,
            "error": "" if demo else self.error,
        }

    async def _lookup_route(self, session, callsign: str) -> dict | None:
        if callsign in self._routes:
            return self._routes[callsign]
        if len(self._routes) > 400:
            self._routes.clear()
        try:
            async with session.get(f"{ROUTE_API}/callsign/{callsign}", timeout=6) as resp:
                if resp.status != 200:
                    self._routes[callsign] = None
                    return None
                data = (await resp.json()).get("response", {}).get("flightroute")
                if not data:
                    self._routes[callsign] = None
                    return None
                info = {
                    "airline": (data.get("airline") or {}).get("name") or "",
                    "from": (data.get("origin") or {}).get("iata_code") or (data.get("origin") or {}).get("icao_code") or "",
                    "to": (data.get("destination") or {}).get("iata_code") or (data.get("destination") or {}).get("icao_code") or "",
                }
                self._routes[callsign] = info
                return info
        except Exception:
            return None

    async def poll_once(self, session, cfg: dict):
        if cfg.get("demo_mode", True):
            self.source_label = "Demo"
            self.error = ""
            return
        lat = float(cfg.get("lat", 40.6892))
        lon = float(cfg.get("lon", -74.0445))
        radius = max(2, min(80, int(cfg.get("radius_miles", 15))))
        nm = max(3, min(100, int(radius * 0.87) + 2))
        url = f"{ADSB_API}/v3/lat/{lat:.4f}/lon/{lon:.4f}/dist/{nm}"
        try:
            async with session.get(url, timeout=10) as resp:
                if resp.status != 200:
                    self.error = f"adsb.fi HTTP {resp.status}"
                    return
                payload = await resp.json()
        except Exception as e:
            self.error = f"Radar offline: {type(e).__name__}"
            return

        aircraft = payload.get("ac") or []
        out = []
        for a in aircraft:
            alt = a.get("alt_baro")
            if alt is None or alt == "ground" or a.get("lat") is None or a.get("lon") is None:
                continue
            if a.get("seen_pos", 0) > 45 or a.get("t") in ("TWR", "GND"):
                continue
            dist = haversine_miles(lat, lon, a["lat"], a["lon"])
            if dist > radius:
                continue
            cs = (a.get("flight") or "").strip().upper()
            plane = {
                "hex": a.get("hex", ""),
                "callsign": cs or a.get("r") or a.get("hex", "N/A").upper(),
                "airline": a.get("ownOp") or "",
                "aircraft": a.get("t") or "",
                "from": "",
                "to": "",
                "alt": round(max(0, int(alt)) / 100) * 100,
                "speed": round((a.get("gs") or 0) * 1.15078),
                "track": round(a.get("track") or a.get("true_heading") or 0),
                "miles": round(dist, 1),
                "bearing": round(compass_bearing(lat, lon, a["lat"], a["lon"]), 1),
                "military": bool((a.get("dbFlags") or 0) & 1),
            }
            out.append(plane)

        out.sort(key=lambda x: x["miles"])
        # Enrich top 6 closest commercial flights with route info (cached)
        for p in out[:6]:
            if re.fullmatch(r"[A-Z]{3}\d[A-Z0-9]*", p["callsign"]) and not p["military"]:
                r = await self._lookup_route(session, p["callsign"])
                if r:
                    p["airline"] = r["airline"] or p["airline"]
                    p["from"] = r["from"]
                    p["to"] = r["to"]

        self.planes = out[:20]
        self.last_ok = time.time()
        self.error = ""
        self.source_label = "adsb.fi"

    async def run_loop(self, session, get_settings):
        while True:
            self._refresh_event.clear()
            cfg = get_settings().get("flights", {})
            if not cfg.get("demo_mode", True):
                await self.poll_once(session, cfg)
            try:
                await asyncio.wait_for(self._refresh_event.wait(), timeout=20.0)
            except asyncio.TimeoutError:
                pass
