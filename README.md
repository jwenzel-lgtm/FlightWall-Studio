# FlightWall Studio

A beginner-friendly web studio and live simulator for turning a **FlightWall Mini (128x64 LED wall)** into a customizable display — with zero hardware needed to start building.

## What You Get

- **Live 128x64 Virtual Wall** right at the top of your browser so you see every change immediately.
- **Clock & Date** with 12h/24h toggle, seconds progress bar, and custom LED colors.
- **Custom Messages** with static, scrolling ticker, and multi-page modes.
- **Images & Animated GIFs** with automatic crop/fit to 128x64 and slideshow playback.
- **Short Video Clips (Video-to-Display)** converted via `ffmpeg` into lightweight LED frames (up to 12 seconds).
- **Live Overhead Flights + Mini Radar** powered by free `adsb.fi` data (no API key needed) plus a built-in **Demo Mode** for testing anytime.
- **100% Compatible with `flightwall-mini` Firmware**: serves the exact same `/wall`, `/alive`, and `/frame` RGB565 endpoints on port `8770`, so you can connect a flashed FlightWall Mini later without rewriting anything.

---

## Quick Start (No Hardware Needed)

### Option A: Run with Python (easiest)

1. Make sure **Python 3.10+** is installed.
2. Open a terminal inside this folder and run:

```bash
pip install -r requirements.txt
python -m app
```

3. Open your browser to **http://localhost:8770**.

> **Want Video Uploads locally?** Install `ffmpeg` (macOS: `brew install ffmpeg`, Windows: `winget install Gyan.FFmpeg`, Linux: `sudo apt install ffmpeg`). Everything else works even without `ffmpeg`.

### Option B: Run with Docker (includes `ffmpeg` automatically)

```bash
docker compose up --build
```

Then open **http://localhost:8770**.

---

## Upload to Your Own GitHub Repository

1. Create a new empty repository on GitHub named **`FlightWall-Studio`** (do not add a README there if you want a clean push).
2. Inside this folder, run:

```bash
git init
git add .
git commit -m "Initial FlightWall Studio v1.0"
git branch -M main
git remote add origin https://github.com/YOUR-USERNAME/FlightWall-Studio.git
git push -u origin main
```

---

## Connecting a Real FlightWall Mini Later

FlightWall Studio speaks the exact same 128x64 RGB565 protocol used by the `flightwall-mini` ESP32-S3 firmware (`GET /wall` and `GET /alive` on port `8770`).

- **Hardware note:** The existing community firmware was tested on the fixed-power-cable FlightWall Mini containing an **HD-WF2 (rev V7.2)** board with an **ESP32-S3**. Newer USB-C models may differ inside—always check your hardware revision and back up factory firmware before flashing.
- Once your wall is running compatible firmware, simply point it at `http://YOUR-COMPUTER-IP:8770`. It will show up automatically in the **Overview** tab.

## Project Layout

```text
app/
├── server.py        # Web server, REST API, simulator WebSocket, /wall hardware feed
├── canvas.py        # 128x64 drawing canvas, pixel fonts, RGB565 converter
├── feed.py          # FlightWall Mini binary wire protocol
├── config.py        # Auto-saved data/settings.json
├── media.py         # Image/GIF fitting and ffmpeg video-to-LED converter
├── playlist.py      # Rotation, durations, Show Now, Pause/Pin
├── screens/         # 1 file = 1 screen (clock, messages, images, video, flights)
├── sources/         # Live adsb.fi radar + Demo Mode
└── static/          # Clean browser Studio dashboard
fonts/               # Crisp X11 BDF bitmap fonts
```

## Credits

- Built to stay compatible with the `flightwall-mini` ESP32-S3 protocol and X11 bitmap fonts.
- Live aircraft positions powered by [adsb.fi](https://adsb.fi/) (free for personal use) and route lookups by [adsbdb](https://www.adsbdb.com/).
