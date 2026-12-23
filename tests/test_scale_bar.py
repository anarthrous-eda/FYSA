# Copied from FYTA (github.com/anarthrous-eda/FYTA) tests/test_scale_bar.py at commit b2ab0a4,
# with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
"""The scale bar's round length (fysa.viewer.scale_bar)."""
from __future__ import annotations

import math

import pytest

from fysa.viewer.scale_bar import MAX_PX, pick_length


@pytest.mark.parametrize(("mm_per_px", "label"), [
    (1.0, "100 mm"),
    (0.25, "20 mm"),
    (0.06, "5 mm"),
    (0.004, "0.5 mm"),
    (0.001, "0.1 mm"),
    (0.0004, "50 µm"),
    (10.0, "1 m"),
])
def test_metric_labels(mm_per_px, label):
    assert pick_length(mm_per_px)[1] == label


def test_always_1_2_5_and_fits():
    """Across six decades of zoom the bar is a 1, 2 or 5 x 10^n and between
    40 % and 100 % of the most it may be."""
    mpp = 1e-4
    while mpp < 100:
        length_mm, _label = pick_length(mpp)
        px = length_mm / mpp
        assert 0.4 * MAX_PX - 1e-6 <= px <= MAX_PX + 1e-6
        mant = length_mm / 10 ** math.floor(math.log10(length_mm) + 1e-9)
        assert min(abs(mant - m) for m in (1.0, 2.0, 5.0)) < 1e-6
        mpp *= 1.07


def test_unusable_scale():
    assert pick_length(0.0) is None
    assert pick_length(float("nan")) is None
    assert pick_length(-1.0) is None
