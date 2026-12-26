"""128x64 LED drawing canvas with crisp BDF pixel fonts and RGB565 export."""
import math
import os
import unicodedata
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

W, H = 128, 64
FONT_DIR = os.environ.get("STUDIO_FONTS", os.path.join(os.path.dirname(__file__), "..", "fonts"))

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)
AMBER = (255, 170, 20)
SKY = (90, 195, 255)
CYAN = (40, 225, 235)
GREEN = (60, 225, 110)
RED = (255, 65, 55)
GOLD = (245, 185, 25)
PURPLE = (185, 115, 255)
SOFT = (180, 190, 204)
DIM = (96, 106, 122)
FAINT = (30, 35, 44)

TINY, MONO = "4x6", "5x8"
SMALL, SMALL_LIGHT, SEMI, MEDIUM, BIG, LARGE, HUGE = (
    "helvB08", "helvR08", "helvB10", "helvB12", "helvB14", "helvB18", "helvB24",
)


def parse_color(value, default=WHITE):
    if isinstance(value, (tuple, list)) and len(value) == 3:
        return tuple(max(0, min(255, int(c))) for c in value)
    if isinstance(value, str):
        s = value.strip().lstrip("#")
        if len(s) == 6:
            try:
                return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
            except ValueError:
                pass
    return default


