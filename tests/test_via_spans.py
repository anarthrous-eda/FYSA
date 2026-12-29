"""Vias on the layers they reach, and nowhere else: the realistic board, the
layer views, and "Show via span"."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import replace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from fysa.board import Board  # noqa: E402
from fysa.viewer import realistic_features as rf  # noqa: E402
from fysa.viewer.features import build_features  # noqa: E402
from fysa.viewer.panels import FeatureDraw  # noqa: E402
from fysa.viewer.via_spans import shown_layers, span_labels, span_text  # noqa: E402

from .conftest import SANDBOX  # noqa: E402
from .design_builder import DesignBuilder, two_layer_stackup  # noqa: E402

#: Where each via of :func:`_board` is, by its span.
PLACES = {"1:4": (0.0, 0.0), "1:2": (2.0, 0.0), "2:3": (4.0, 0.0), "3:4": (6.0, 0.0)}
ORDER = [32, 3, 2, 1]                                       # bottom to top
LAYER = {1: 1, 2: 2, 3: 3, 4: 32}


def _board() -> Board:
    """Four layers with a through via, a microvia at each face and a buried
    one, and a 2:3 via stacked under the top microvia."""
    top, bottom = two_layer_stackup(0.2)
    d = DesignBuilder(stackup=(
        replace(top, next_layer_id=2),
        replace(top, layer_id=2, name="In1", next_layer_id=3),
        replace(top, layer_id=3, name="In2", next_layer_id=32), bottom))
    for span, (x, y) in PLACES.items():
        a, b = (LAYER[int(n)] for n in span.split(":"))
        d.via("S", x, y, a, b, diameter=0.4 if span == "1:4" else 0.3,
              hole=0.2 if span == "1:4" else 0.14)
    d.via("S", *PLACES["1:2"], 2, 3, diameter=0.3, hole=0.14)
    return d.board()


def test_only_vias_that_reach_a_face_are_holes_in_it():
    x = _board().extract
    drills, counts = rf._holes(x, 1, 32, [1, 2, 3, 32])

    def holes(side):
        return sorted(round(float(m.tris[:, 0].mean())) for (at, *_), m in drills.items()
                      if at == side)

    assert holes("top") == [0, 2] and holes("bottom") == [0, 6]
    assert counts == {"through": 1, "micro": 2}


def test_a_via_belongs_to_the_shown_layers_it_reaches():
    meshes = {span_text(m, ORDER): m for (key, *_), m in build_features(_board()).meshes.items()
              if key == "vias"}
    assert set(meshes) == set(PLACES)
    assert meshes["2:3"].centres.tolist() == [[4.0, 0.0], [2.0, 0.0]]
    assert meshes["1:4"].holes.tolist() == [0.2]
    assert shown_layers(meshes["1:4"], ORDER, [3, 2]) == [3, 2]
    assert shown_layers(meshes["2:3"], ORDER, [32, 1]) == []
    assert shown_layers(meshes["2:3"], ORDER, [1, 2, 3]) == [2, 3]


def test_a_board_cut_back_to_an_inner_layer_shows_every_via_that_joins_it():
    import numpy as np
    from shapely import box

    from fysa.viewer.realistic import RealisticBoard, RealisticLook
    board = _board()
    real = RealisticBoard(np.zeros((0, 2)), box(-1, -1, 7, 1), {}, None,
                          {"top": 1, "bottom": 32}, holes=rf.holes_by_span(board))
    real.add_inner(2, {}, None)

    def holes(side):
        draws = real.draws(RealisticLook(), [(side, 0.0)], three_d=False, layers={side: 2})
        return {d.key[1].split(":")[1] for d in draws if d.key[1].startswith("holes:")}

    # Those that end on layer 2 as well as those that go on from it, from either side.
    assert holes("top") == holes("bottom") == {"1-32", "1-2", "2-3"}


@pytest.fixture(scope="module")
def window(tmp_path_factory):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from fysa.viewer.window import FysaWindow
    folder = tmp_path_factory.mktemp("spans") / "Sandbox"
    shutil.copytree(SANDBOX.parent, folder)
    win = FysaWindow()
    win.open_design(folder / SANDBOX.name)
    assert win.wait_loaded()
    app.processEvents()
    return win


def test_show_via_span_is_remembered(window):
    from fysa.viewer import prefs
    canvas = window.canvas
    v = window.board.extract.vias[0]
    x, y = v.center.x, v.center.y
    canvas.fit((x - 0.5, y - 0.5, x + 0.5, y + 0.5))
    assert not window.via_span_box.isChecked() and not span_labels(canvas)
    window.via_span_box.setChecked(True)
    try:
        assert prefs.view_option("via_spans")
        n = len(window.board.stackup.copper)
        assert f"1:{n}" in {label[0] for label in span_labels(canvas)}
        canvas.fit()
        canvas.mpp = 1.0
        assert not span_labels(canvas)                      # too small to read
        prefs.save_view_option("via_spans", False)
        window.apply_saved_prefs()
        assert not window.via_span_box.isChecked() and not canvas.show_via_spans
    finally:
        window.via_span_box.setChecked(False)
        canvas.fit()


def test_spans_are_written_for_the_vias_in_view(window):
    """On the canvas alone: which vias are labelled, in each view."""
    from fysa.viewer.canvas import BoardCanvas
    from fysa.viewer.lit_surface import SurfaceDraw
    c = BoardCanvas()
    c.resize(900, 300)
    c.set_copper(window.copper, [])                         # any copper: a board is open
    features = build_features(_board())
    c.set_features(features)
    c.layer_order, c.visible_layers = list(ORDER), set(ORDER)
    c.layer_z = {1: 0.0, 2: -0.2, 3: -0.4, 32: -0.6}
    c.feature_draws = [FeatureDraw(k, (1.0, 0.5, 0.0, 1.0)) for k in features.meshes
                       if k[0] == "vias"]
    c.show_via_spans = True
    c.fit((-1.0, -1.0, 7.0, 1.0))

    def spans():
        return sorted(label[0] for label in span_labels(c))

    for mode in ("2d", "3d"):
        c.set_view_mode(mode)
        # Of the two stacked at x = 2, the one nearest the view.
        assert spans() == ["1:2", "1:4", "2:3", "3:4"]
        assert {label[0] for label in span_labels(c) if label[5]} == {"1:2", "1:4"}
        c.visible_layers = {1}
        assert spans() == ["1:2", "1:4"]
        c.visible_layers = {2}
        assert spans() == ["1:2\n2:3", "1:4", "2:3"]
        c.visible_layers = {3}
        assert spans() == ["1:4", "2:3", "2:3", "3:4"]
        c.visible_layers = set(ORDER)
        # The realistic board: only what is drilled into the face in view.
        c.surface_draws = [SurfaceDraw("board", (0.0, 0.5, 0.0, 1.0))]
        assert spans() == ["1:2", "1:4"]
        c.flip_board()
        assert spans() == ["1:4", "3:4"]
        c.flip_board()
        c.faces = {"top": (2, -0.2), "bottom": (32, -0.6)}  # cut back to layer 2
        assert spans() == ["1:2\n2:3", "1:4", "2:3"]           # both that meet on it
        c.flip_board()
        c.faces = {"top": (1, 0.0), "bottom": (2, -0.2)}
        assert spans() == ["1:2\n2:3", "1:4", "2:3"]
        c.faces = {"top": (1, 0.0), "bottom": (3, -0.4)}
        assert spans() == ["1:4", "2:3", "2:3", "3:4"]
        c.flip_board()
        c.faces = {}
        c.realistic_styles = lambda: {("vias", "micro"): rf.FeatureStyle(None, (0, 0, 0))}
        assert spans() == ["1:4"]
        c.realistic_styles, c.surface_draws = None, []
    c.set_view_mode("2d")
    x, y = next((label[1], label[2]) for label in span_labels(c) if label[0] == "1:4")
    assert (x, y) == pytest.approx(c.world_to_screen(*PLACES["1:4"]))


_SCRIPT = '''
import sys
import numpy as np
from types import SimpleNamespace
from PySide6.QtWidgets import QApplication
from fysa.surface_format import install_default_surface_format
install_default_surface_format()
app = QApplication([])
from fysa.viewer.canvas import BoardCanvas, FeatureDraw
from fysa.viewer.features import build_features
from tests.test_via_spans import LAYER, ORDER, PLACES, _board

SHEET = np.array([[-2, -2], [8, -2], [-2, 2], [8, -2], [8, 2], [-2, 2]], np.float32)
c = BoardCanvas()
c.resize(640, 300)
c.show()
app.processEvents()
if not c._drawable:
    print("no OpenGL", c.gl_error)
    sys.exit(77)
sheet = SimpleNamespace(vertices=SHEET, edges=np.zeros((0, 2), np.float32),
                        ranges=lambda nets: ([], []))
c.show_scale_bar = False
c.set_copper(SimpleNamespace(bounds=(-2.0, -2.0, 8.0, 2.0), shapes={},
                             layers={lid: sheet for lid in ORDER}), [])
features = build_features(_board())
c.set_features(features)
c.layer_order, c.layer_z = list(ORDER), {1: 0.0, 2: -0.02, 3: -0.04, 32: -0.06}
c.layer_colours = {lid: "#0000ff" for lid in ORDER}
c.layer_alpha = lambda lid: 1.0
c.feature_draws = [FeatureDraw(k, (1.0, 0.0, 0.0, 1.0)) for k in features.meshes
                   if k[0] == "vias"]
c.fit()

def seen():
    img, out = c.grabFramebuffer(), set()
    for span, (x, y) in PLACES.items():
        r = 0.1 if span != "1:4" else 0.15          # on the ring round the hole
        for a in np.linspace(0, 2 * np.pi, 16):
            wx, wy = x + r * np.cos(a), y + r * np.sin(a)
            p = c.mvp() @ np.array([wx, wy, c.near_z() if c.mode == "3d" else 0.0, 1.0])
            px = (p[0] / p[3] + 1) / 2 * img.width()
            py = (1 - p[1] / p[3]) / 2 * img.height()
            if img.pixelColor(int(px), int(py)).red() > 150:
                out.add(span)
    return out

for mode in ("2d", "3d"):
    c.set_view_mode(mode)
    c.fit()
    c.visible_layers = set(ORDER)
    assert seen() == {"1:2"} | THROUGH, (mode, "top", seen())
    c.flip_board()
    assert seen() == {"3:4"} | THROUGH, (mode, "bottom", seen())
    c.flip_board()
    c.visible_layers = {2, 3, 32}
    assert seen() >= {"1:2", "2:3"} and "3:4" not in seen(), (mode, "L2", seen())
    c.visible_layers = {32}
    assert seen() == {"3:4"} | THROUGH, (mode, "L4", seen())
    c.visible_layers = set()
    assert not seen()
# A net brought forward brings its buried vias with it.
c.set_view_mode("2d")
c.visible_layers = set(ORDER)
c.highlights = [(frozenset({"S"}), "#00ff00")]
assert "2:3" in seen(), seen()
assert c.gl_error is None, c.gl_error
print("ok")
'''


def test_layers_in_front_cover_a_buried_via():
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    if sys.platform.startswith("linux") and not env.get("DISPLAY"):
        pytest.skip("no display")
    # In its own process: the test run itself uses the offscreen platform.
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = _SCRIPT.replace("THROUGH", '{"1:4"}')
    r = subprocess.run([sys.executable, "-c", script], env=env, cwd=root, capture_output=True,
                       text=True, timeout=120)
    if r.returncode == 77:
        pytest.skip(r.stdout.strip())
    assert r.returncode == 0, r.stdout + r.stderr
