"""Overhead Flight Cards and Mini Radar screens."""
import math

from ..canvas import AMBER, CYAN, DIM, FAINT, GOLD, GREEN, H, MEDIUM, RED, SMALL, SOFT, TINY, W, WHITE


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
    c.text(4, 15, p["callsign"], MEDIUM, WHITE, room=76)
    if p.get("tracked"):
        c.pill(82, 4, "TRACK", bg=GOLD)
    elif p.get("military"):
        c.pill(86, 4, "MIL", bg=RED, fg=WHITE)
    elif st["mode"] == "demo":
        c.pill(84, 4, "DEMO", bg=CYAN)
    else:
        c.text(W - 4, 12, f"{idx + 1}/{len(planes)}", TINY, DIM, anchor="r")

    c.hline(19, FAINT, 3, W - 4)

    # Middle: route or airline
    y = 31
    if fields.get("route", True) and p.get("from") and p.get("to"):
        c.text(4, y, p["from"], SMALL, CYAN)
        c.text(32, y, "->", SMALL, DIM)
        c.text(46, y, p["to"], SMALL, GREEN)
        if p.get("airline"):
            c.text(W - 4, y, p["airline"], TINY, SOFT, anchor="r", room=50)
    else:
        label = p.get("airline") or "Nearby Aircraft"
        c.text(4, y, label, SMALL, CYAN, room=W - 22)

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


def render_radar(c, elapsed: float, ctx: dict):
    cfg = ctx["settings"].get("flights", {})
    source = ctx["flights"]
    planes = source.filtered(cfg)
    st = source.status(cfg)
    radius_mi = max(2.0, float(cfg.get("radius_miles", 15)))

    cx, cy, max_r = 32, 32, 28
    # Concentric radar rings + crosshairs
    for r in (max_r, int(max_r * 0.66), int(max_r * 0.33)):
        c.d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(18, 48, 30))
    c.d.line((cx - max_r, cy, cx + max_r, cy), fill=(14, 36, 22))
    c.d.line((cx, cy - max_r, cx, cy + max_r), fill=(14, 36, 22))

    # Rotating radar sweep beam
    sweep_deg = (elapsed * 95.0) % 360.0
    for trail in range(0, 26, 6):
        rad = math.radians((sweep_deg - trail) - 90.0)
        shade = max(25, 130 - trail * 4)
        c.d.line((cx, cy, round(cx + math.cos(rad) * max_r), round(cy + math.sin(rad) * max_r)), fill=(10, shade, 45))

    # Home dot
    c.d.rectangle((cx - 1, cy - 1, cx + 1, cy + 1), fill=WHITE)

    # Aircraft blips
    for p in planes[:10]:
        frac = min(0.95, float(p.get("miles", 0)) / radius_mi)
        br = math.radians(float(p.get("bearing", 0)) - 90.0)
        px = round(cx + math.cos(br) * frac * max_r)
        py = round(cy + math.sin(br) * frac * max_r)
        col = GOLD if p.get("tracked") else (RED if p.get("military") else GREEN)
        c.d.rectangle((px - 1, py - 1, px + 1, py + 1), fill=col)

    # Right side panel: summary + closest 4 planes
    rx = 66
    c.text(rx, 11, "RADAR", SMALL, GREEN)
    badge = "DEMO" if st["mode"] == "demo" else f"{int(radius_mi)}mi"
    c.text(W - 3, 11, badge, TINY, CYAN if st["mode"] == "demo" else DIM, anchor="r")
    c.hline(14, (20, 55, 35), rx, W - 3)

    if not planes:
        c.text(rx, 30, "No aircraft", TINY, SOFT)
        c.text(rx, 40, "in range", TINY, DIM)
        return

    for i, p in enumerate(planes[:4]):
        y = 24 + i * 10
        col = GOLD if p.get("tracked") else (RED if p.get("military") else WHITE)
        c.text(rx, y, p["callsign"][:7], TINY, col)
        c.text(W - 3, y, f"{p['miles']:.0f}m", TINY, SOFT, anchor="r")
