"""Overhead Flight Cards and Mini Radar screens."""
import io
import math
import os
import re
import threading
import time
import urllib.request

from PIL import Image, ImageStat

from ..canvas import AMBER, CYAN, DIM, FAINT, GOLD, GREEN, H, MEDIUM, RED, SMALL, SOFT, TINY, W, WHITE, text_width

# Airline logos by ICAO code. Your own images in data/my_logos win over downloads.
_GH = "https://raw.githubusercontent.com/"
LOGO_URLS = (  # tried in order; the first two are mostly icon-only marks
    _GH + "Jxck-S/airline-logos/main/radarbox_logos/{}.png",
    _GH + "Jxck-S/airline-logos/main/flightaware_logos/{}.png",
    _GH + "sexym0nk3y/airline-logos/main/logos/{}.png",
)
DATA_DIR = os.environ.get("STUDIO_DATA") or os.path.join(os.path.dirname(__file__), "..", "..", "data")
LOGO_SIZE = 24
_logos: dict = {}
_tried: dict = {}


def _download(code, path):
    for url in LOGO_URLS:
        try:
            with urllib.request.urlopen(url.format(code), timeout=8) as resp:
                data = resp.read()
            box = Image.open(io.BytesIO(data)).convert("RGBA").getchannel("A").getbbox()
            if not box or box[2] - box[0] > 3 * (box[3] - box[1]):
                continue  # a wide wordmark is unreadable at this size
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".part", "wb") as f:
                f.write(data)
            os.replace(path + ".part", path)
            return
        except (OSError, ValueError):
            continue


