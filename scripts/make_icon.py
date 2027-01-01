"""Draw Manthan's icon (a churning spiral) with numpy and write PNG + ICO files.

No image library needed: shapes are drawn as distance fields with 4x supersampling,
then encoded as PNG by hand.   python scripts/make_icon.py
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent.parent / "manthan" / "assets"
INDIGO = (0x2F, 0x3F, 0x9E)
CREAM = (0xFF, 0xF6, 0xE6)
SAFFRON = (0xF0, 0xA0, 0x50)


def spiral_points(n: int = 700) -> np.ndarray:
    pts = []
    for i in range(n):
        t = 0.35 * math.pi + (3.9 * math.pi) * i / (n - 1)
        r = 13 + 6.1 * t
        pts.append((128 + r * math.cos(t), 128 - r * math.sin(t)))
    return np.array(pts)


def render(size: int, ss: int = 4) -> np.ndarray:
    n = size * ss
    scale = 256 / n
    ys, xs = np.mgrid[0:n, 0:n].astype(np.float32)
    x = (xs + 0.5) * scale
    y = (ys + 0.5) * scale
    # rounded square
    half, radius = 122.0, 58.0
    qx = np.abs(x - 128) - (half - radius)
    qy = np.abs(y - 128) - (half - radius)
    d_rect = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - radius
    # spiral stroke: distance to a polyline
    pts = spiral_points()
    d_sp = np.full(x.shape, 1e9, dtype=np.float32)
    for (ax, ay), (bx, by) in zip(pts[:-1], pts[1:]):
        vx, vy = bx - ax, by - ay
        L2 = vx * vx + vy * vy
        t = np.clip(((x - ax) * vx + (y - ay) * vy) / L2, 0, 1)
        d = np.hypot(x - (ax + t * vx), y - (ay + t * vy))
        np.minimum(d_sp, d, out=d_sp)
    stroke = 17.0 if size >= 48 else 22.0       # thicker at tiny sizes so it stays visible
    end = pts[-1]
    d_dot = np.hypot(x - 128, y - 128) - (15.0 if size >= 48 else 19.0)
    d_tail = np.hypot(x - end[0], y - end[1]) - stroke * 0.5

    img = np.zeros((n, n, 4), dtype=np.float32)
    inside = (d_rect <= 0).astype(np.float32)
    img[..., :3] = INDIGO
    img[..., 3] = inside * 255
    spiral = (d_sp <= stroke / 2).astype(np.float32) * inside
    img[..., :3] = img[..., :3] * (1 - spiral[..., None]) + np.array(CREAM) * spiral[..., None]
    dot = ((d_dot <= 0) | (d_tail <= 0)).astype(np.float32) * inside
    img[..., :3] = img[..., :3] * (1 - dot[..., None]) + np.array(SAFFRON) * dot[..., None]
    # downsample (box filter) with premultiplied alpha
    a = img[..., 3:4] / 255
    prem = np.concatenate([img[..., :3] * a, a], axis=2)
    prem = prem.reshape(size, ss, size, ss, 4).mean(axis=(1, 3))
    alpha = prem[..., 3:4]
    rgb = np.where(alpha > 0, prem[..., :3] / np.maximum(alpha, 1e-6), 0)
    return np.concatenate([rgb, alpha * 255], axis=2).round().clip(0, 255).astype(np.uint8)


def png_bytes(rgba: np.ndarray) -> bytes:
    h, w, _ = rgba.shape
    raw = b"".join(b"\x00" + rgba[row].tobytes() for row in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def ico_bytes(pngs: dict[int, bytes]) -> bytes:
    sizes = sorted(pngs)
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = 6 + 16 * len(sizes)
    entries, blobs = b"", b""
    for s in sizes:
        data = pngs[s]
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        blobs += data
    return header + entries + blobs


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    pngs = {s: png_bytes(render(s)) for s in (16, 24, 32, 48, 64, 128, 256)}
    (OUT / "manthan.png").write_bytes(pngs[256])
    (OUT / "manthan.ico").write_bytes(ico_bytes(pngs))
    print("icons written to", OUT)


if __name__ == "__main__":
    main()
