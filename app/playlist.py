"""Playlist rotation, manual override, and pause/pin support."""
import time
from dataclasses import dataclass


@dataclass
class ActiveSlot:
    screen_id: str
    started_at: float
    duration: float
    override: bool = False


class PlaylistManager:
    def __init__(self):
        self.current: ActiveSlot | None = None
        self.previous_id: str | None = None
        self.previous_started_at: float = 0.0
        self.paused: bool = False
        self._cursor: int = 0

    def enabled_items(self, settings: dict) -> list[dict]:
        items = [p for p in settings.get("playlist", []) if p.get("enabled")]
        return items or [{"id": "clock", "enabled": True, "duration": 15}]

    def show_now(self, screen_id: str, duration: float = 15.0, pin: bool = False):
        now = time.monotonic()
        if self.current and self.current.screen_id != screen_id:
            self.previous_id = self.current.screen_id
            self.previous_started_at = self.current.started_at
        self.current = ActiveSlot(screen_id=screen_id, started_at=now, duration=max(4.0, float(duration)), override=True)
        if pin:
            self.paused = True

    def next_screen(self, settings: dict):
        items = self.enabled_items(settings)
        now = time.monotonic()
        if self.current:
            self.previous_id = self.current.screen_id
            self.previous_started_at = self.current.started_at
        self._cursor %= len(items)
        item = items[self._cursor]
        self._cursor = (self._cursor + 1) % len(items)
        self.current = ActiveSlot(screen_id=item["id"], started_at=now, duration=float(item["duration"]), override=False)

    def tick(self, settings: dict) -> tuple[ActiveSlot, bool]:
        now = time.monotonic()
        if self.current is None:
            self.next_screen(settings)
            return self.current, True
        if self.paused:
            return self.current, False
        if now - self.current.started_at >= self.current.duration:
            items = self.enabled_items(settings)
            if len(items) == 1 and self.current.screen_id == items[0]["id"] and not self.current.override:
                self.current.started_at = now
                self.current.duration = float(items[0]["duration"])
                return self.current, False
            self.next_screen(settings)
            return self.current, True
        return self.current, False
