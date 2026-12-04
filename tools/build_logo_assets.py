"""Build the app's logo assets from the vector logo (fysa/viewer/logo.py).

    uv run python tools/build_logo_assets.py

* ``assets/logo/fysa_eye_transparent.png`` and
  ``assets/logo/fysa_wordmark_transparent.png``: the eye and the wordmark
  (black letters) drawn by :mod:`fysa.viewer.logo` over a transparent
  background, for anything that wants a file (the app itself draws them
  live).
* ``assets/icon.ico``: ``assets/icon.svg`` (the SA tile, style D3) at 16-256
  px, for the window and taskbar icon (as FYPA's ``assets/icon.ico``). Each
  size is drawn at that size, not scaled down from a large one, so small
  icons stay crisp.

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


def _icon(size: int):
    """``assets/icon.svg`` on a transparent *size* x *size* image."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    r = QSvgRenderer(str(ROOT / "assets" / "icon.svg"))
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(p, QRectF(0, 0, size, size))
    p.end()
    return img


def main() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, str(ROOT))
    from PIL import Image
    from PySide6.QtGui import QGuiApplication

    from fysa.viewer.logo import eye_image, wordmark_image
    _app = QGuiApplication.instance() or QGuiApplication([])
    eye_image(400).save(str(LOGO / "fysa_eye_transparent.png"))
    wordmark_image(200).save(str(LOGO / "fysa_wordmark_transparent.png"))
    frames = [Image.open(io.BytesIO(_png_bytes(_icon(s)))).convert("RGBA")
              for s in ICON_SIZES]
    frames[-1].save(ROOT / "assets" / "icon.ico", sizes=[(s, s) for s in ICON_SIZES],
                    append_images=frames[:-1])
    print("wrote", LOGO / "fysa_eye_transparent.png", LOGO / "fysa_wordmark_transparent.png",
          ROOT / "assets" / "icon.ico")


if __name__ == "__main__":
    main()
