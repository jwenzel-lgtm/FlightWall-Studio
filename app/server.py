"""FlightWall Studio server: renders 128x64 frames at 12 FPS, serves the web studio,
and streams compatible RGB565 frames to any flashed FlightWall Mini on /wall."""
import asyncio
import datetime
import ipaddress
import json
import os
import re
import socket
import time
import uuid

from aiohttp import ClientSession, WSMsgType, web
from PIL import Image

from . import feed
from .canvas import Canvas, H, W, ease_out, rgb565
from .config import ConfigStore, deep_merge
from .media import MediaLibrary, ffmpeg_path
from .playlist import PlaylistManager
from .screens import SCREENS, render_screen
from .sources.flights import FlightSource

FPS = 12
DARK_FRAME = bytes(W * H * 2)
TRANSITION_SEC = 0.40
PORT = int(os.environ.get("STUDIO_PORT", "8770"))


class StudioEngine:
    def __init__(self, data_dir: str | None = None):
        self.store = ConfigStore(data_dir) if data_dir else ConfigStore()
        self.media = MediaLibrary(self.store.data_dir)
        self.flights = FlightSource()
        self.playlist = PlaylistManager()
        self.watchers: set[web.WebSocketResponse] = set()
        self.walls: dict[str, dict] = {}
        self.frame: bytes = DARK_FRAME
        self.events: list[dict] = []
        self.started_at = time.time()
        self.last_frame_at = 0.0
        self.http: ClientSession | None = None
        self.log("FlightWall Studio started (simulator ready)")

    def log(self, text: str):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.events.insert(0, {"time": ts, "text": text})
        del self.events[25:]

    def brightness(self) -> int:
        if self.store.is_quiet_hours():
            return 0
        return max(0, min(100, int(self.store.settings.get("brightness", 75))))

    def render_one(self, screen_id: str, elapsed: float) -> Image.Image:
        c = Canvas()
        ctx = {
            "settings": self.store.settings,
            "media": self.media,
            "flights": self.flights,
        }
        render_screen(screen_id, c, elapsed, ctx)
        return c.img

    def wake_walls(self):
        for link in self.walls.values():
            link["wake"].set()

    def status_payload(self) -> dict:
        cur = self.playlist.current
        now = time.monotonic()
        remaining = 0.0
        if cur:
            remaining = max(0.0, cur.duration - (now - cur.started_at))
        return {
            "active": {
                "id": cur.screen_id if cur else "clock",
                "label": SCREENS.get(cur.screen_id, {}).get("label", "Clock") if cur else "Clock",
                "paused": self.playlist.paused,
                "override": bool(cur and cur.override),
                "remaining": round(remaining, 1),
            },
            "screens": [
                {"id": sid, "label": info["label"], "desc": info["desc"]}
                for sid, info in SCREENS.items()
            ],
            "brightness": self.brightness(),
            "quiet_active": self.store.is_quiet_hours(),
            "ffmpeg_available": bool(ffmpeg_path()),
            "settings": self.store.settings,
            "media": {"images": self.media.images, "videos": self.media.videos},
            "flights": {
                "status": self.flights.status(self.store.settings.get("flights", {})),
                "planes": self.flights.filtered(self.store.settings.get("flights", {}))[:12],
            },
            "walls": [
                {
                    "id": wid,
                    "version": winfo["version"],
                    "signal": winfo["signal"],
                    "heap": winfo["free"],
                    "connected_sec": int(time.time() - winfo["since"]),
                }
                for wid, winfo in self.walls.items()
            ],
            "events": self.events[:12],
            "uptime_sec": int(time.time() - self.started_at),
        }

    async def broadcast_status(self):
        self.wake_walls()
        payload = json.dumps(self.status_payload())
        for ws in list(self.watchers):
            try:
                await ws.send_str(payload)
            except (ConnectionError, RuntimeError):
                self.watchers.discard(ws)

    async def broadcast_frame(self, raw: bytes):
        self.wake_walls()
        for ws in list(self.watchers):
            if ws.closed or ws._writer.transport is None:
                continue
            if ws._writer.transport.get_write_buffer_size() > 400_000:
                continue
            try:
                await ws.send_bytes(raw)
            except (ConnectionError, RuntimeError):
                self.watchers.discard(ws)

    async def render_loop(self):
        last_status_push = 0.0
        while True:
            t0 = time.monotonic()
            try:
                slot, changed = self.playlist.tick(self.store.settings)
                elapsed = max(0.0, t0 - slot.started_at)
                img = self.render_one(slot.screen_id, elapsed)

                if (
                    self.store.settings.get("transition", "slide") == "slide"
                    and self.playlist.previous_id
                    and elapsed < TRANSITION_SEC
                ):
                    old_img = self.render_one(self.playlist.previous_id, max(0.0, t0 - self.playlist.previous_started_at))
                    shift = int(H * ease_out(elapsed / TRANSITION_SEC))
                    blended = Image.new("RGB", (W, H))
                    blended.paste(old_img, (0, -shift))
                    blended.paste(img, (0, H - shift))
                    img = blended
                elif elapsed >= TRANSITION_SEC:
                    self.playlist.previous_id = None

                raw = rgb565(img)
                if raw != self.frame:
                    self.frame = raw
                    self.last_frame_at = time.time()
                    await self.broadcast_frame(raw)

                if changed or (t0 - last_status_push) >= 3.0:
                    last_status_push = t0
                    await self.broadcast_status()
            except Exception as e:
                print(f"[render error] {type(e).__name__}: {e}", flush=True)
                await asyncio.sleep(0.5)
            await asyncio.sleep(max(0.01, (1.0 / FPS) - (time.monotonic() - t0)))