def _tile(path):
    src = Image.open(path).convert("RGBA")
    src = src.crop(src.getchannel("A").getbbox())
    src.thumbnail((LOGO_SIZE, LOGO_SIZE), Image.LANCZOS)
    # dark logos get a white backing so they show up on the LEDs
    dark = ImageStat.Stat(src.convert("L"), src.getchannel("A")).mean[0] < 60
    tile = Image.new("RGB", (LOGO_SIZE, LOGO_SIZE), (255, 255, 255) if dark else (0, 0, 0))
    tile.paste(src, ((LOGO_SIZE - src.width) // 2, (LOGO_SIZE - src.height) // 2), src)
    return tile


def get_logo(callsign):
    match = re.match(r"([A-Z]{3})\d", callsign or "")
    if not match:
        return None
    code = match[1]
    if code not in _logos:
        mine = os.path.join(DATA_DIR, "my_logos", code + ".png")
        path = mine if os.path.exists(mine) else os.path.join(DATA_DIR, "logo_cache", code + ".png")
        if os.path.exists(path):
            try:
                _logos[code] = _tile(path)
            except (OSError, ValueError, ZeroDivisionError):
                return None
        elif time.monotonic() - _tried.get(code, -600) >= 600:
            _tried[code] = time.monotonic()
            threading.Thread(target=_download, args=(code, path), daemon=True).start()
    return _logos.get(code)


def render_cards(c, elapsed: float, ctx: dict):
    cfg = ctx["settings"].get("flights", {})
    source = ctx["flights"]
    planes = source.filtered(cfg)
    st = source.status(cfg)

    if not planes:
        c.frame(FAINT, 1)
        title = "RADAR STALE" if st["stale"] else "CLEAR SKIES"
        sub = st["error"] or f"No aircraft within {cfg.get('radius_miles', 15)} mi"
        c.text(W // 2, 24, title, SMALL, RED if st["stale"] else CYAN, anchor="c")
        c.text(W // 2, 39, sub, TINY, SOFT, anchor="c", room=W - 12)
        if st["mode"] == "live":
            c.text(W // 2, 52, "Source: adsb.fi", TINY, DIM, anchor="c")
        return

    idx = int(elapsed // 6) % len(planes)
    p = planes[idx]
    fields = cfg.get("fields") or {}

    # Top header: callsign + badge (DEMO / TRACK / MIL) + counter
    logo = get_logo(p["callsign"])
    x = 30 if logo else 4
    if logo:
        c.img.paste(logo, (2, 3))
    font = MEDIUM if text_width(p["callsign"], MEDIUM) <= 80 - x else SMALL
    c.text(x, 15, p["callsign"], font, WHITE, room=80 - x)
    if p.get("tracked"):
        c.pill(82, 4, "TRACK", bg=GOLD)
    elif p.get("military"):
        c.pill(86, 4, "MIL", bg=RED, fg=WHITE)
    elif st["mode"] == "demo":
        c.pill(84, 4, "DEMO", bg=CYAN)
    else:
        c.text(W - 4, 12, f"{idx + 1}/{len(planes)}", TINY, DIM, anchor="r")

    c.hline(19, FAINT, x - 1, W - 4)

    # Middle: route or airline
    y = 31
    if fields.get("route", True) and p.get("from") and p.get("to"):
        c.text(x, y, p["from"], SMALL, CYAN)
        c.text(x + 28, y, "->", SMALL, DIM)
        c.text(x + 42, y, p["to"], SMALL, GREEN)
        if p.get("airline") and not logo:
            c.text(W - 4, y, p["airline"], TINY, SOFT, anchor="r", room=50)
    else:
        label = p.get("airline") or "Nearby Aircraft"
        c.text(x, y, label, SMALL, CYAN, room=W - 18 - x)

    # Heading arrow on right side
    c.arrow(W - 11, 36, float(p.get("track") or 0), color=AMBER, radius=5)

    # Bottom metrics row
    parts = []
    if fields.get("altitude", True) and p.get("alt") is not None:
        parts.append(f"{p['alt']:,}ft")
    if fields.get("speed", True) and p.get("speed"):
        parts.append(f"{p['speed']}mph")
    if fields.get("distance", True) and p.get("miles") is not None:
        parts.append(f"{p['miles']}mi")
    c.text(4, 47, "  ".join(parts) or "In flight", TINY, AMBER, room=W - 22)

    # Footer: aircraft type + data age/status
    footer_left = p.get("aircraft") or "AIRCRAFT"
    if not fields.get("aircraft", True):
        footer_left = ""
    c.text(4, 59, footer_left, TINY, SOFT)
    if st["stale"]:
        c.text(W - 4, 59, "STALE DATA", TINY, RED, anchor="r")
    elif st["mode"] == "demo":
        c.text(W - 4, 59, f"DEMO {idx + 1}/{len(planes)}", TINY, DIM, anchor="r")
    else:
        age = st["age_sec"]
        age_txt = f"{age}s ago" if age is not None else "live"
        c.text(W - 4, 59, f"adsb.fi {age_txt}", TINY, DIM, anchor="r")


# One LED color per radar row
PALETTE = [(40, 225, 235), (255, 80, 170), (255, 225, 40), (60, 225, 110), (185, 115, 255), (255, 125, 25)]
_assigned: dict[str, int] = {}


def flight_colors(planes):
    """A distinct color per flight, kept for as long as it stays on the radar."""
    keys = [p.get("hex") or p["callsign"] for p in planes]
    for gone in set(_assigned) - set(keys):
        del _assigned[gone]
    for k in keys:
        if k not in _assigned:
            _assigned[k] = min(set(range(len(PALETTE))) - set(_assigned.values()))
    return [PALETTE[_assigned[k]] for k in keys]


def render_radar(c, elapsed: float, ctx: dict):
    cfg = ctx["settings"].get("flights", {})
    source = ctx["flights"]
    shown = source.filtered(cfg)[:6]
    colors = flight_colors(shown)
    st = source.status(cfg)
    radius_mi = max(2.0, float(cfg.get("radius_miles", 15)))
    cx, cy, max_r = 32, 32, 23

    def point(deg, r):
        rad = math.radians(deg - 90.0)
        return round(cx + math.cos(rad) * r), round(cy + math.sin(rad) * r)

    # Range rings
    for r in (max_r, max_r // 2):
        c.d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(18, 48, 30))

    # Compass rose: long cardinal points, shorter diagonal ones, red north
    c.d.polygon([point(i * 22.5, (max_r, 5, 12, 5)[i % 4]) for i in range(16)], outline=(45, 80, 62))
    c.d.polygon([point(0, max_r), point(22.5, 5), (cx, cy), point(-22.5, 5)], fill=(110, 30, 28))

    # Rotating sweep beam
    sweep = (elapsed * 95.0) % 360.0
    for trail in range(0, 26, 6):
        c.d.line((cx, cy, *point(sweep - trail, max_r)), fill=(10, max(25, 130 - trail * 4), 45))

    c.d.rectangle((cx - 1, cy - 1, cx + 1, cy + 1), fill=WHITE)

    for p, col in zip(shown, colors):
        frac = min(0.95, float(p.get("miles", 0)) / radius_mi)
        px, py = point(float(p.get("bearing", 0)), frac * max_r)
        c.d.rectangle((px - 1, py - 1, px + 1, py + 1), fill=col)
        if p.get("tracked"):
            c.d.rectangle((px - 2, py - 2, px + 2, py + 2), outline=WHITE)

    for x, y, letter, col in ((32, 7, "N", RED), (32, 63, "S", SOFT), (4, 35, "W", SOFT), (60, 35, "E", SOFT)):
        c.text(x, y, letter, TINY, col, anchor="c")

    # Color key: the six closest flights
    rx = 66
    c.text(rx, 11, "RADAR", SMALL, GREEN)
    badge = "DEMO" if st["mode"] == "demo" else f"{int(radius_mi)}mi"
    c.text(W - 3, 11, badge, TINY, CYAN if st["mode"] == "demo" else DIM, anchor="r")
    c.hline(14, (20, 55, 35), rx, W - 3)

    if not shown:
        c.text(rx, 30, "No aircraft", TINY, SOFT)
        c.text(rx, 40, "in range", TINY, DIM)
        return

    for i, (p, col) in enumerate(zip(shown, colors)):
        y = 22 + i * 8
        c.d.rectangle((rx, y - 4, rx + 2, y - 2), fill=col)
        c.text(rx + 5, y, p["callsign"][:7], TINY, col)
        c.text(W - 3, y, f"{p['miles']:.0f}m", TINY, SOFT, anchor="r")
