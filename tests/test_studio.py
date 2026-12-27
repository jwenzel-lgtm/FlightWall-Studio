"""Basic offline verification tests for FlightWall Studio."""
import io
import os
import tempfile
import unittest

from PIL import Image

from app import feed
from app.canvas import Canvas, H, W, rgb565
from app.config import ConfigStore
from app.media import MediaLibrary
from app.playlist import PlaylistManager
from app.screens import SCREENS, render_screen
from app.sources.flights import FlightSource


class TestFlightWallStudio(unittest.TestCase):
    def test_all_screens_render_rgb565(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(tmp)
            media = MediaLibrary(tmp)
            flights = FlightSource()
            ctx = {"settings": store.settings, "media": media, "flights": flights}
            for sid in SCREENS:
                c = Canvas()
                render_screen(sid, c, 2.5, ctx)
                self.assertEqual(c.img.size, (W, H))
                raw = rgb565(c.img)
                self.assertEqual(len(raw), W * H * 2)

    def test_feed_protocol_delta(self):
        c1 = Canvas()
        f1 = rgb565(c1.img)
        pkt_full = feed.picture(None, f1)
        self.assertTrue(pkt_full.startswith(b"F"))
        # Identical frame produces zero bytes
        self.assertEqual(feed.picture(f1, f1), b"")
        # Changing 1 pixel changes only 1 row (3 header + 8 mask + 256 row = 267 bytes)
        c2 = Canvas()
        c2.d.point((10, 5), fill=(255, 0, 0))
        f2 = rgb565(c2.img)
        pkt_delta = feed.picture(f1, f2)
        self.assertEqual(len(pkt_delta), 3 + 8 + 256)

    def test_image_and_gif_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            media = MediaLibrary(tmp)
            buf = io.BytesIO()
            Image.new("RGB", (300, 150), (20, 180, 250)).save(buf, format="PNG")
            meta = media.add_image(buf.getvalue(), "sky.png", fit="cover")
            self.assertFalse(meta["animated"])
            loaded = media.get_image_frames(meta["id"])
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded[0][0].size, (W, H))
            self.assertTrue(media.delete_image(meta["id"]))

    def test_playlist_rotation_and_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(tmp)
            pm = PlaylistManager()
            slot, changed = pm.tick(store.settings)
            self.assertTrue(changed)
            self.assertEqual(slot.screen_id, "clock")
            pm.show_now("messages", duration=10, pin=True)
            self.assertEqual(pm.current.screen_id, "messages")
            self.assertTrue(pm.paused)


if __name__ == "__main__":
    unittest.main()