studio: StudioEngine | None = None
routes = web.RouteTableDef()


def allowed_host(host: str, extra=()) -> bool:
    name = re.sub(r":\d+$", "", host.strip().lower()).rstrip(".")
    try:
        ipaddress.ip_address(name.strip("[]"))
        return True
    except ValueError:
        pass
    if not re.fullmatch(r"[a-z0-9_-]+(\.[a-z0-9_-]+)*", name):
        return False
    return (
        "." not in name
        or name.endswith((".local", ".lan", ".home", ".internal", ".home.arpa"))
        or name in [str(h).lower() for h in extra]
    )


def cloud_shell_host() -> str:
    """Public Web Preview hostname when running in Google Cloud Shell, else empty."""
    web_host = os.environ.get("WEB_HOST", "")
    return f"{PORT}-{web_host}".lower() if web_host else ""


@web.middleware
async def security_middleware(request, handler):
    if not allowed_host(request.host, [*(studio.store.settings.get("hosts") or ()), cloud_shell_host()]):
        raise web.HTTPForbidden(text="Host not allowed. Add this hostname to Settings -> Allowed Hosts.")
    if request.method not in ("GET", "HEAD") and request.headers.get("X-Studio") != "1" and request.headers.get("X-Wall") != "1":
        raise web.HTTPForbidden(text="Missing X-Studio header")
    resp = await handler(request)
    if not isinstance(resp, web.WebSocketResponse):
        resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


# ---- Web UI & Health ----

@routes.get("/")
async def index(request):
    return web.FileResponse(os.path.join(os.path.dirname(__file__), "static", "index.html"))


@routes.get("/healthz")
async def healthz(request):
    return web.Response(text="ok")


@routes.get("/frame")
async def get_frame(request):
    return web.Response(
        body=studio.frame,
        content_type="application/octet-stream",
        headers={"X-Light": str(studio.brightness())},
    )


# ---- Real FlightWall Mini Hardware Endpoints (100% compatible with flightwall-mini firmware) ----