class BDFFont:
    def __init__(self, name: str):
        self.name = name
        self.glyphs = {}
        self.ascent = 8
        path = os.path.join(FONT_DIR, f"{name}.bdf")
        if not os.path.exists(path):
            self._fallback = ImageFont.load_default()
            return
        self._fallback = None
        code = None
        w = h = xo = yo = advance = 0
        with open(path, encoding="latin-1") as f:
            lines = iter(f.read().splitlines())
        for line in lines:
            parts = line.split(" ")
            tag = parts[0]
            if tag == "FONT_ASCENT":
                self.ascent = int(parts[1])
            elif tag == "ENCODING":
                code = int(parts[1])
            elif tag == "DWIDTH":
                advance = int(parts[1])
            elif tag == "BBX":
                w, h, xo, yo = map(int, parts[1:5])
            elif tag == "BITMAP":
                rows = []
                for _ in range(h):
                    row = next(lines).strip()
                    rows.append(int(row, 16) >> (len(row) * 4 - w) if w else 0)
                if code is not None and code >= 0:
                    self.glyphs[code] = (w, rows, xo, yo, advance)

    def clean(self, text: str) -> str:
        if self._fallback is not None:
            return str(text)
        out = []
        swaps = {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...", "→": "->"}
        for ch in str(text):
            if ord(ch) in self.glyphs:
                out.append(ch)
                continue
            ch = swaps.get(ch, ch)
            out.append("".join(c for c in unicodedata.normalize("NFKD", ch) if ord(c) in self.glyphs))
        return "".join(out)

    @lru_cache(maxsize=2048)
    def mask(self, text: str):
        text = str(text)
        if self._fallback is not None:
            box = self._fallback.getbbox(text or " ")
            w = max(1, box[2] - box[0])
            h = max(1, box[3] - box[1])
            img = Image.new("L", (w + 4, h + 4))
            ImageDraw.Draw(img).text((2, 2), text, fill=255, font=self._fallback)
            return img, 2, h, w
        glyphs = [self.glyphs[ord(c)] for c in self.clean(text)]
        if not glyphs:
            return Image.new("L", (1, 1)), 0, 0, 0
        top = max(yo + len(rows) for _, rows, _, yo, _ in glyphs)
        low = min(yo for _, _, _, yo, _ in glyphs)
        pad = 4
        width = sum(g[4] for g in glyphs)
        img = Image.new("L", (width + 2 * pad, max(1, top - low)))
        px = img.load()
        x = pad
        for gw, rows, xo, yo, advance in glyphs:
            for r, bits in enumerate(rows):
                y = top - (yo + len(rows)) + r
                for c in range(gw):
                    if (bits >> (gw - 1 - c)) & 1 and 0 <= x + xo + c < img.width:
                        px[x + xo + c, y] = 255
            x += advance
        return img, pad, top, width


@lru_cache(maxsize=None)
def get_font(name: str) -> BDFFont:
    return BDFFont(name)


def text_width(text: str, name: str = SMALL) -> int:
    return get_font(name).mask(str(text))[3]


def fit_text(text: str, name: str, room: int) -> str:
    text = str(text)
    if text_width(text, name) <= room:
        return text
    while text and text_width(text.rstrip() + "...", name) > room:
        text = text[:-1]
    return text.rstrip(" ,.:-") + "..."


def wrap_text(text: str, name: str, room: int, max_lines: int) -> list[str]:
    lines: list[str] = []
    for para in str(text).splitlines() or [""]:
        words = para.split()
        if not words:
            if len(lines) < max_lines:
                lines.append("")
            continue
        while words and len(lines) < max_lines - 1:
            n = next((n for n in range(len(words), 0, -1) if text_width(" ".join(words[:n]), name) <= room), 1)
            lines.append(fit_text(" ".join(words[:n]), name, room))
            words = words[n:]
        if words and len(lines) < max_lines:
            lines.append(fit_text(" ".join(words), name, room))
        if len(lines) >= max_lines:
            break
    return lines or [""]


def wrap_all(text: str, name: str, room: int) -> list[str]:
    lines: list[str] = []
    for para in str(text).splitlines() or [""]:
        words = para.split()
        if not words:
            lines.append("")
            continue
        while words:
            n = next((n for n in range(len(words), 0, -1) if text_width(" ".join(words[:n]), name) <= room), 1)
            lines.append(fit_text(" ".join(words[:n]), name, room))
            words = words[n:]
    return lines or [""]


class Canvas:
    def __init__(self, bg=BLACK):
        self.img = Image.new("RGB", (W, H), bg)
        self.d = ImageDraw.Draw(self.img)

    def text(self, x: int, y: int, text: str, name: str = SMALL, color=WHITE, anchor: str = "l", room: int | None = None) -> int:
        s = fit_text(str(text), name, room) if room is not None else str(text)
        mask, pad, top, w = get_font(name).mask(s)
        left = x - w if anchor == "r" else (x - w // 2 if anchor == "c" else x)
        self.img.paste(color, (int(left) - pad, int(y) - top), mask)
        return w

    def scroll(self, x: int, y: int, room: int, text: str, name: str, color, elapsed: float, speed: float = 28.0, wait: float = 1.0):
        s = str(text)
        w = text_width(s, name)
        if w <= room:
            self.text(x + room // 2, y, s, name, color, anchor="c")
            return
        gap = 32
        cycle = w + gap
        spd = max(8.0, min(80.0, float(speed)))
        off = int(max(0.0, (elapsed % (wait + cycle / spd)) - wait) * spd)
        mask, pad, top, _ = get_font(name).mask(s)
        strip = Image.new("L", (room, mask.height))
        for start in (-off, cycle - off):
            if start < room:
                strip.paste(mask, (start - pad, 0), mask)
        self.img.paste(color, (int(x), int(y) - top), strip)

    def bar(self, y: int, fraction: float, color, h: int = 2, x0: int = 0, x1: int = W, bg=FAINT):
        self.d.rectangle((x0, y, x1 - 1, y + h - 1), fill=bg)
        frac = max(0.0, min(1.0, float(fraction)))
        if frac > 0:
            self.d.rectangle((x0, y, x0 + max(1, round((x1 - x0) * frac)) - 1, y + h - 1), fill=color)

    def hline(self, y: int, color=FAINT, x0: int = 0, x1: int = W - 1):
        self.d.line((x0, y, x1, y), fill=color)

    def frame(self, color, thickness: int = 1):
        for i in range(thickness):
            self.d.rectangle((i, i, W - 1 - i, H - 1 - i), outline=color)

    def pill(self, x: int, y: int, label: str, bg=AMBER, fg=BLACK, font_name: str = TINY) -> int:
        pw = text_width(label, font_name) + 6
        self.d.rectangle((x, y, x + pw - 1, y + 8), fill=bg)
        self.text(x + 3, y + 7, label, font_name, fg)
        return pw

    def arrow(self, cx: int, cy: int, degrees: float, color=AMBER, radius: int = 5):
        rad = math.radians(degrees - 90.0)
        dx, dy = math.cos(rad), math.sin(rad)
        tip = (round(cx + dx * radius), round(cy + dy * radius))
        tail = (round(cx - dx * radius), round(cy - dy * radius))
        self.d.line((tail, tip), fill=color)
        for wing_deg in (145, -145):
            wr = rad + math.radians(wing_deg)
            self.d.line((tip, (round(tip[0] + math.cos(wr) * 3.2), round(tip[1] + math.sin(wr) * 3.2))), fill=color)

    def paste_image(self, img: Image.Image, x: int = 0, y: int = 0):
        if img.mode == "RGBA":
            self.img.paste(img, (x, y), img.getchannel("A"))
        else:
            self.img.paste(img.convert("RGB"), (x, y))


def ease_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def rgb565(img: Image.Image) -> bytes:
    """Convert 128x64 RGB image to little-endian RGB565 (16,384 bytes)."""
    if img.size != (W, H):
        img = img.resize((W, H), Image.NEAREST)
    if img.mode != "RGB":
        img = img.convert("RGB")
    raw = img.tobytes()
    out = bytearray(W * H * 2)
    r, g, b = raw[0::3], raw[1::3], raw[2::3]
    out[0::2] = bytes(((gg << 3) & 0xE0) | (bb >> 3) for gg, bb in zip(g, b))
    out[1::2] = bytes((rr & 0xF8) | (gg >> 5) for rr, gg in zip(r, g))
    return bytes(out)
