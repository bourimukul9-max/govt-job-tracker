#!/usr/bin/env python3
"""Generate crisp anti-aliased PNG PWA icons using only the Python stdlib."""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent.parent / "docs" / "icons"


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _write_png(path: Path, width: int, height: int, pixels: bytes) -> None:
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)  # Filter type 0 (None)
        raw.extend(pixels[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), level=9))
        + _png_chunk(b"IEND", b"")
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


def _sd_round_rect(px: float, py: float, cx: float, cy: float, hw: float, hh: float, r: float) -> float:
    dx = abs(px - cx) - (hw - r)
    dy = abs(py - cy) - (hh - r)
    outside = math.hypot(max(dx, 0.0), max(dy, 0.0))
    inside = min(max(dx, dy), 0.0)
    return outside + inside - r


def _sd_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    pax, pay = px - ax, py - ay
    bax, bay = bx - ax, by - ay
    denom = bax * bax + bay * bay
    h = 0.0 if denom == 0 else max(0.0, min(1.0, (pax * bax + pay * bay) / denom))
    return math.hypot(pax - bax * h, pay - bay * h)


def _blend(dst: list[float], color: tuple[int, int, int], alpha: float) -> None:
    a = max(0.0, min(1.0, alpha))
    if a <= 0.0:
        return
    inv = 1.0 - a
    dst[0] = color[0] * a + dst[0] * inv
    dst[1] = color[1] * a + dst[1] * inv
    dst[2] = color[2] * a + dst[2] * inv
    dst[3] = min(255.0, a * 255.0 + dst[3] * inv)


def render_icon(size: int, maskable: bool = False, rounded_bg: bool = False) -> bytes:
    """Render a flat civic-teal document + amber checkmark emblem icon."""
    out = bytearray(size * size * 4)
    aa = 1.25 / size

    # Scale inner emblem smaller for maskable safe-zone (Android adaptive masks).
    s = 0.70 if maskable else 0.84

    def tx(x: float) -> float:
        return 0.5 + (x - 0.5) * s

    def ty(y: float) -> float:
        return 0.5 + (y - 0.5) * s

    for y in range(size):
        py = (y + 0.5) / size
        for x in range(size):
            px = (x + 0.5) / size

            # Subtle diagonal teal gradient (#0D474C -> #147878)
            t = max(0.0, min(1.0, (px * 0.6 + py * 0.4)))
            bg_r = 13.0 + (20.0 - 13.0) * t
            bg_g = 71.0 + (120.0 - 71.0) * t
            bg_b = 76.0 + (120.0 - 76.0) * t

            # Gentle radial glow near top-left
            glow = max(0.0, 1.0 - math.hypot(px - 0.25, py - 0.20) * 1.45)
            bg_r += glow * 14.0
            bg_g += glow * 26.0
            bg_b += glow * 24.0

            col = [bg_r, bg_g, bg_b, 255.0]
            if rounded_bg:
                d_bg = _sd_round_rect(px, py, 0.5, 0.5, 0.5, 0.5, 0.22)
                if d_bg > aa:
                    col = [0.0, 0.0, 0.0, 0.0]
                elif d_bg > -aa:
                    col[3] = 255.0 * max(0.0, min(1.0, (aa - d_bg) / (2 * aa)))

            if col[3] > 0:
                # Document shadow
                d_shadow = _sd_round_rect(px, py, tx(0.49), ty(0.545), 0.245 * s, 0.305 * s, 0.055 * s)
                if d_shadow < 0.03:
                    sh_a = max(0.0, min(1.0, (0.03 - d_shadow) / 0.05)) * 0.22
                    _blend(col, (5, 28, 30), sh_a)

                # Main crisp white notice card
                d_card = _sd_round_rect(px, py, tx(0.48), ty(0.51), 0.245 * s, 0.305 * s, 0.052 * s)
                _blend(col, (249, 251, 251), max(0.0, min(1.0, (aa - d_card) / (2 * aa))))

                # Header bar accent inside card
                d_hdr = _sd_round_rect(px, py, tx(0.48), ty(0.32), 0.165 * s, 0.032 * s, 0.016 * s)
                _blend(col, (15, 110, 110), max(0.0, min(1.0, (aa - d_hdr) / (2 * aa))))

                # Three concise summary lines
                for ly, hw in ((0.44, 0.165), (0.535, 0.165), (0.63, 0.105)):
                    cx_line = 0.48 - (0.165 - hw)
                    d_ln = _sd_round_rect(px, py, tx(cx_line), ty(ly), hw * s, 0.022 * s, 0.012 * s)
                    _blend(col, (148, 173, 176), max(0.0, min(1.0, (aa - d_ln) / (2 * aa))))

                # Subtle outer teal ring behind amber verification badge
                bx, by = tx(0.69), ty(0.69)
                d_badge_ring = math.hypot(px - bx, py - by) - 0.168 * s
                _blend(col, (15, 82, 87), max(0.0, min(1.0, (aa - d_badge_ring) / (2 * aa))))

                # Warm amber circle badge (#F0A53A)
                d_badge = math.hypot(px - bx, py - by) - 0.135 * s
                _blend(col, (240, 165, 58), max(0.0, min(1.0, (aa - d_badge) / (2 * aa))))

                # Crisp white checkmark inside badge
                c1 = _sd_segment(px, py, tx(0.63), ty(0.695), tx(0.675), ty(0.74))
                c2 = _sd_segment(px, py, tx(0.675), ty(0.74), tx(0.755), ty(0.64))
                d_chk = min(c1, c2) - 0.023 * s
                _blend(col, (255, 255, 255), max(0.0, min(1.0, (aa - d_chk) / (2 * aa))))

            idx = (y * size + x) * 4
            out[idx] = max(0, min(255, int(round(col[0]))))
            out[idx + 1] = max(0, min(255, int(round(col[1]))))
            out[idx + 2] = max(0, min(255, int(round(col[2]))))
            out[idx + 3] = max(0, min(255, int(round(col[3]))))

    return bytes(out)


def main() -> None:
    _write_png(OUT_DIR / "icon-192.png", 192, 192, render_icon(192, maskable=False, rounded_bg=True))
    _write_png(OUT_DIR / "icon-512.png", 512, 512, render_icon(512, maskable=False, rounded_bg=True))
    _write_png(OUT_DIR / "icon-maskable-512.png", 512, 512, render_icon(512, maskable=True, rounded_bg=False))
    _write_png(OUT_DIR / "apple-touch-icon.png", 180, 180, render_icon(180, maskable=False, rounded_bg=False))
    print(f"Generated PWA icons in {OUT_DIR}")


if __name__ == "__main__":
    main()
