"""Localized rain overlay for a locked-off Music Studio shot."""
import math
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def rain_frames(background, directory, fps):
    """Make a transparent four-second loop masked to cool, bright window pixels."""
    with Image.open(background) as source:
        width, height = source.size
        top, bottom = int(height * .04), int(height * .62)
        left, right = int(width * .22), int(width * .78)
        zone = source.convert("RGB").crop((left, top, right, bottom))
    pixels = np.asarray(zone, dtype=np.int16)
    red, green, blue = (pixels[:, :, i] for i in range(3))
    strength = np.minimum.reduce((blue - red - 22, blue - green - 4, blue - 46))
    opacity = np.clip(strength * 7, 0, 255).astype(np.uint8)
    if np.count_nonzero(opacity > 25) < opacity.size * .07:
        return None
    mask = np.asarray(Image.fromarray(opacity).filter(ImageFilter.GaussianBlur(2)), dtype=np.uint16)
    w, h = zone.size
    rng = random.Random(402)
    drops = [(rng.uniform(0, w), rng.random(), rng.choice((1, 2, 3)),
              rng.randint(8, 24), rng.randint(24, 66)) for _ in range(max(44, width // 16))]
    pad = 28
    frames = fps * 4
    for i in range(frames):
        frame = Image.new("RGBA", (w, h))
        draw = ImageDraw.Draw(frame)
        t = i / frames
        for x, phase, speed, length, alpha in drops:
            progress = (phase + t * speed) % 1
            y = int(progress * (h + 2 * pad) - pad)
            x_pos = int(x + 2 * math.sin(2 * math.pi * progress))
            draw.line((x_pos, y, x_pos + 1, y + length), fill=(178, 216, 241, alpha), width=1)
        clipped = (np.asarray(frame.getchannel("A"), dtype=np.uint16) * mask // 255).astype(np.uint8)
        frame.putalpha(Image.fromarray(clipped))
        frame.save(directory / f"rain-{i:03}.png", compress_level=1)
    return left, top


def shot_args(directory, fps, rain):
    inputs = ["-loop", "1", "-framerate", str(fps), "-i", "background.png"]
    position = rain_frames(directory / "background.png", directory, fps) if rain else None
    if position is None:
        return inputs, "locked-off still"
    x, y = position
    return (inputs + ["-framerate", str(fps), "-i", "rain-%03d.png", "-filter_complex",
                      f"[0:v][1:v]overlay={x}:{y}:shortest=1"],
            "locked-off shot with localized window rain")
