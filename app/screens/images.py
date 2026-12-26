"""Images, animated GIFs, and slideshow screen."""
from ..canvas import AMBER, DIM, FAINT, SMALL, TINY, W


def render(c, elapsed: float, ctx: dict):
    media = ctx["media"]
    cfg = ctx["settings"].get("images", {})
    items = media.images

    if not items:
        c.frame(FAINT, 1)
        c.text(W // 2, 26, "NO IMAGES YET", SMALL, AMBER, anchor="c")
        c.text(W // 2, 40, "Upload PNG, JPG or GIF", TINY, DIM, anchor="c")
        c.text(W // 2, 50, "in the Images tab", TINY, DIM, anchor="c")
        return

    if cfg.get("slideshow", True) and len(items) > 1:
        sec = max(3, int(cfg.get("slide_seconds", 8)))
        item = items[int(elapsed // sec) % len(items)]
        local_t = elapsed % sec
    else:
        active_id = cfg.get("active_id")
        item = next((x for x in items if x["id"] == active_id), items[0])
        local_t = elapsed

    loaded = media.get_image_frames(item["id"])
    if not loaded:
        c.text(W // 2, 34, "IMAGE MISSING", SMALL, AMBER, anchor="c")
        return

    frames, durs = loaded
    if len(frames) == 1:
        c.paste_image(frames[0], 0, 0)
        return

    total = sum(durs) or 1.0
    t = local_t % total
    acc = 0.0
    chosen = frames[0]
    for fr, d in zip(frames, durs):
        acc += d
        if t < acc:
            chosen = fr
            break
    c.paste_image(chosen, 0, 0)
