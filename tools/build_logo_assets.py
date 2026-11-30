"""Build the app's logo assets from the draft logo PNGs.

    uv run python tools/build_logo_assets.py

* ``assets/logo/tysa_eye_transparent.png`` and
  ``assets/logo/tysa_wordmark_transparent.png``: the drafts with their white
  background made transparent. Only white connected to the image border is
  removed, so the white of the eye inside the lids stays. Anti-aliased
  edges are un-blended from white (the pixel becomes black at the alpha
  that reproduces it over white), so they show no white fringe on a dark
  background.
* ``assets/icon.ico``: the eye at 16-256 px, for the window and taskbar icon
  (as FYPA's ``assets/icon.ico``).

The drafts are rendered PNGs because Qt's SVG renderer drops clip paths,
which the eye's SVG uses (FYPA hit the same problem with its logo).
"""
from __future__ import annotations

from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
LOGO = ROOT / "assets" / "logo"

#: A pixel joins the background when it is this light and this grey.
_MIN_LIGHT = 0.25
_MAX_CHROMA = 0.12


def transparent_background(src: Path, keep_enclosed: bool = True) -> Image.Image:
    """*src* with its white background transparent. ``keep_enclosed`` keeps
    white that the art encloses (the eye's white); without it every white
    region goes (a wordmark's letter counters)."""
    rgba = np.asarray(Image.open(src).convert("RGBA")).astype(np.float64) / 255.0
    rgb = rgba[..., :3]
    h, w = rgb.shape[:2]
    light = rgb.min(axis=2)
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    greyish = (light >= _MIN_LIGHT) & (chroma <= _MAX_CHROMA)
    # Flood fill the background from every border pixel.
    bg = np.zeros((h, w), bool)
    if not keep_enclosed:
        bg = greyish.copy()
    q: deque[tuple[int, int]] = deque()
    for y in range(h):
        for x in (0, w - 1):
            if greyish[y, x] and not bg[y, x]:
                bg[y, x] = True
                q.append((y, x))
    for x in range(w):
        for y in (0, h - 1):
            if greyish[y, x] and not bg[y, x]:
                bg[y, x] = True
                q.append((y, x))
    while q and keep_enclosed:
        y, x = q.popleft()
        for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
            if 0 <= ny < h and 0 <= nx < w and greyish[ny, nx] and not bg[ny, nx]:
                bg[ny, nx] = True
                q.append((ny, nx))
    out = rgba.copy()
    # Background (and the grey edge pixels in it): black at alpha 1 - L,
    # which composites back to the same grey over white.
    alpha = 1.0 - light
    out[bg, 0:3] = 0.0
    out[bg, 3] = alpha[bg]
    return Image.fromarray((out * 255.0 + 0.5).astype(np.uint8), "RGBA")


def crop_to_content(im: Image.Image, pad: int = 4) -> Image.Image:
    box = im.getchannel("A").getbbox()
    if box is None:
        return im
    x0, y0, x1, y1 = box
    return im.crop((max(0, x0 - pad), max(0, y0 - pad),
                    min(im.width, x1 + pad), min(im.height, y1 + pad)))


def square(im: Image.Image) -> Image.Image:
    side = max(im.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    return canvas


def main() -> None:
    eye = crop_to_content(transparent_background(LOGO / "tysa_eye.png"))
    eye.save(LOGO / "tysa_eye_transparent.png")
    word = crop_to_content(transparent_background(LOGO / "tysa_wordmark.png",
                                                  keep_enclosed=False))
    word.save(LOGO / "tysa_wordmark_transparent.png")
    icon = square(eye)
    sizes = [(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)]
    icon.resize((256, 256), Image.Resampling.LANCZOS).save(ROOT / "assets" / "icon.ico",
                                                           sizes=sizes)
    print("wrote", LOGO / "tysa_eye_transparent.png", LOGO / "tysa_wordmark_transparent.png",
          ROOT / "assets" / "icon.ico")


if __name__ == "__main__":
    main()
