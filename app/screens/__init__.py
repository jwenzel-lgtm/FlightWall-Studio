"""Modular screen registry — add a new screen by adding one small file here."""
from . import clock, flights, images, messages, video

SCREENS = {
    "clock": {"label": "Clock", "desc": "Time, date, and live seconds bar", "render": clock.render},
    "flights": {"label": "Flights", "desc": "Overhead flight cards (live or demo)", "render": flights.render_cards},
    "radar": {"label": "Mini Radar", "desc": "Live radar scope of nearby aircraft", "render": flights.render_radar},
    "messages": {"label": "Messages", "desc": "Static, scrolling, or multi-page text", "render": messages.render},
    "images": {"label": "Images & GIFs", "desc": "Uploaded pictures & animations", "render": images.render},
    "video": {"label": "Video Clips", "desc": "Short converted video-to-LED clips", "render": video.render},
}


def render_screen(screen_id: str, canvas, elapsed: float, ctx: dict):
    entry = SCREENS.get(screen_id) or SCREENS["clock"]
    entry["render"](canvas, elapsed, ctx)
