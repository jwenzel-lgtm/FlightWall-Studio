"""Image, animated GIF, and short Video-to-Display conversion and storage."""
import asyncio
import io
import json
import os
import shutil
import tempfile
import time
import uuid

from PIL import Image, ImageFilter, ImageOps, ImageSequence

from .canvas import H, W

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_GIF_FRAMES = 120
MAX_VIDEO_BYTES = 25 * 1024 * 1024
MAX_VIDEO_SECONDS = 12.0
MIN_VIDEO_FPS = 4
MAX_VIDEO_FPS = 12
RAW_FRAME_BYTES = W * H * 3


def ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")


def fit_frame(img: Image.Image, fit: str = "cover", sharpen: bool = True) -> Image.Image:
    rgb = img.convert("RGB")
    if fit == "contain":
        copy = rgb.copy()
        copy.thumbnail((W, H), Image.LANCZOS)
        out = Image.new("RGB", (W, H), (0, 0, 0))
        out.paste(copy, ((W - copy.width) // 2, (H - copy.height) // 2))
    else:
        out = ImageOps.fit(rgb, (W, H), method=Image.LANCZOS, centering=(0.5, 0.5))
    if sharpen:
        out = out.filter(ImageFilter.UnsharpMask(radius=1, percent=55, threshold=0))
    return out


class MediaLibrary:
    def __init__(self, data_dir: str):
        self.images_dir = os.path.join(data_dir, "images")
        self.videos_dir = os.path.join(data_dir, "videos")
        os.makedirs(self.images_dir, exist_ok=True)
        os.makedirs(self.videos_dir, exist_ok=True)
        self.images_meta_path = os.path.join(self.images_dir, "index.json")
        self.videos_meta_path = os.path.join(self.videos_dir, "index.json")
        self.images: list[dict] = self._load(self.images_meta_path)
        self.videos: list[dict] = self._load(self.videos_meta_path)
        self._image_cache: dict[str, tuple[list[Image.Image], list[float]]] = {}
        self._video_cache: dict[str, bytes] = {}

    @staticmethod
    def _load(path: str) -> list[dict]:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    @staticmethod
    def _save(path: str, items: list[dict]):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=2)
        os.replace(tmp, path)

    def add_image(self, raw_bytes: bytes, filename: str, fit: str = "cover") -> dict:
        if len(raw_bytes) > MAX_IMAGE_BYTES:
            raise ValueError("Image is larger than the 10 MB limit.")
        fit = "contain" if fit == "contain" else "cover"
        try:
            src = Image.open(io.BytesIO(raw_bytes))
            src.load()
        except Exception as e:
            raise ValueError(f"Could not read image: {e}") from e

        item_id = uuid.uuid4().hex[:10]
        is_animated = bool(getattr(src, "is_animated", False) and getattr(src, "n_frames", 1) > 1)
        frames, durations = [], []

        if is_animated:
            for idx, frame in enumerate(ImageSequence.Iterator(src)):
                if idx >= MAX_GIF_FRAMES:
                    break
                frames.append(fit_frame(frame.copy(), fit=fit, sharpen=False))
                dur = int(frame.info.get("duration", 100) or 100)
                durations.append(max(40, min(2000, dur)))
            out_file = f"{item_id}.gif"
            frames[0].save(
                os.path.join(self.images_dir, out_file),
                save_all=True, append_images=frames[1:], duration=durations, loop=0,
            )
            thumb_file = f"{item_id}_thumb.png"
            frames[0].save(os.path.join(self.images_dir, thumb_file), format="PNG")
        else:
            fitted = fit_frame(src, fit=fit, sharpen=True)
            out_file = thumb_file = f"{item_id}.png"
            fitted.save(os.path.join(self.images_dir, out_file), format="PNG")
            frames, durations = [fitted], [1000]

        meta = {
            "id": item_id,
            "name": os.path.basename(filename or "image.png")[:64],
            "file": out_file,
            "thumb": thumb_file,
            "fit": fit,
            "animated": is_animated,
            "frames": len(frames),
            "created_at": int(time.time()),
        }
        self.images.insert(0, meta)
        self._save(self.images_meta_path, self.images)
        self._image_cache[item_id] = (frames, [d / 1000.0 for d in durations])
        return meta

    def delete_image(self, item_id: str) -> bool:
        target = next((x for x in self.images if x["id"] == item_id), None)
        if not target:
            return False
        self.images = [x for x in self.images if x["id"] != item_id]
        self._save(self.images_meta_path, self.images)
        self._image_cache.pop(item_id, None)
        for key in ("file", "thumb"):
            p = os.path.join(self.images_dir, target.get(key, ""))
            if os.path.isfile(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        return True

    def get_image_frames(self, item_id: str) -> tuple[list[Image.Image], list[float]] | None:
        if item_id in self._image_cache:
            return self._image_cache[item_id]
        meta = next((x for x in self.images if x["id"] == item_id), None)
        if not meta:
            return None
        path = os.path.join(self.images_dir, meta["file"])
        if not os.path.isfile(path):
            return None
        try:
            im = Image.open(path)
            if meta.get("animated"):
                frames = [fr.convert("RGB") for fr in ImageSequence.Iterator(im)]
                durs = [max(0.04, (fr.info.get("duration", 100) or 100) / 1000.0) for fr in ImageSequence.Iterator(im)]
            else:
                frames, durs = [im.convert("RGB")], [1.0]
            self._image_cache[item_id] = (frames, durs)
            return frames, durs
        except Exception:
            return None

    def image_thumb_path(self, item_id: str) -> str | None:
        meta = next((x for x in self.images if x["id"] == item_id), None)
        if not meta:
            return None
        p = os.path.join(self.images_dir, meta["thumb"])
        return p if os.path.isfile(p) else None

    async def add_video(
        self, raw_bytes: bytes, filename: str,
        start_sec: float = 0.0, duration_sec: float = 6.0, fps: int = 8, fit: str = "cover",
    ) -> dict:
        ff = ffmpeg_path()
        if not ff:
            raise RuntimeError("ffmpeg is not installed. Install ffmpeg (or use Docker) to convert videos.")
        if len(raw_bytes) > MAX_VIDEO_BYTES:
            raise ValueError("Video exceeds the 25 MB limit.")

        start_sec = max(0.0, min(3600.0, float(start_sec)))
        duration_sec = max(1.0, min(MAX_VIDEO_SECONDS, float(duration_sec)))
        fps = max(MIN_VIDEO_FPS, min(MAX_VIDEO_FPS, int(fps)))
        fit = "contain" if fit == "contain" else "cover"

        item_id = uuid.uuid4().hex[:10]
        raw_file = f"{item_id}.rgb24"
        raw_path = os.path.join(self.videos_dir, raw_file)
        thumb_file = f"{item_id}.png"
        thumb_path = os.path.join(self.videos_dir, thumb_file)

        if fit == "contain":
            vf = f"fps={fps},scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black"
        else:
            vf = f"fps={fps},scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H}"

        ext = os.path.splitext(filename or "clip.mp4")[1].lower()
        if ext not in (".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v", ".gif"):
            ext = ".mp4"

        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp_in:
            tmp_in.write(raw_bytes)
            in_path = tmp_in.name

        try:
            cmd = [
                ff, "-y", "-hide_banner", "-loglevel", "error",
                "-ss", f"{start_sec:.2f}", "-t", f"{duration_sec:.2f}",
                "-i", in_path, "-an", "-sn", "-dn",
                "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", raw_path,
            ]
            proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=45)
            if proc.returncode != 0:
                raise ValueError(f"Video conversion failed: {stderr.decode('utf-8', errors='ignore').strip() or 'ffmpeg error'}")
        finally:
            try:
                os.remove(in_path)
            except OSError:
                pass

        if not os.path.isfile(raw_path):
            raise ValueError("Video conversion produced no frames.")
        frame_count = os.path.getsize(raw_path) // RAW_FRAME_BYTES
        if frame_count < 1:
            os.remove(raw_path)
            raise ValueError("No video frames found in that time range.")

        with open(raw_path, "rb") as f:
            data = f.read(frame_count * RAW_FRAME_BYTES)
        with open(raw_path, "wb") as f:
            f.write(data)
        Image.frombytes("RGB", (W, H), data[:RAW_FRAME_BYTES]).save(thumb_path, format="PNG")

        meta = {
            "id": item_id,
            "name": os.path.basename(filename or "clip.mp4")[:64],
            "file": raw_file,
            "thumb": thumb_file,
            "fps": fps,
            "fit": fit,
            "frames": frame_count,
            "duration": round(frame_count / fps, 2),
            "size_kb": round(len(data) / 1024, 1),
            "created_at": int(time.time()),
        }
        self.videos.insert(0, meta)
        self._save(self.videos_meta_path, self.videos)
        self._video_cache[item_id] = data
        return meta

    def delete_video(self, item_id: str) -> bool:
        target = next((x for x in self.videos if x["id"] == item_id), None)
        if not target:
            return False
        self.videos = [x for x in self.videos if x["id"] != item_id]
        self._save(self.videos_meta_path, self.videos)
        self._video_cache.pop(item_id, None)
        for key in ("file", "thumb"):
            p = os.path.join(self.videos_dir, target.get(key, ""))
            if os.path.isfile(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        return True

    def get_video_frame(self, item_id: str, elapsed: float, loop: bool = True) -> Image.Image | None:
        meta = next((x for x in self.videos if x["id"] == item_id), None)
        if not meta:
            return None
        data = self._video_cache.get(item_id)
        if data is None:
            p = os.path.join(self.videos_dir, meta["file"])
            if not os.path.isfile(p):
                return None
            with open(p, "rb") as f:
                data = f.read()
            if len(self._video_cache) >= 4:
                self._video_cache.pop(next(iter(self._video_cache)))
            self._video_cache[item_id] = data
        count = max(1, len(data) // RAW_FRAME_BYTES)
        idx = int(elapsed * meta["fps"])
        idx = (idx % count) if loop else min(idx, count - 1)
        start = idx * RAW_FRAME_BYTES
        return Image.frombytes("RGB", (W, H), data[start:start + RAW_FRAME_BYTES])

    def video_thumb_path(self, item_id: str) -> str | None:
        meta = next((x for x in self.videos if x["id"] == item_id), None)
        if not meta:
            return None
        p = os.path.join(self.videos_dir, meta["thumb"])
        return p if os.path.isfile(p) else None
