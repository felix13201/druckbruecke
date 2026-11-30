"""Kleines Paket-Logo (PNG) ohne externe Bibliotheken: stilisierter Drucker."""

from __future__ import annotations

import struct
import zlib

SIZE = 128
SS = 4  # Supersampling für weiche Kanten


def _png(width: int, height: int, rgba: bytes) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + rgba[y * width * 4:(y + 1) * width * 4] for y in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _inside_round_rect(x: float, y: float, r: tuple[float, float, float, float], radius: float) -> bool:
    x0, y0, x1, y1 = r
    if x < x0 or x > x1 or y < y0 or y > y1:
        return False
    cx = min(max(x, x0 + radius), x1 - radius)
    cy = min(max(y, y0 + radius), y1 - radius)
    return (x - cx) ** 2 + (y - cy) ** 2 <= radius ** 2


def printer_icon(body: tuple[int, int, int], accent: tuple[int, int, int]) -> bytes:
    """Erzeugt ein 128x128-PNG. Formen in 0..128-Koordinaten, in Zeichenreihenfolge."""
    paper = (255, 255, 255)
    outline = (60, 64, 72)
    shapes = [
        # (Rechteck, Radius, Farbe)
        ((34, 10, 94, 52), 4, outline),
        ((37, 13, 91, 52), 2, paper),
        ((12, 44, 116, 98), 14, body),
        ((24, 80, 104, 92), 4, tuple(max(0, c - 40) for c in body)),
        ((34, 84, 94, 120), 4, outline),
        ((37, 84, 91, 117), 2, paper),
        ((96, 54, 106, 62), 4, accent),
    ]
    lines = [((44, 96, 84, 99), 1, (170, 176, 186)), ((44, 104, 76, 107), 1, (170, 176, 186))]
    w = h = SIZE * SS
    pixels = bytearray(SIZE * SIZE * 4)
    acc = [[0, 0, 0, 0] for _ in range(SIZE * SIZE)]
    all_shapes = shapes + lines
    for py in range(h):
        y = (py + 0.5) / SS
        for px in range(w):
            x = (px + 0.5) / SS
            color = None
            for rect, radius, col in all_shapes:
                if _inside_round_rect(x, y, rect, radius):
                    color = col
            if color is not None:
                a = acc[(py // SS) * SIZE + (px // SS)]
                a[0] += color[0]
                a[1] += color[1]
                a[2] += color[2]
                a[3] += 1
    n = SS * SS
    for i, (r, g, b, cnt) in enumerate(acc):
        if cnt:
            pixels[i * 4:i * 4 + 4] = bytes((r // cnt, g // cnt, b // cnt, 255 * cnt // n))
    return _png(SIZE, SIZE, bytes(pixels))


_CACHE: dict[str, bytes] = {}


def logo(kind: str) -> bytes:
    if kind not in _CACHE:
        if kind == "driver":
            _CACHE[kind] = printer_icon(body=(120, 128, 140), accent=(255, 196, 0))
        else:
            _CACHE[kind] = printer_icon(body=(0, 112, 192), accent=(80, 220, 120))
    return _CACHE[kind]
