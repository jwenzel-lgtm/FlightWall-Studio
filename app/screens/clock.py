"""Clock & Date screen."""
import datetime

from ..canvas import BIG, DIM, FAINT, HUGE, LARGE, SMALL, TINY, W, parse_color


def render(c, elapsed: float, ctx: dict):
    cfg = ctx["settings"].get("clock", {})
    now = datetime.datetime.now()
    fg = parse_color(cfg.get("color"), (255, 255, 255))
    accent = parse_color(cfg.get("accent"), (90, 195, 255))

    use_24h = bool(cfg.get("format_24h", False))
    colon = ":" if int(now.microsecond / 500_000) == 0 else " "
    if use_24h:
        time_str = f"{now.hour:02d}{colon}{now.minute:02d}"
        ampm = ""
    else:
        hr = now.hour % 12 or 12
        time_str = f"{hr}{colon}{now.minute:02d}"
        ampm = "AM" if now.hour < 12 else "PM"

    show_date = bool(cfg.get("show_date", True))
    show_bar = bool(cfg.get("show_seconds_bar", True))

    if show_date:
        date_str = now.strftime("%a, %b %d").upper()
        c.text(W // 2, 13, date_str, SMALL, accent, anchor="c")
        c.hline(17, FAINT, 10, W - 11)
        y_time = 45
    else:
        y_time = 42

    if ampm:
        tw = c.text(W // 2 - 9, y_time, time_str, HUGE, fg, anchor="c")
        c.text(W // 2 - 9 + tw // 2 + 4, y_time - 2, ampm, SMALL, accent, anchor="l")
    else:
        c.text(W // 2, y_time, time_str, HUGE, fg, anchor="c")

    if show_bar:
        frac = (now.second + now.microsecond / 1_000_000.0) / 60.0
        c.bar(58, frac, accent, h=3, x0=8, x1=W - 8)
        c.text(W - 8, 55, f":{now.second:02d}", TINY, DIM, anchor="r")
