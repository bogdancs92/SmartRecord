"""Draws smartrecord/smartrecord.ico (a "record" button), with no dependencies.

Run it again only to change the design:  python packaging/make_icon.py [preview.png]
"""
from __future__ import annotations

import math
import struct
import sys
import zlib
from pathlib import Path

SIZES = (16, 24, 32, 48, 64, 128, 256)
BACKGROUND, RING, DOT = (27, 36, 51), (240, 244, 248), (229, 56, 59)
OUT = Path(__file__).resolve().parent.parent / "smartrecord" / "smartrecord.ico"


def _coverage(distance: float) -> float:
    """Anti-aliasing: how much of a pixel lies inside a shape, from its signed distance (in pixels)."""
    return min(1.0, max(0.0, 0.5 - distance))


def _over(dst: tuple[float, float, float, float], rgb: tuple[int, int, int], alpha: float):
    """Paints `rgb` with opacity `alpha` over the pixel `dst` = (r, g, b, a)."""
    out_a = alpha + dst[3] * (1 - alpha)
    if out_a <= 0:
        return 0.0, 0.0, 0.0, 0.0
    channels = [(rgb[i] * alpha + dst[i] * dst[3] * (1 - alpha)) / out_a for i in range(3)]
    return (*channels, out_a)


def render(size: int) -> list[list[tuple[int, int, int, int]]]:
    """RGBA pixels, top row first."""
    centre = size / 2
    half, radius = size * 0.47, size * 0.20  # rounded square with a small margin
    small = size <= 24  # no room for a ring: a bigger dot instead
    dot_radius = size * (0.30 if small else 0.22)
    ring_radius, ring_width = size * 0.34, max(1.0, size * 0.055)
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            px, py = x + 0.5 - centre, y + 0.5 - centre
            qx, qy = abs(px) - (half - radius), abs(py) - (half - radius)
            box = math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - radius
            distance = math.hypot(px, py)
            pixel = (0.0, 0.0, 0.0, 0.0)
            pixel = _over(pixel, BACKGROUND, _coverage(box))
            if not small:
                pixel = _over(pixel, RING, _coverage(abs(distance - ring_radius) - ring_width / 2))
            pixel = _over(pixel, DOT, _coverage(distance - dot_radius))
            row.append((round(pixel[0]), round(pixel[1]), round(pixel[2]), round(pixel[3] * 255)))
        rows.append(row)
    return rows


def png(pixels: list[list[tuple[int, int, int, int]]]) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    size = len(pixels)
    raw = b"".join(b"\x00" + bytes(v for pixel in row for v in pixel) for row in pixels)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def dib(pixels: list[list[tuple[int, int, int, int]]]) -> bytes:
    """The classic icon image format: a bottom-up 32-bit BGRA bitmap followed by an (unused) 1-bit mask."""
    size = len(pixels)
    body = b"".join(bytes(v for r, g, b, a in row for v in (b, g, r, a)) for row in reversed(pixels))
    mask = bytes(((size + 31) // 32) * 4 * size)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(body) + len(mask), 0, 0, 0, 0)
    return header + body + mask


def build() -> tuple[bytes, bytes]:
    images = []
    for size in SIZES:
        pixels = render(size)
        images.append((size, png(pixels) if size >= 256 else dib(pixels)))
    offset = 6 + 16 * len(images)
    directory, data = b"", b""
    for size, image in images:
        directory += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image), offset + len(data))
        data += image
    return struct.pack("<HHH", 0, 1, len(images)) + directory + data, png(render(256))


def main() -> None:
    icon, preview = build()
    OUT.write_bytes(icon)
    print(f"Wrote {OUT} ({len(icon) // 1024} KB, sizes {', '.join(map(str, SIZES))})")
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_bytes(preview)
        print("Preview:", sys.argv[1])


if __name__ == "__main__":
    main()
