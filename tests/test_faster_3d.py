"""What keeps the 3D board quick: the parts in few draws, small buffers, and
the fast graphics card."""
from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("PySide6")

from fysa.gpu_preference import with_fast_card  # noqa: E402
from fysa.viewer.board_scene import batch_bodies  # noqa: E402
from fysa.viewer.lit_surface import (  # noqa: E402
    COLOUR_STRIDE,
    LitSurfacePass,
    bevel_strips,
    flat_vertices,
    merge_ranges,
)


def _mesh(n: int, value: float) -> np.ndarray:
    return np.full((n, COLOUR_STRIDE), value, np.float32)


def test_parts_share_a_buffer_per_side_and_material():
    models = {"U1": ("top", _mesh(3, 1), False), "R1": ("top", _mesh(6, 2), True),
              "R2": ("bottom", _mesh(3, 3), True), "R3": ("top", _mesh(9, 4), True),
              "R4": ("top", _mesh(3, 5), True)}
    batches = {(b.side, b.approx): b for b in batch_bodies(models)}
    assert set(batches) == {("top", False), ("top", True), ("bottom", True)}
    b = batches["top", True]
    for name, first, count in zip(b.names, b.first, b.count, strict=True):
        assert np.array_equal(b.verts[first:first + count], models[name][1])
    assert [r.tolist() for r in b.ranges(lambda _n: True)] == [[0], [18]]
    assert [r.tolist() for r in b.ranges(lambda n: n != "R3")] == [[0, 15], [6, 3]]
    assert [r.tolist() for r in b.ranges(lambda _n: False)] == [[], []]
    assert batch_bodies({}) == []


def test_touching_runs_are_joined():
    first, count = merge_ranges(np.array([0, 3, 9, 12, 20]), np.array([3, 3, 3, 3, 1]))
    assert first.tolist() == [0, 9, 20] and count.tolist() == [6, 6, 1]


def test_a_flat_face_is_kept_as_x_and_y():
    from shapely import box
    lit = LitSurfacePass()
    tris = np.array([[0, 0], [1, 0], [0, 1]], np.float32)
    lit.set_geometry("face", flat_vertices(tris, 0.5))
    face = lit._bufs["face"]
    assert np.array_equal(face["pending"], tris) and face["stride"] == 2
    assert face["rest"] == [0.5, 0.0, 0.0, 1.0, 0.0, 0.0] and face["n"] == 3
    strips = bevel_strips(box(0, 0, 1, 1))
    lit.set_geometry("edge", strips)
    assert np.array_equal(lit._bufs["edge"]["pending"], strips)
    lit.set_geometry("none", np.zeros((0, 8), np.float32))
    assert lit._bufs["none"]["n"] == 0


def test_a_choice_of_graphics_card_in_windows_is_left_alone():
    assert with_fast_card(None) == "GpuPreference=2;"
    assert with_fast_card("AppStatus=4;") == "AppStatus=4;GpuPreference=2;"
    assert with_fast_card("GpuPreference=1;") is None
