"""Binary wire protocol compatible with the FlightWall Mini ESP32-S3 firmware.

Packets: [1-byte command][2-byte little-endian length][body]
  F  frame delta: 8-byte uint64 row bitmask (bit 0 = top row) + 256 bytes RGB565 per changed row
  T  time sync:   4-byte uint32 unix epoch + 4-byte int32 UTC offset seconds
  L  brightness:  1 byte (0..100)
  U  OTA offer:   ASCII "version sha256 size"
"""
import struct

ROW, ROWS = 256, 64


def message(kind: str, body: bytes) -> bytes:
    return struct.pack("<cH", kind.encode("ascii"), len(body)) + body


def picture(old: bytes | None, new: bytes) -> bytes:
    """Send only the rows that changed since the previous frame."""
    rows = [
        y for y in range(ROWS)
        if old is None or old[y * ROW:(y + 1) * ROW] != new[y * ROW:(y + 1) * ROW]
    ]
    if not rows:
        return b""
    mask = sum(1 << y for y in rows)
    body = struct.pack("<Q", mask) + b"".join(new[y * ROW:(y + 1) * ROW] for y in rows)
    return message("F", body)


def clock(epoch: float, zone_offset: int) -> bytes:
    return message("T", struct.pack("<Ii", int(epoch), int(zone_offset)))


def light(percent: int) -> bytes:
    return message("L", bytes([max(0, min(100, int(percent)))]))


def offer(version: str, sha256: str, size: int) -> bytes:
    return message("U", f"{version} {sha256} {size}".encode("ascii"))
