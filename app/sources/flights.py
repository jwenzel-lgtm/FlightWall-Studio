"""Overhead flight data via free FlightRadarAPI (live FR24 routes) with adsb.fi fallback."""
import asyncio
import math
import re
import time

import aiohttp

try:
    from FlightRadarAPI import FlightRadar24API
except ImportError:
    try:
        from FlightRadar24 import FlightRadar24API
    except ImportError:
        FlightRadar24API = None

ADSB_API = "https://opendata.adsb.fi/api"
ROUTESET_API = "https://api.adsb.lol/api/0/routeset"
ROUTE_API = "https://api.adsbdb.com/v0"
CACHE_TTL = 1800        # 30 minutes
FR24_POLL_SEC = 45.0    # Respect Cloudflare rate limits
FR24_COOLDOWN_SEC = 180 # 3-minute cooldown after HTTP 429 / error


def _clean(val) -> str:
    s = str(val or "").strip()
    return "" if s.upper() in ("", "N/A", "NONE", "NULL") else s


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
    """Reject stale or wrong-leg routes when falling back to adsb.fi."""
    if None in (olat, olon, dlat, dlon):
        return False
    olat, olon, dlat, dlon = float(olat), float(olon), float(dlat), float(dlon)
    total = haversine_miles(olat, olon, dlat, dlon)
    if total < 15.0:
        return False
    d_orig = haversine_miles(olat, olon, plat, plon)
    d_dest = haversine_miles(plat, plon, dlat, dlon)
    if (d_orig + d_dest) > (total * 1.35 + 80.0):
        return False
    if track is not None and d_orig > 15.0 and d_dest > 15.0:
        to_dest = compass_bearing(plat, plon, dlat, dlon)
        if angle_diff(float(track), to_dest) > 75.0:
            return False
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
        self._fr_api = FlightRadar24API() if FlightRadar24API is not None else None
        self._fr_airlines: dict[str, str] = {}
        self._fr_airlines_loaded: bool = False
        self._fr_blocked_until: float = 0.0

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
        stale = (not demo) and (age is None or age > 120)
        return {
            "mode": "demo" if demo else "live",
            "source": "Demo Mode" if demo else self.source_label,
            "count": len(self.filtered(cfg)),
            "age_sec": age,
            "stale": stale,
            "error": "" if demo else self.error,
        }

    def _fetch_fr24_sync(self, lat: float, lon: float, radius_miles: float) -> list[dict]:
        """Blocking FlightRadarAPI call (run in a worker thread)."""
        api = self._fr_api
        # Load airline ICAO -> Name map once so cards show readable airline names
        if not self._fr_airlines_loaded:
            self._fr_airlines_loaded = True
            try:
                for a in (api.get_airlines() or []):
                    if isinstance(a, dict):
                        icao = _clean(a.get("ICAO")).upper()
                        name = _clean(a.get("Name"))
                    else:
                        icao = _clean(getattr(a, "icao", "")).upper()
                        name = _clean(getattr(a, "name", ""))
                    if icao and name:
                        self._fr_airlines[icao] = name
            except Exception:
                pass

        radius_m = int(radius_miles * 1609.34)
        if hasattr(api, "get_bounds_by_point"):
            bounds = api.get_bounds_by_point(lat, lon, radius_m)
        else:
            dlat = radius_miles / 69.0
            dlon = radius_miles / (69.0 * max(0.1, math.cos(math.radians(lat))))
            bounds = f"{lat + dlat:.4f},{lat - dlat:.4f},{lon - dlon:.4f},{lon + dlon:.4f}"

        flights = api.get_flights(bounds=bounds) or []
        out = []
        for f in flights:
            if getattr(f, "on_ground", 0):
                continue
            try:
                plat = float(getattr(f, "latitude", None))
                plon = float(getattr(f, "longitude", None))
            except (TypeError, ValueError):
                continue
            alt_raw = getattr(f, "altitude", 0) or 0
            try:
                alt = int(alt_raw)
            except (TypeError, ValueError):
                alt = 0
            if alt <= 0:
                continue

            dist = haversine_miles(lat, lon, plat, plon)
            if dist > radius_miles:
                continue

            cs = (
                _clean(getattr(f, "callsign", ""))
                or _clean(getattr(f, "number", ""))
                or _clean(getattr(f, "registration", ""))
                or _clean(getattr(f, "icao_24bit", ""))
                or "N/A"
            ).upper()
            airline_icao = _clean(getattr(f, "airline_icao", "")).upper()
            airline_name = self._fr_airlines.get(airline_icao) or airline_icao

            gs = getattr(f, "ground_speed", 0) or 0
            hdg = getattr(f, "heading", 0) or 0
            out.append({
                "hex": _clean(getattr(f, "icao_24bit", "")).lower(),
                "callsign": cs,
                "airline": airline_name,
                "aircraft": _clean(getattr(f, "aircraft_code", "")).upper(),
                "from": _clean(getattr(f, "origin_airport_iata", "")).upper(),
                "to": _clean(getattr(f, "destination_airport_iata", "")).upper(),
                "alt": round(max(0, alt) / 100) * 100,
                "speed": round(float(gs) * 1.15078),
                "track": round(float(hdg)) % 360,
                "miles": round(dist, 1),
                "bearing": round(compass_bearing(lat, lon, plat, plon), 1),
                "military": False,
            })

        out.sort(key=lambda x: x["miles"])
        return out[:20]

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
        return {"airline": airline, "from": "", "to": ""} if airline else None

    async def _poll_adsbfi_fallback(self, session, lat: float, lon: float, radius: float, fr_err: str):
        nm = max(3, min(100, int(radius * 0.87) + 2))
        url = f"{ADSB_API}/v3/lat/{lat:.4f}/lon/{lon:.4f}/dist/{nm}"
        try:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    self.error = f"FR24 ({fr_err}); adsb.fi HTTP {resp.status}"
                    return
                payload = await resp.json()
        except Exception as e:
            self.error = f"FR24 ({fr_err}); adsb.fi {type(e).__name__}"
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
        self.source_label = "adsb.fi"
        self.error = f"FR24 fallback ({fr_err})" if fr_err else ""

    async def poll_once(self, session, cfg: dict):
        if cfg.get("demo_mode", True):
            self.source_label = "Demo"
            self.error = ""
            return
        lat = float(cfg.get("lat", 40.6892))
        lon = float(cfg.get("lon", -74.0445))
        radius = max(2.0, min(80.0, float(cfg.get("radius_miles", 15))))

        now = time.time()
        fr_err = ""
        if self._fr_api is None:
            fr_err = "FlightRadarAPI not installed"
        elif now < self._fr_blocked_until:
            fr_err = "FR24 rate-limit cooldown"
        else:
            try:
                planes = await asyncio.to_thread(self._fetch_fr24_sync, lat, lon, radius)
                self.planes = planes
                self.last_ok = time.time()
                self.error = ""
                self.source_label = "FR24"
                return
            except Exception as e:
                fr_err = f"{type(e).__name__}: {str(e)[:60]}"
                if "429" in str(e) or "403" in str(e):
                    self._fr_blocked_until = time.time() + FR24_COOLDOWN_SEC

        await self._poll_adsbfi_fallback(session, lat, lon, radius, fr_err)

    async def run_loop(self, session, get_settings):
        while True:
            self._refresh_event.clear()
            cfg = get_settings().get("flights", {})
            if not cfg.get("demo_mode", True):
                await self.poll_once(session, cfg)
            try:
                await asyncio.wait_for(self._refresh_event.wait(), timeout=FR24_POLL_SEC)
            except asyncio.TimeoutError:
                pass
