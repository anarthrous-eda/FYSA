"""Build the app's logo assets from the vector logo (tysa/viewer/logo.py).

    uv run python tools/build_logo_assets.py

* ``assets/logo/tysa_eye_transparent.png`` and
  ``assets/logo/tysa_wordmark_transparent.png``: the eye and the wordmark
  (black letters) drawn by :mod:`tysa.viewer.logo` over a transparent
  background, for anything that wants a file (the app itself draws them
  live).
* ``assets/icon.ico``: the eye at 16-256 px, for the window and taskbar icon
  (as FYPA's ``assets/icon.ico``). Each size is drawn at that size, not
  scaled down from a large one, so small icons stay crisp.

The logo used to be rendered PNGs with their white background removed by a
flood fill; that removal ate into the pale buffer triangles and kept white
the art encloses. Drawing the vectors needs neither.
"""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGO = ROOT / "assets" / "logo"
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def _png_bytes(img) -> bytes:
    from PySide6.QtCore import QBuffer, QIODevice
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data().data())


def _square_eye(size: int):
    """The eye centred on a transparent *size* x *size* square."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter

    from tysa.viewer.logo import EYE_BOUNDS, paint_eye
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    b = QRectF(EYE_BOUNDS)
    scale = size / max(b.width(), b.height())
    p.translate(size / 2, size / 2)
    p.scale(scale, scale)
    p.translate(-b.center().x(), -b.center().y())
    paint_eye(p)
    p.end()
    return img


def main() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(ROOT))
    from PIL import Image
    from PySide6.QtGui import QGuiApplication

    from tysa.viewer.logo import eye_image, wordmark_image
    _app = QGuiApplication.instance() or QGuiApplication([])
    eye_image(400).save(str(LOGO / "tysa_eye_transparent.png"))
    wordmark_image(200).save(str(LOGO / "tysa_wordmark_transparent.png"))
    frames = [Image.open(io.BytesIO(_png_bytes(_square_eye(s)))).convert("RGBA")
              for s in ICON_SIZES]
    frames[-1].save(ROOT / "assets" / "icon.ico", sizes=[(s, s) for s in ICON_SIZES],
                    append_images=frames[:-1])
    print("wrote", LOGO / "tysa_eye_transparent.png", LOGO / "tysa_wordmark_transparent.png",
          ROOT / "assets" / "icon.ico")


if __name__ == "__main__":
    main()
