# Copied from FYTA (github.com/anarthrous-eda/FYTA) fyta/viewer/scale_bar.py at commit b2ab0a4,
# with names changed for FYSA and in mm only. AGPL-3.0-or-later; see NOTICE.
"""The board view's scale bar: which round length to show at a zoom.

The bar is drawn by the viewer (``BoardCanvas._paint_scale_bar``); this picks
its length. Lengths go 1, 2, 5 x 10^n in mm, the longest that
fits in *max_px*, so the bar is between 40 % and 100 % of that.

It reads in mm, in µm below 0.1 mm and in m from 1000 mm.
"""
from __future__ import annotations

import math

MAX_PX = 140.0


def _num(v: float) -> str:
    """A round 1, 2 or 5 x 10^n without float noise: 0.2, 50, 1000."""
    return f"{round(v, 9):g}"


def pick_length(mm_per_px: float, max_px: float = MAX_PX) -> tuple[float, str] | None:
    """``(length in mm, label)`` for a bar no longer than *max_px* at
    *mm_per_px*, or None when the scale is not a usable number."""
    if not (mm_per_px > 0 and math.isfinite(mm_per_px)) or max_px <= 0:
        return None
    most = max_px * mm_per_px
    e = math.floor(math.log10(most))
    step = 10.0 ** e
    v = step
    for m in (5.0, 2.0, 1.0):
        if m * step <= most * (1 + 1e-9):
            v = m * step
            break
    if v < 0.1:
        label = f"{_num(v * 1000)} µm"
    elif v >= 1000:
        label = f"{_num(v / 1000)} m"
    else:
        label = f"{_num(v)} mm"
    return v, label