@routes.get("/wall")
async def wall_stream(request):
    q = request.query
    wall_id = re.sub(r"\W", "", q.get("id", ""))[:12]
    if not wall_id:
        raise web.HTTPBadRequest(text="missing id")

    def num(key):
        val = q.get(key, "")
        return int(val) if re.fullmatch(r"-?\d{1,9}", val) else 0

    link = {
        "version": q.get("v", "")[:20],
        "signal": num("rssi"),
        "since": time.time(),
        "free": num("heap"),
        "wake": asyncio.Event(),
    }
    resp = web.StreamResponse(headers={"Content-Type": "application/octet-stream"})
    await resp.prepare(request)
    sock = request.transport.get_extra_info("socket")
    if sock is not None:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 32768)
            if hasattr(socket, "TCP_USER_TIMEOUT"):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, 20000)
        except OSError:
            pass
    request.transport.set_write_buffer_limits(0)

    old = studio.walls.get(wall_id)
    studio.walls[wall_id] = link
    if old:
        old["wake"].set()
    studio.log(f"FlightWall '{wall_id}' connected (v{link['version'] or '?'})")
    await studio.broadcast_status()

    prev_frame, prev_light, last_clock = None, None, 0.0
    try:
        while studio.walls.get(wall_id) is link:
            link["wake"].clear()
            out = b""
            cur_light = studio.brightness()
            if cur_light != prev_light:
                prev_light = cur_light
                out += feed.light(cur_light)
            now_ts = time.time()
            if now_ts - last_clock >= 5.0:
                last_clock = now_ts
                out += feed.clock(now_ts, time.localtime(now_ts).tm_gmtoff)
            cur_frame = DARK_FRAME if studio.store.is_quiet_hours() else studio.frame
            out += feed.picture(prev_frame, cur_frame)
            prev_frame = cur_frame
            if out:
                await resp.write(out)
            try:
                await asyncio.wait_for(link["wake"].wait(), timeout=5.0)
            except asyncio.TimeoutError:
                pass
    except (ConnectionError, RuntimeError):
        pass
    finally:
        if studio.walls.get(wall_id) is link:
            del studio.walls[wall_id]
            studio.log(f"FlightWall '{wall_id}' disconnected")
            await studio.broadcast_status()
    return resp


@routes.get("/alive")
async def wall_alive(request):
    link = studio.walls.get(request.query.get("id", ""))
    if link:
        for dst, key in (("signal", "rssi"), ("free", "heap")):
            val = request.query.get(key, "")
            if re.fullmatch(r"-?\d{1,9}", val):
                link[dst] = int(val)
    return web.Response(text="ok")


# ---- Browser Simulator WebSocket ----

@routes.get("/ws")
async def ws_preview(request):
    origin = request.headers.get("Origin")
    if origin and origin.split("://")[-1] not in (request.host, cloud_shell_host()):
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(heartbeat=25, max_msg_size=4096)
    await ws.prepare(request)
    await ws.send_str(json.dumps(studio.status_payload()))
    await ws.send_bytes(studio.frame)
    studio.watchers.add(ws)
    try:
        async for msg in ws:
            if msg.type == WSMsgType.ERROR:
                break
    finally:
        studio.watchers.discard(ws)
    return ws


# ---- Studio REST API ----

@routes.get("/api/status")
async def api_status(request):
    return web.json_response(studio.status_payload())


@routes.post("/api/settings")
async def api_settings(request):
    patch = await request.json()
    if not isinstance(patch, dict):
        return web.json_response({"error": "Invalid JSON body"}, status=400)

    # Keep playlist array replacement clean while deep-merging nested dicts
    playlist = patch.pop("playlist", None)
    studio.store.settings = deep_merge(studio.store.settings, patch)
    if isinstance(playlist, list):
        studio.store.settings["playlist"] = playlist
    if "brightness" in patch:
        studio.store.settings["brightness"] = max(5, min(100, int(studio.store.settings["brightness"])))
    studio.store.save()
    if "flights" in patch:
        studio.flights.trigger_refresh()
    await studio.broadcast_status()
    return web.json_response(studio.status_payload())


