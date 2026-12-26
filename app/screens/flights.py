"""128x64 LED matrix renderers for flight cards and mini radar."""
from app.canvas import (
    AMBER,
    CYAN,
    DIM,
    GREEN,
    H,
    MONO,
    RED,
    SEMI,
    SMALL,
    TINY,
    W,
    WHITE,
    Canvas,
)

BLUE = (64, 140, 255)
YELLOW = AMBER


def _source_label(status: dict | None) -> str:
    src = str((status or {}).get("source") or "").strip()
    if not src or src.lower() == "demo mode":
        return "FR24"
    return src


def render_cards(planes: list[dict], status: dict | None = None, tick: int = 0) -> Canvas:
    c = Canvas()
    source = _source_label(status)

    if not planes:
        c.hline(0, BLUE)
        c.text(W // 2, 16, "NO TRAFFIC", SEMI, WHITE, anchor="c")
        c.text(W // 2, 34, "Waiting for nearby flights", SMALL, DIM, anchor="c")
        c.text(W // 2, 52, f"Source: {source}", TINY, DIM, anchor="c")
        return c

    idx = (tick // 6) % len(planes)
    p = planes[idx]

    top_color = AMBER if p.get("tracked") else (RED if p.get("military") else CYAN)
    c.hline(0, top_color)

    callsign = str(p.get("callsign") or "N/A")
    dist_txt = f"{p.get('miles', '?')}mi"
    c.text(4, 3, callsign, SEMI, WHITE)
    c.text(W - 4, 3, dist_txt, SMALL, YELLOW, anchor="r")

    origin = str(p.get("from") or "").strip()
    dest = str(p.get("to") or "").strip()
    if origin and dest:
        route_txt = f"{origin} -> {dest}"
        route_color = GREEN
    elif origin or dest:
        route_txt = origin or dest
        route_color = AMBER
    else:
        route_txt = "ROUTE N/A"
        route_color = DIM
    c.text(4, 17, route_txt, SEMI, route_color)

    airline = str(p.get("airline") or "").strip()
    aircraft = str(p.get("aircraft") or "").strip()
    meta = " · ".join(x for x in (airline, aircraft) if x) or "LIVE AIRCRAFT"
    c.text(4, 32, meta[:24], SMALL, DIM)

    alt = p.get("alt")
    spd = p.get("speed")
    alt_txt = f"{int(alt):,}ft" if isinstance(alt, (int, float)) else "---"
    spd_txt = f"{int(spd)}kt" if isinstance(spd, (int, float)) else "---"
    c.hline(45, (30, 38, 52))
    c.text(4, 49, f"{alt_txt}  {spd_txt}", MONO, WHITE)

    age = (status or {}).get("age_sec")
    age_txt = f"{age}s" if isinstance(age, (int, float)) else ""
    footer = f"{source} {age_txt}".strip()
    c.text(W - 4, 59, footer, TINY, DIM, anchor="r")

    if len(planes) > 1:
        c.text(4, 59, f"{idx + 1}/{len(planes)}", TINY, DIM)

    return c


def render_radar(planes: list[dict], status: dict | None = None, tick: int = 0) -> Canvas:
    c = Canvas()
    cx, cy = 32, 32
    max_r = 28

    for r in (10, 19, max_r):
        c.circle(cx, cy, r, (24, 44, 62))

    sweep_angle = (tick * 12) % 360
    c.radar_sweep(cx, cy, max_r, sweep_angle, (0, 140, 110))

    for p in planes[:12]:
        dist = float(p.get("miles") or 0)
        bearing = float(p.get("bearing") or 0)
        norm = min(1.0, max(0.08, dist / 20.0))
        px, py = c.polar_point(cx, cy, norm * (max_r - 2), bearing)
        color = AMBER if p.get("tracked") else (RED if p.get("military") else GREEN)
        c.dot(px, py, color, radius=2)

    c.vline(66, (30, 38, 52))
    source = _source_label(status)
    c.text(70, 4, source[:10], TINY, CYAN)
    c.text(70, 15, f"{len(planes)} AC", SEMI, WHITE)

    if planes:
        top = planes[0]
        c.text(70, 31, str(top.get("callsign") or "")[:10], SMALL, YELLOW)
        route = f"{top.get('from') or '?'}->{top.get('to') or '?'}"
        c.text(70, 43, route[:11], TINY, GREEN)
        c.text(70, 53, f"{top.get('miles', '?')}mi", TINY, DIM)
    else:
        c.text(70, 34, "CLEAR", SMALL, DIM)

    return c
