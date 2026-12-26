"""Custom Messages screen: static, scrolling ticker, or alternating pages."""
from ..canvas import BIG, DIM, FAINT, H, MEDIUM, SMALL, TINY, W, parse_color, wrap_all, wrap_text


def _pick_item(cfg: dict, elapsed: float) -> dict:
    items = cfg.get("items") or []
    if not items:
        return {"title": "MESSAGE", "text": "Add a message in the Studio dashboard.", "mode": "static", "color": "#FFFFFF", "accent": "#FFAA14", "align": "center", "speed": 28, "border": True}
    if cfg.get("cycle") and len(items) > 1:
        idx = int(elapsed // 7) % len(items)
        return items[idx]
    active_id = cfg.get("active_id")
    return next((m for m in items if m.get("id") == active_id), items[0])


def render(c, elapsed: float, ctx: dict):
    cfg = ctx["settings"].get("messages", {})
    msg = _pick_item(cfg, elapsed)

    fg = parse_color(msg.get("color"), (255, 255, 255))
    accent = parse_color(msg.get("accent"), (255, 170, 20))
    title = str(msg.get("title") or "").strip()
    body = str(msg.get("text") or "").strip() or "(empty message)"
    mode = msg.get("mode", "static")
    align = msg.get("align", "center")
    anchor = "l" if align == "left" else ("r" if align == "right" else "c")
    x_pos = 6 if anchor == "l" else (W - 6 if anchor == "r" else W // 2)

    if msg.get("border", True):
        c.frame(FAINT, 1)

    top_y = 6
    if title:
        c.text(W // 2, 13, title.upper(), SMALL, accent, anchor="c", room=W - 10)
        c.hline(17, accent, 8, W - 9)
        top_y = 21

    if mode == "scroll":
        y_mid = (top_y + H - 6) // 2 + 6
        c.scroll(5, y_mid, W - 10, body, BIG, fg, elapsed, speed=float(msg.get("speed", 30)), wait=0.8)
    elif mode == "pages":
        lines = wrap_all(body, SMALL, W - 12)
        per_page = 3 if title else 4
        pages = [lines[i:i + per_page] for i in range(0, len(lines), per_page)] or [[""]]
        p_idx = int(elapsed // 3.5) % len(pages)
        page_lines = pages[p_idx]
        line_h = 12
        start_y = top_y + max(10, ((H - top_y - 8) - len(page_lines) * line_h) // 2 + 9)
        for i, line in enumerate(page_lines):
            c.text(x_pos, start_y + i * line_h, line, SMALL, fg, anchor=anchor)
        if len(pages) > 1:
            dot_w = len(pages) * 6 - 2
            dx0 = (W - dot_w) // 2
            for i in range(len(pages)):
                col = accent if i == p_idx else DIM
                c.d.rectangle((dx0 + i * 6, H - 5, dx0 + i * 6 + 3, H - 3), fill=col)
    else:
        # Static: pick MEDIUM if it fits nicely, otherwise SMALL
        if len(body) <= 28 and "\n" not in body:
            lines = wrap_text(body, MEDIUM, W - 12, 2)
            font_name, line_h = MEDIUM, 16
        else:
            lines = wrap_text(body, SMALL, W - 12, 3 if title else 4)
            font_name, line_h = SMALL, 12
        start_y = top_y + max(11, ((H - top_y - 4) - len(lines) * line_h) // 2 + 10)
        for i, line in enumerate(lines):
            c.text(x_pos, start_y + i * line_h, line, font_name, fg, anchor=anchor)
