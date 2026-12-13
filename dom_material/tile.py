"""Pictures for the bake, without Blender: PNG writing, sRGB, the seam test, packing channels.

Needs numpy (Blender ships it). Kept free of bpy so it can be tested with plain Python too.
"""
import struct
import zlib

import numpy as np

# A PNG text chunk the bake puts into every picture it writes. A picture without it is one the panel did not write:
# it is never replaced silently (the same rule as for .dmat files).
PNG_MARKER_KEY = "dom_material_bake"


def srgb_encode(x):
    """Linear 0..1 -> the number that looks the same in the game (the game does no sRGB conversion, Blender's
    viewport does). Works on numbers and numpy arrays; values outside 0..1 are clamped."""
    x = np.clip(np.asarray(x, dtype=np.float64), 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def to_bytes(pixels):
    """float (H, W, 4) 0..1 -> uint8 (H, W, 4), rounded."""
    return np.clip(np.rint(np.asarray(pixels, dtype=np.float64) * 255.0), 0, 255).astype(np.uint8)


def _chunk(kind, data):
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def png_bytes(pixels_u8, text=None):
    """An RGBA 8-bit PNG from a uint8 (H, W, 4) array, row 0 = the TOP row. text: {key: value} for tEXt chunks."""
    height, width, channels = pixels_u8.shape
    if channels != 4:
        raise ValueError("RGBA expected")
    raw = np.concatenate([np.zeros((height, 1), dtype=np.uint8), pixels_u8.reshape(height, width * 4)], axis=1)
    out = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    for key, value in (text or {}).items():
        out += _chunk(b"tEXt", key.encode("latin-1") + b"\0" + value.encode("latin-1", "replace"))
    out += _chunk(b"IDAT", zlib.compress(raw.tobytes(), 6)) + _chunk(b"IEND", b"")
    return out


def has_marker(path):
    """True when the PNG at path was written by the bake (carries the marker chunk)."""
    try:
        with open(path, "rb") as file:
            head = file.read(1 << 16)
    except OSError:
        return False
    return (b"tEXt" + PNG_MARKER_KEY.encode()) in head


def read_png(path):
    """A small PNG reader for what png_bytes writes (RGBA 8-bit, filter 0) and for the usual 8-bit RGB / RGBA files
    without interlace: a uint8 (H, W, 4) array, top row first. Used by the tests to look at what was written."""
    with open(path, "rb") as file:
        data = file.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, width = 8, b"", 0
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            width, height, depth, color, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or color not in (2, 6) or interlace:
                raise ValueError("only 8-bit RGB / RGBA without interlace")
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    bpp = 4 if color == 6 else 3
    raw = np.frombuffer(zlib.decompress(idat), dtype=np.uint8).reshape(height, 1 + width * bpp)
    rows = np.zeros((height, width * bpp), dtype=np.int32)
    for y in range(height):
        f, line = raw[y, 0], raw[y, 1:].astype(np.int32)
        prev = rows[y - 1] if y else np.zeros(width * bpp, dtype=np.int32)
        if f == 0:
            cur = line
        elif f == 2:
            cur = (line + prev) & 255
        else:                                   # 1 (sub), 3 (average), 4 (paeth): sequential
            cur = np.zeros(width * bpp, dtype=np.int32)
            for i in range(width * bpp):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                if f == 1:
                    p = a
                elif f == 3:
                    p = (a + b) // 2
                else:
                    pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                    p = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                cur[i] = (line[i] + p) & 255
        rows[y] = cur
    pixels = rows.reshape(height, width, bpp).astype(np.uint8)
    if bpp == 3:
        pixels = np.concatenate([pixels, np.full((height, width, 1), 255, dtype=np.uint8)], axis=2)
    return pixels


def seam_report(channel):
    """How well a (H, W) picture wraps. Mean absolute step between neighbouring pixels across the wrap (the last
    column to the first, the last row to the first) against the same inside the picture. A tile that wraps has
    about the same number both ways (ratio near 1); a seam shows as a ratio well above 1."""
    c = np.asarray(channel, dtype=np.float64)
    wrap_x = float(np.mean(np.abs(c[:, 0] - c[:, -1])))
    wrap_y = float(np.mean(np.abs(c[0, :] - c[-1, :])))
    int_x = float(np.mean(np.abs(c[:, 1:] - c[:, :-1])))
    int_y = float(np.mean(np.abs(c[1:, :] - c[:-1, :])))
    floor = 1.0 / 255.0                        # steps below one 8-bit level are noise: a flat picture has no seam
    return {"wrap_x": wrap_x, "int_x": int_x, "wrap_y": wrap_y, "int_y": int_y,
            "ratio_x": max(wrap_x, floor) / max(int_x, floor), "ratio_y": max(wrap_y, floor) / max(int_y, floor)}


def seam_ok(report, limit=1.5):
    return report["ratio_x"] <= limit and report["ratio_y"] <= limit


def ramp_pixels(evaluate, count=256, srgb=True):
    """A (1, count, 4) float picture from a colour ramp: evaluate(position) -> (r, g, b, a) in linear. The colours go
    through sRGB (so the game shows what Blender shows) unless srgb is off; alpha is kept as it is."""
    out = np.zeros((1, count, 4), dtype=np.float64)
    for i in range(count):
        out[0, i] = evaluate(i / (count - 1))
    if srgb:
        out[..., :3] = srgb_encode(out[..., :3])
    return np.clip(out, 0.0, 1.0)


def flip_rows(pixels):
    """Blender's image rows run bottom to top, a PNG's top to bottom."""
    return np.ascontiguousarray(pixels[::-1])
