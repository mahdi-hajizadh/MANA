"""Generate Mana's multi-resolution Windows icon (packaging/mana.ico).

Uses Pillow for high-quality supersampled rendering when available, and falls
back to a pure-Python PNG-in-ICO encoder so it works in minimal environments.
"""

from __future__ import annotations

import io
import math
from pathlib import Path
import struct
import sys
import zlib

SIZES = (16, 32, 48, 64, 128, 256)

# Theme colors: dark-slate #1e1e2e circle + #4fc3f7 glowing orb
BG_RGB = (0x1E, 0x1E, 0x2E)
RING_RGB = (0x2B, 0x35, 0x52)
ORB_RGB = (0x4F, 0xC3, 0xF7)
CORE_RGB = (0xE0, 0xF7, 0xFF)


def _clamp_byte(value: float) -> int:
    if value <= 0.0:
        return 0
    if value >= 255.0:
        return 255
    return int(round(value))


def _blend_pixel(x: float, y: float, size: int) -> tuple[int, int, int, int]:
    """Compute an anti-aliased RGBA pixel matching Mana's dark-slate + cyan orb theme."""
    cx = (size - 1) / 2.0
    cy = (size - 1) / 2.0
    radius = size * 0.46
    dist = math.hypot(x - cx, y - cy)

    # Outer edge anti-aliasing over a 1px band
    aa = max(1.0, size * 0.015)
    alpha_f = max(0.0, min(1.0, (radius + aa * 0.5 - dist) / aa))
    if alpha_f <= 0.0:
        return (0, 0, 0, 0)

    nd = dist / radius  # normalized distance from center (0..1+)

    # Base dark-slate fill with subtle border ring near edge
    r, g, b = float(BG_RGB[0]), float(BG_RGB[1]), float(BG_RGB[2])
    if 0.88 <= nd <= 1.0:
        ring_t = math.sin(((nd - 0.88) / 0.12) * math.pi)
        r += (RING_RGB[0] - r) * ring_t * 0.9
        g += (RING_RGB[1] - g) * ring_t * 0.9
        b += (RING_RGB[2] - b) * ring_t * 0.9

    # Soft cyan halo glow
    halo = math.exp(-((nd / 0.62) ** 2)) * 0.55
    r += (ORB_RGB[0] - r) * halo
    g += (ORB_RGB[1] - g) * halo
    b += (ORB_RGB[2] - b) * halo

    # Crisp glowing orb slightly offset upward for depth
    orb_dist = math.hypot(x - cx, y - (cy - size * 0.02)) / radius
    orb_r = 0.44
    orb_aa = max(0.03, aa / radius)
    orb_cov = max(0.0, min(1.0, (orb_r + orb_aa * 0.5 - orb_dist) / orb_aa))
    if orb_cov > 0.0:
        # Radial gradient inside the orb
        inner = max(0.0, min(1.0, orb_dist / orb_r))
        orb_col_r = ORB_RGB[0] * (0.65 + 0.35 * (1.0 - inner))
        orb_col_g = ORB_RGB[1] * (0.72 + 0.28 * (1.0 - inner))
        orb_col_b = ORB_RGB[2] * (0.85 + 0.15 * (1.0 - inner))

        # Specular highlight near upper-left of the orb
        hx = cx - radius * 0.14
        hy = cy - radius * 0.16
        h_dist = math.hypot(x - hx, y - hy) / radius
        spec = math.exp(-((h_dist / 0.22) ** 2)) * 0.72
        orb_col_r += (CORE_RGB[0] - orb_col_r) * spec
        orb_col_g += (CORE_RGB[1] - orb_col_g) * spec
        orb_col_b += (CORE_RGB[2] - orb_col_b) * spec

        r += (orb_col_r - r) * orb_cov
        g += (orb_col_g - g) * orb_cov
        b += (orb_col_b - b) * orb_cov

    return (_clamp_byte(r), _clamp_byte(g), _clamp_byte(b), _clamp_byte(alpha_f * 255.0))


def _render_rgba_bytes(size: int) -> bytes:
    out = bytearray(size * size * 4)
    idx = 0
    for y in range(size):
        for x in range(size):
            r, g, b, a = _blend_pixel(float(x), float(y), size)
            out[idx] = r
            out[idx + 1] = g
            out[idx + 2] = b
            out[idx + 3] = a
            idx += 4
    return bytes(out)


def _encode_png(width: int, height: int, rgba: bytes) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # filter type 0 (None)
        raw.extend(rgba[y * stride : (y + 1) * stride])

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _write_ico_from_pngs(images: list[tuple[int, bytes]], out_path: Path) -> None:
    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries = []
    payloads = []

    for size, png_bytes in images:
        dim = 0 if size >= 256 else size
        entry = struct.pack(
            "<BBBBHHII",
            dim,
            dim,
            0,  # color count
            0,  # reserved
            1,  # color planes
            32,  # bits per pixel
            len(png_bytes),
            offset,
        )
        entries.append(entry)
        payloads.append(png_bytes)
        offset += len(png_bytes)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(header + b"".join(entries) + b"".join(payloads))


def generate_icon(out_path: Path) -> None:
    try:
        from PIL import Image

        master_size = 512
        master_rgba = _render_rgba_bytes(master_size)
        master = Image.frombytes("RGBA", (master_size, master_size), master_rgba)
        resample = getattr(Image, "Resampling", Image).LANCZOS

        png_images: list[tuple[int, bytes]] = []
        for size in SIZES:
            resized = master.resize((size, size), resample)
            buf = io.BytesIO()
            resized.save(buf, format="PNG")
            png_images.append((size, buf.getvalue()))
        _write_ico_from_pngs(png_images, out_path)
    except ImportError:
        png_images = [
            (size, _encode_png(size, size, _render_rgba_bytes(size)))
            for size in SIZES
        ]
        _write_ico_from_pngs(png_images, out_path)


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    out_path = Path(args[0]) if args else Path(__file__).resolve().parent / "mana.ico"
    generate_icon(out_path)
    print(f"Generated {out_path} ({out_path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