@routes.post("/api/show/{screen_id}")
async def api_show(request):
    sid = request.match_info["screen_id"]
    if sid not in SCREENS:
        return web.json_response({"error": f"Unknown screen '{sid}'"}, status=404)
    body = {}
    if request.can_read_body:
        try:
            body = await request.json()
        except Exception:
            body = {}
    dur = float(body.get("duration", 20))
    pin = bool(body.get("pin", False))
    studio.playlist.show_now(sid, duration=dur, pin=pin)
    studio.log(f"Showing '{SCREENS[sid]['label']}' now")
    await studio.broadcast_status()
    return web.json_response(studio.status_payload())


@routes.post("/api/control")
async def api_control(request):
    body = await request.json()
    action = body.get("action")
    if action == "next":
        studio.playlist.paused = False
        studio.playlist.next_screen(studio.store.settings)
        studio.log("Skipped to next screen")
    elif action == "toggle_pause":
        studio.playlist.paused = not studio.playlist.paused
        studio.log("Playlist paused" if studio.playlist.paused else "Playlist resumed")
    elif action == "refresh_flights":
        studio.flights.trigger_refresh()
        studio.log("Requested flight radar refresh")
    await studio.broadcast_status()
    return web.json_response(studio.status_payload())


# ---- Messages API ----

@routes.post("/api/messages")
async def api_save_message(request):
    body = await request.json()
    text = str(body.get("text") or "").strip()[:400]
    if not text:
        return web.json_response({"error": "Message text cannot be empty."}, status=400)
    msgs = studio.store.settings["messages"]
    items = msgs.setdefault("items", [])
    mid = str(body.get("id") or "").strip() or uuid.uuid4().hex[:8]
    entry = {
        "id": mid,
        "title": str(body.get("title") or "").strip()[:32],
        "text": text,
        "mode": body.get("mode") if body.get("mode") in ("static", "scroll", "pages") else "static",
        "color": str(body.get("color") or "#FFFFFF")[:7],
        "accent": str(body.get("accent") or "#FFAA14")[:7],
        "align": body.get("align") if body.get("align") in ("left", "center", "right") else "center",
        "speed": max(10, min(70, int(body.get("speed", 30)))),
        "border": bool(body.get("border", True)),
    }
    existing = next((i for i, m in enumerate(items) if m.get("id") == mid), None)
    if existing is not None:
        items[existing] = entry
    else:
        items.insert(0, entry)
    msgs["active_id"] = mid
    studio.store.save()
    if body.get("show_now", True):
        studio.playlist.show_now("messages", duration=20)
    studio.log(f"Saved message '{entry['title'] or entry['text'][:18]}'")
    await studio.broadcast_status()
    return web.json_response(studio.status_payload())


@routes.delete("/api/messages/{msg_id}")
async def api_delete_message(request):
    mid = request.match_info["msg_id"]
    msgs = studio.store.settings["messages"]
    msgs["items"] = [m for m in msgs.get("items", []) if m.get("id") != mid]
    if msgs.get("active_id") == mid:
        msgs["active_id"] = msgs["items"][0]["id"] if msgs["items"] else ""
    studio.store.save()
    await studio.broadcast_status()
    return web.json_response(studio.status_payload())


# ---- Images & GIFs API ----

@routes.post("/api/media/image")
async def api_upload_image(request):
    reader = await request.multipart()
    raw = b""
    filename = "image.png"
    fit = studio.store.settings.get("images", {}).get("fit", "cover")
    while True:
        part = await reader.next()
        if part is None:
            break
        if part.name == "file":
            filename = part.filename or filename
            raw = await part.read(decode=False)
        elif part.name == "fit":
            fit = (await part.text()).strip() or fit
    if not raw:
        return web.json_response({"error": "No image file uploaded."}, status=400)
    try:
        meta = studio.media.add_image(raw, filename, fit=fit)
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)

    studio.store.settings["images"]["active_id"] = meta["id"]
    # Auto-enable Images in playlist on first upload
    for item in studio.store.settings["playlist"]:
        if item["id"] == "images":
            item["enabled"] = True
    studio.store.save()
    studio.playlist.show_now("images", duration=16)
    studio.log(f"Uploaded image '{meta['name']}'")
    await studio.broadcast_status()
    return web.json_response(studio.status_payload())


