"""Overhead flight data via free adsb.fi + position-verified routes (adsb.lol & adsbdb)."""
import asyncio
import math
import re
import time

import aiohttp

ADSB_API = "https://opendata.adsb.fi/api"
ROUTESET_API = "https://api.adsb.lol/api/0/routeset"
ROUTE_API = "https://api.adsbdb.com/v0"
CACHE_TTL = 1800  # 30 minutes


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


def angle_diff(a: float, b: float) -> float:
    d = abs(a - b) % 360.0
    return 360.0 - d if d > 180.0 else d


def route_fits_plane(plat: float, plon: float, track, alt, vrate, olat, olon, dlat, dlon) -> bool:
    """Reject stale, reversed, or wrong-leg routes that disagree with the aircraft's live position."""
    if None in (olat, olon, dlat, dlon):
        return False
    olat, olon, dlat, dlon = float(olat), float(olon), float(dlat), float(dlon)
    total = haversine_miles(olat, olon, dlat, dlon)
    if total < 15.0:
        return False
    d_orig = haversine_miles(olat, olon, plat, plon)
    d_dest = haversine_miles(plat, plon, dlat, dlon)
    # Plane must lie reasonably along the corridor between origin and destination
    if (d_orig + d_dest) > (total * 1.35 + 80.0):
        return False
    # En-route heading check (skip very close to airports where SID/STAR turns happen)
    if track is not None and d_orig > 15.0 and d_dest > 15.0:
        to_dest = compass_bearing(plat, plon, dlat, dlon)
        if angle_diff(float(track), to_dest) > 75.0:
            return False
    # Climb/descent check near endpoints to catch reversed return legs
    if vrate is not None and alt is not None and alt < 12000:
        if d_dest < 18.0 and d_orig > 30.0 and vrate > 700:
            return False
        if d_orig < 18.0 and d_dest > 30.0 and vrate < -700:
            return False
    return True


def demo_planes(now: float, radius: float = 15.0) -> list[dict]:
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
        self._routes: dict[tuple, tuple[float, dict | None]] = {}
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

    def _cache_get(self, key: tuple):
        entry = self._routes.get(key)
        if entry and (time.time() - entry[0]) < CACHE_TTL:
            return True, entry[1]
        return False, None

    def _cache_put(self, key: tuple, val: dict | None):
        if len(self._routes) > 400:
            self._routes.clear()
        self._routes[key] = (time.time(), val)

    async def _lookup_routeset(self, session, items: list[tuple]) -> dict[str, dict]:
        """Batched position-aware lookup via adsb.lol routeset."""
        found: dict[str, dict] = {}
        if not items:
            return found
        payload = {
            "planes": [
                {"callsign": p["callsign"], "lat": round(plat, 2), "lng": round(plon, 2)}
                for p, plat, plon, _ in items
            ]
        }
        try:
            async with session.post(ROUTESET_API, json=payload, timeout=aiohttp.ClientTimeout(total=6)) as resp:
                if resp.status != 200:
                    return found
                rows = await resp.json()
        except Exception:
            return found

        by_cs = {p["callsign"]: (p, plat, plon, vrate) for p, plat, plon, vrate in items}
        for row in (rows if isinstance(rows, list) else []):
            cs = str(row.get("callsign") or "").strip().upper()
            if cs not in by_cs or row.get("plausible") == 0:
                continue
            p, plat, plon, vrate = by_cs[cs]
            airports = row.get("_airports") or []
            for i in range(len(airports) - 1):
                o, d = airports[i], airports[i + 1]
                o_lon = o.get("lon") if o.get("lon") is not None else o.get("lng")
                d_lon = d.get("lon") if d.get("lon") is not None else d.get("lng")
                if route_fits_plane(plat, plon, p.get("track"), p.get("alt"), vrate, o.get("lat"), o_lon, d.get("lat"), d_lon):
                    o_code = o.get("iata") or o.get("icao") or ""
                    d_code = d.get("iata") or d.get("icao") or ""
                    if o_code and d_code:
                        found[cs] = {"airline": "", "from": o_code, "to": d_code}
                        break
        return found

    async def _lookup_adsbdb(self, session, p: dict, plat: float, plon: float, vrate) -> dict | None:
        cs = p["callsign"]
        try:
            async with session.get(f"{ROUTE_API}/callsign/{cs}", timeout=aiohttp.ClientTimeout(total=6)) as resp:
                if resp.status != 200:
                    return None
                data = (await resp.json()).get("response", {}).get("flightroute")
                if not data:
                    return None
        except Exception:
            return None

        airline = (data.get("airline") or {}).get("name") or ""
        orig = data.get("origin") or {}
        mid = data.get("midpoint")
        dest = data.get("destination") or {}
        legs = [(orig, mid), (mid, dest)] if isinstance(mid, dict) else [(orig, dest)]

        for o, d in legs:
            if route_fits_plane(
                plat, plon, p.get("track"), p.get("alt"), vrate,
                o.get("latitude"), o.get("longitude"), d.get("latitude"), d.get("longitude"),
            ):
                return {
                    "airline": airline,
                    "from": o.get("iata_code") or o.get("icao_code") or "",
                    "to": d.get("iata_code") or d.get("icao_code") or "",
                }
        # Keep airline name, but drop unverified airport codes
        return {"airline": airline, "from": "", "to": ""} if airline else None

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
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    self.error = f"adsb.fi HTTP {resp.status}"
                    return
                payload = await resp.json()
        except Exception as e:
            self.error = f"Radar offline: {type(e).__name__}"
            return

        aircraft = payload.get("ac") or []
        enriched_rows = []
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
            vrate = a.get("baro_rate") if a.get("baro_rate") is not None else a.get("geom_rate")
            enriched_rows.append((plane, float(a["lat"]), float(a["lon"]), vrate))

        enriched_rows.sort(key=lambda x: x[0]["miles"])

        # Resolve verified routes for the closest 6 commercial flights
        uncached = []
        for p, plat, plon, vrate in enriched_rows[:6]:
            if not (re.fullmatch(r"[A-Z]{3}\d[A-Z0-9]*", p["callsign"]) and not p["military"]):
                continue
            key = (p["callsign"], round(plat, 1), round(plon, 1))
            hit, cached = self._cache_get(key)
            if hit:
                if cached:
                    p["airline"] = cached.get("airline") or p["airline"]
                    p["from"] = cached.get("from") or ""
                    p["to"] = cached.get("to") or ""
            else:
                uncached.append((p, plat, plon, vrate))

        if uncached:
            rs_hits = await self._lookup_routeset(session, uncached)
            for p, plat, plon, vrate in uncached:
                key = (p["callsign"], round(plat, 1), round(plon, 1))
                info = rs_hits.get(p["callsign"])
                if not info:
                    info = await self._lookup_adsbdb(session, p, plat, plon, vrate)
                self._cache_put(key, info)
                if info:
                    p["airline"] = info.get("airline") or p["airline"]
                    p["from"] = info.get("from") or ""
                    p["to"] = info.get("to") or ""

        self.planes = [row[0] for row in enriched_rows[:20]]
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
