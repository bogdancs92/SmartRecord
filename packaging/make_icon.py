"""Packs smartrecord/smartrecord.ico: SmartRecord's icon when nothing is recorded, a green dot on a dark square.

smartrecord/tray.py draws it, and the colours are there: the SmartRecord window wears this same icon while it is idle,
then an amber ring and a red dot like the icon next to the clock while a session runs. No other dependency.
Run this again only after changing the drawing:  python packaging/make_icon.py [preview.png]
"""
from __future__ import annotations

import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # the program is next to this folder, wherever the script is run from
from smartrecord import tray  # noqa: E402

SIZES = (16, 24, 32, 48, 64, 128, 256)
OUT = ROOT / "smartrecord" / "smartrecord.ico"


def png(size: int, bgra: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rgba = bytearray(bgra)
    rgba[0::4], rgba[2::4] = bgra[2::4], bgra[0::4]  # blue, green, red, alpha -> red, green, blue, alpha
    stride = size * 4
    raw = b"".join(b"\x00" + bytes(rgba[start:start + stride]) for start in range(0, len(rgba), stride))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def dib(size: int, bgra: bytes) -> bytes:
    """The classic icon image format: a bottom-up 32-bit BGRA bitmap followed by an (unused) 1-bit mask."""
    stride = size * 4
    body = b"".join(bgra[start:start + stride] for start in range(len(bgra) - stride, -1, -stride))  # last row first
    mask = bytes(((size + 31) // 32) * 4 * size)
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(body) + len(mask), 0, 0, 0, 0)
    return header + body + mask


def build() -> tuple[bytes, bytes]:
    """The icon file, and a PNG of its biggest image."""
    images = []
    for size in SIZES:
        pixels = tray.render(tray.IDLE, size)
        images.append((size, png(size, pixels) if size >= 256 else dib(size, pixels)))
    offset = 6 + 16 * len(images)
    directory, data = b"", b""
    for size, image in images:
        directory += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image), offset + len(data))
        data += image
    return struct.pack("<HHH", 0, 1, len(images)) + directory + data, images[-1][1]


def main() -> None:
    icon, preview = build()
    OUT.write_bytes(icon)
    print(f"Wrote {OUT} ({len(icon) // 1024} KB, sizes {', '.join(map(str, SIZES))})")
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_bytes(preview)
        print("Preview:", sys.argv[1])


if __name__ == "__main__":
    main()