@routes.delete("/api/media/image/{item_id}")
async def api_delete_image(request):
    iid = request.match_info["item_id"]
    studio.media.delete_image(iid)
    if studio.store.settings["images"].get("active_id") == iid:
        studio.store.settings["images"]["active_id"] = studio.media.images[0]["id"] if studio.media.images else ""
    studio.store.save()
    await studio.broadcast_status()
    return web.json_response(studio.status_payload())


@routes.get("/api/media/image/{item_id}/thumb")
async def api_image_thumb(request):
    p = studio.media.image_thumb_path(request.match_info["item_id"])
    if not p:
        raise web.HTTPNotFound()
    return web.FileResponse(p)


# ---- Video-to-Display API ----

@routes.post("/api/media/video")
async def api_upload_video(request):
    reader = await request.multipart()
    raw = b""
    filename = "clip.mp4"
    start_sec, duration_sec, fps, fit = 0.0, 6.0, 8, "cover"
    while True:
        part = await reader.next()
        if part is None:
            break
        if part.name == "file":
            filename = part.filename or filename
            raw = await part.read(decode=False)
        elif part.name == "start":
            try:
                start_sec = float((await part.text()).strip() or 0)
            except ValueError:
                pass
        elif part.name == "duration":
            try:
                duration_sec = float((await part.text()).strip() or 6)
            except ValueError:
                pass
        elif part.name == "fps":
            try:
                fps = int((await part.text()).strip() or 8)
            except ValueError:
                pass
        elif part.name == "fit":
            fit = (await part.text()).strip() or "cover"

    if not raw:
        return web.json_response({"error": "No video file uploaded."}, status=400)
    try:
        meta = await studio.media.add_video(raw, filename, start_sec=start_sec, duration_sec=duration_sec, fps=fps, fit=fit)
    except (ValueError, RuntimeError) as e:
        return web.json_response({"error": str(e)}, status=400)

    studio.store.settings["video"]["active_id"] = meta["id"]
    for item in studio.store.settings["playlist"]:
        if item["id"] == "video":
            item["enabled"] = True
    studio.store.save()
    studio.playlist.show_now("video", duration=max(10.0, meta["duration"] * 2))
    studio.log(f"Converted video '{meta['name']}' ({meta['frames']} frames @ {meta['fps']} fps)")
    await studio.broadcast_status()
    return web.json_response(studio.status_payload())


@routes.delete("/api/media/video/{item_id}")
async def api_delete_video(request):
    vid = request.match_info["item_id"]
    studio.media.delete_video(vid)
    if studio.store.settings["video"].get("active_id") == vid:
        studio.store.settings["video"]["active_id"] = studio.media.videos[0]["id"] if studio.media.videos else ""
    studio.store.save()
    await studio.broadcast_status()
    return web.json_response(studio.status_payload())


@routes.get("/api/media/video/{item_id}/thumb")
async def api_video_thumb(request):
    p = studio.media.video_thumb_path(request.match_info["item_id"])
    if not p:
        raise web.HTTPNotFound()
    return web.FileResponse(p)


# ---- App Lifecycle ----

async def lifecycle(app):
    global studio
    studio = StudioEngine()
    studio.http = ClientSession(headers={"User-Agent": "FlightWall-Studio/1.0"})
    tasks = [
        asyncio.create_task(studio.render_loop()),
        asyncio.create_task(studio.flights.run_loop(studio.http, lambda: studio.store.settings)),
    ]
    print(f"FlightWall Studio ready -> http://localhost:{PORT}", flush=True)
    yield
    for t in tasks:
        t.cancel()
    await studio.http.close()


def create_app() -> web.Application:
    app = web.Application(middlewares=[security_middleware], client_max_size=30 * 1024 * 1024)
    app.add_routes(routes)
    app.cleanup_ctx.append(lifecycle)
    return app


def main():
    web.run_app(create_app(), port=PORT, access_log=None)


if __name__ == "__main__":
    main()
