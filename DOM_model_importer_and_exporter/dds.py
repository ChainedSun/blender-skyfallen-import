"""Writes pictures as the game reads them: .dds, uncompressed (A8R8G8B8), with all mipmaps."""
import struct

import numpy as np


def to_srgb(linear):
    """Linear colour (Blender's material colours and float pictures) to what a picture file holds."""
    linear = np.clip(linear, 0.0, 1.0)
    return np.where(linear <= 0.0031308, linear * 12.92, 1.055 * np.power(linear, 1 / 2.4) - 0.055)


def halved(pixels):
    """The next smaller mipmap: every 2 x 2 pixels averaged."""
    height, width = pixels.shape[:2]
    if height > 1:
        pixels = (pixels[0:height // 2 * 2:2] + pixels[1:height // 2 * 2:2]) / 2
    if width > 1:
        pixels = (pixels[:, 0:width // 2 * 2:2] + pixels[:, 1:width // 2 * 2:2]) / 2
    return pixels


def write(path, pixels):
    """pixels: rows from top to bottom, each pixel red green blue alpha, 0 to 1."""
    height, width = pixels.shape[:2]
    levels = [pixels]
    while levels[-1].shape[0] > 1 or levels[-1].shape[1] > 1:
        levels.append(halved(levels[-1]))
    caps, height_f, width_f, pitch, pixel_format, mip_count = 0x1, 0x2, 0x4, 0x8, 0x1000, 0x20000
    header = struct.pack("<7I44x", 124, caps | height_f | width_f | pitch | pixel_format | mip_count,
                         height, width, width * 4, 0, len(levels))
    header += struct.pack("<2I4s5I", 32, 0x41, b"\0\0\0\0", 32, 0xFF0000, 0xFF00, 0xFF, 0xFF000000)
    header += struct.pack("<5I", 0x401008, 0, 0, 0, 0)      # complex, texture, mipmap
    with open(path, "wb") as file:
        file.write(b"DDS " + header)
        for level in levels:
            file.write((np.clip(level, 0, 1)[:, :, [2, 1, 0, 3]] * 255 + 0.5).astype(np.uint8).tobytes())


def write_image(path, image):
    """A Blender image, as it is (no view transform)."""
    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    pixels = pixels.reshape(height, width, 4)[::-1].copy()      # Blender counts rows from the bottom
    if image.is_float:
        pixels[:, :, :3] = to_srgb(pixels[:, :, :3])
    write(path, pixels)


def write_colour(path, colour):
    """A small picture of one linear colour."""
    pixel = np.append(to_srgb(np.array(colour[:3], dtype=np.float32)), 1.0)
    write(path, np.tile(pixel.astype(np.float32), (8, 8, 1)))
