# The STEP files and part of the tests are FYTA's (github.com/anarthrous-eda/FYTA)
# tests/test_step_model.py at commit b2ab0a4, and FYPA's tests/test_bodies_progress.py at
# 3f5fcfc. AGPL-3.0-or-later; see NOTICE.
"""The parts' 3D models: read from STEP, placed on the board, or replaced by
an outline when there is none."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

pytest.importorskip("PySide6")

from fysa.viewer import component_models as models  # noqa: E402
from fysa.viewer import step_model as sm  # noqa: E402
from fysa.viewer.lit_surface import COLOUR_STRIDE  # noqa: E402

DATA = Path(__file__).resolve().parent / "data" / "step"
BOX = DATA / "box_10x6x2.step"              # x 5..15, y 3..9, z 1..3 mm
COLOURED = DATA / "box_coloured.step"       # the same box, red, its top face blue


@pytest.fixture(autouse=True)
def _own_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "cache"))
    # Converted here rather than on a worker process: quicker for so small a model.
    monkeypatch.setattr(sm, "_converter_pool", lambda: None)
    sm.cache_clear()
    yield
    sm.cache_clear()


def test_step_models_read_in_mm_with_their_colours():
    lo, hi = sm.read_step(BOX).bounds
    assert lo == pytest.approx([5, 3, 1]) and hi == pytest.approx([15, 9, 3])
    lo, hi = sm.read_step(DATA / "box_inch.step").bounds
    assert hi == pytest.approx([25.4, 12.7, 6.35])
    mesh = sm.read_step(COLOURED)
    top = np.all(np.abs(mesh.vertices[mesh.triangles][:, :, 2] - 3.0) < 1e-9, axis=1)
    assert mesh.colors is not None and top.sum() == 2
    assert np.allclose(mesh.colors[top], [0.1, 0.2, 0.9], atol=2e-3)
    assert np.allclose(mesh.colors[~top], [0.8, 0.1, 0.1], atol=2e-3)


@pytest.mark.parametrize("data", [b"", b"not a STEP file", b"ISO-10303-21;\nEND-ISO-10303-21;\n"])
def test_a_bad_model_is_refused(data):
    with pytest.raises(sm.StepReadError):
        sm.read_step(data)


def _part(name: str, side: str, model: str, x: float = 0.0):
    outline = tuple(NS(x=x + dx, y=dy) for dx, dy in ((0, 0), (2, 0), (2, 1), (0, 1)))
    return (NS(component_index=0, source="kicad model", model=model, outline=outline,
               z_bottom_mm=0.0, z_top_mm=1.5, model_transform=(0.0,) * 6 + (1.0,) * 3),
            NS(designator=name, layer_name=side, rotation_deg=0.0, center=NS(x=x, y=0.0)))


def _extract(tmp_path, *parts):
    bodies, comps = [], []
    for body, comp in parts:
        body.component_index = len(comps)
        bodies.append(body)
        comps.append(comp)
    return NS(component_bodies=bodies, pcb_components=comps, not_fitted_designators=("NF1",),
              pcbdoc_path=tmp_path / "board.kicad_pcb")


def test_parts_stand_on_their_own_side(tmp_path):
    (tmp_path / "box.step").write_bytes(BOX.read_bytes())
    out = models.component_meshes({"components": [
        {"designator": "J1", "bbox": (0, 0, 1, 1), "side": "TOP"},
        {"designator": "NF1", "bbox": (0, 0, 1, 1), "side": "TOP"}]}, _extract(
        tmp_path, _part("U1", "TOP", "box.step", 100.0), _part("U2", "BOTTOM", "box.step"),
        _part("U3", "TOP", "missing.step"), _part("NF1", "TOP", "box.step")))
    # A part that is not fitted has no body; one with only pads gets a block.
    assert sorted(out) == ["J1", "U1", "U2", "U3"]
    assert [out[n][2] for n in ("U1", "U2", "U3", "J1")] == [False, False, True, True]
    side, top, _ = out["U1"]
    assert side == "top" and top.shape[1] == COLOUR_STRIDE
    assert top[:, 0].min() == pytest.approx(105.0) and top[:, 2].max() == pytest.approx(3.0)
    side, below, _ = out["U2"]
    # Hanging under the board, and seen through it: turned over left to right.
    assert side == "bottom" and below[:, 2].min() == pytest.approx(-3.0)
    assert below[:, 0].min() == pytest.approx(-15.0)
    assert out["U3"][1][:, 2].max() == pytest.approx(1.5)


def test_loading_reports_and_stops_when_told(tmp_path):
    (tmp_path / "box.step").write_bytes(BOX.read_bytes())
    extract = _extract(tmp_path, *(_part(f"C{i}", "TOP", "box.step") for i in range(3)))
    seen = []
    models.component_meshes({}, extract, lambda *a: seen.append(a))
    assert [s for s in seen if s[0] == "place"] == [("place", i, 3) for i in range(4)]

    def stop(stage, done, _total):
        if stage == "place" and done == 1:
            raise models.Cancelled
    with pytest.raises(models.Cancelled):
        models.component_meshes({}, extract, stop)


def test_a_design_cannot_put_other_environment_variables_in_a_path(monkeypatch, tmp_path):
    monkeypatch.setenv("SECRET", str(tmp_path))
    (tmp_path / "m.step").touch()
    away = tmp_path / "elsewhere"
    assert models.resolve_model_path("${SECRET}/m.step", away) is None
    monkeypatch.setenv("KICAD9_3DMODEL_DIR", str(tmp_path))
    assert models.resolve_model_path("${KICAD9_3DMODEL_DIR}/m.wrl", away) == tmp_path / "m.step"
