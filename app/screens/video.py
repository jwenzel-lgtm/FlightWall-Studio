"""Short converted Video-to-Display clip screen."""
from ..canvas import AMBER, DIM, FAINT, SMALL, TINY, W


def render(c, elapsed: float, ctx: dict):
    media = ctx["media"]
    cfg = ctx["settings"].get("video", {})
    items = media.videos

    if not items:
        c.frame(FAINT, 1)
        c.text(W // 2, 25, "NO VIDEO CLIPS", SMALL, AMBER, anchor="c")
        c.text(W // 2, 39, "Upload a short clip in", TINY, DIM, anchor="c")
        c.text(W // 2, 49, "the Video tab (max 12s)", TINY, DIM, anchor="c")
        return

    active_id = cfg.get("active_id")
    item = next((x for x in items if x["id"] == active_id), items[0])
    frame = media.get_video_frame(item["id"], elapsed, loop=bool(cfg.get("loop", True)))
    if frame is None:
        c.text(W // 2, 34, "CLIP UNAVAILABLE", SMALL, AMBER, anchor="c")
        return
    c.paste_image(frame, 0, 0)
