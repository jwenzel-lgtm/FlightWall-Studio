"""128x64 LED matrix renderers for flight cards and mini radar."""
import math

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


def _norm_args(planes, status_or_tick, tick):
    """Handle both (planes, status, tick) and (planes, tick, status) call shapes safely."""
    status_dict = {}
    tick_val = 0

    if isinstance(status_or_tick, dict):
        status_dict = status_or_tick
    elif isinstance(status_or_tick, (int, float)):
        tick_val = int(status_or_tick)

    if isinstance(tick, dict):
        status_dict = tick
    elif isinstance(tick, (int, float)):
        tick_val = int(tick)

    if not isinstance(planes, list):
        planes = []
    return planes, status_dict, tick_val


def _source_label(status: dict) -> str:
    src = str(status.get("source") or "").strip()
    if not src or src.lower() == "demo mode":
        return "FR24"
    return src


def _draw_circle(c: Canvas, cx: int, cy: int, r: int, color):
    if hasattr(c, "circle"):
        c.circle(cx, cy, r, color)
    elif hasattr(c, "draw") and hasattr(c.draw, "ellipse"):
        c.draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=color)


def _draw_dot(c: Canvas, x: float, y: float, color, radius: int = 2):
    ix, iy = int(round(x)), int(round(y))
    if hasattr(c, "dot"):
        c.dot(ix, iy, color, radius=radius)
    elif hasattr(c, "draw") and hasattr(c.draw, "ellipse"):
        c.draw.ellipse((ix - radius, iy - radius, ix + radius, iy + radius), fill=color)


def _draw_line(c: Canvas, x0: float, y0: float, x1: float, y1: float, color):
    if hasattr(c, "draw") and hasattr(c.draw, "line"):
        c.draw.line((int(round(x0)), int(round(y0)), int(round(x1)), int(round(y1))), fill=color)


def render_cards(planes, status=None, tick: int = 0) -> Canvas:
    planes, status_dict, tick_val = _norm_args(planes, status, tick)
    c = Canvas()
    source = _source_label(status_dict)

    if not planes:
        c.hline(0, BLUE)
        c.text(W // 2, 16, "NO TRAFFIC", SEMI, WHITE, anchor="c")
        c.text(W // 2, 34, "Waiting for nearby flights", SMALL, DIM, anchor="c")
        c.text(W // 2, 52, f"Source: {source}", TINY, DIM, anchor="c")
        return c

    idx = (tick_val // 6) % len(planes)
    p = planes[idx] if isinstance(planes[idx], dict) else {}

    top_color = AMBER if p.get("tracked") else (RED if p.get("military") else CYAN)
    c.hline(0, top_color)

    callsign = str(p.get("callsign") or "N/A")
    miles = p.get("miles")
    dist_txt = f"{miles}mi" if miles is not None else ""
    c.text(4, 3, callsign, SEMI, WHITE)
    if dist_txt:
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

    age = status_dict.get("age_sec")
    age_txt = f"{int(age)}s" if isinstance(age, (int, float)) else ""
    footer = f"{source} {age_txt}".strip()
    c.text(W - 4, 59, footer, TINY, DIM, anchor="r")

    if len(planes) > 1:
        c.text(4, 59, f"{idx + 1}/{len(planes)}", TINY, DIM)

    return c


def render_radar(planes, status=None, tick: int = 0) -> Canvas:
    planes, status_dict, tick_val = _norm_args(planes, status, tick)
    c = Canvas()
    cx, cy = 32, H // 2
    max_r = 28

    for r in (10, 19, max_r):
        _draw_circle(c, cx, cy, r, (24, 44, 62))

    sweep_rad = math.radians((tick_val * 12) % 360)
    _draw_line(
        c,
        cx,
        cy,
        cx + math.cos(sweep_rad) * max_r,
        cy + math.sin(sweep_rad) * max_r,
        (0, 180, 140),
    )

    for p in planes[:12]:
        if not isinstance(p, dict):
            continue
        dist = float(p.get("miles") or 0)
        bearing_rad = math.radians(float(p.get("bearing") or 0) - 90)
        norm = min(1.0, max(0.08, dist / 20.0))
        r = norm * (max_r - 2)
        px = cx + math.cos(bearing_rad) * r
        py = cy + math.sin(bearing_rad) * r
        color = AMBER if p.get("tracked") else (RED if p.get("military") else GREEN)
        _draw_dot(c, px, py, color, radius=2)

    if hasattr(c, "vline"):
        c.vline(66, (30, 38, 52))
    else:
        _draw_line(c, 66, 0, 66, H - 1, (30, 38, 52))

    source = _source_label(status_dict)
    c.text(70, 4, source[:10], TINY, CYAN)
    c.text(70, 15, f"{len(planes)} AC", SEMI, WHITE)

    if planes and isinstance(planes[0], dict):
        top = planes[0]
        c.text(70, 31, str(top.get("callsign") or "")[:10], SMALL, YELLOW)
        route = f"{top.get('from') or '?'}->{top.get('to') or '?'}"
        c.text(70, 43, route[:11], TINY, GREEN)
        c.text(70, 53, f"{top.get('miles', '?')}mi", TINY, DIM)
    else:
        c.text(70, 34, "CLEAR", SMALL, DIM)

    return c
