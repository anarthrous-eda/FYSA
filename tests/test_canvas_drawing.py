"""The board canvas's real OpenGL frame: which layer covers which, from both
sides. Needs a Qt platform with OpenGL (skipped on ``offscreen``)."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

pytest.importorskip("PySide6")

_SCRIPT = '''
import sys
import numpy as np
from types import SimpleNamespace
from shapely import box
from PySide6.QtWidgets import QApplication
from fysa.surface_format import install_default_surface_format
install_default_surface_format()
app = QApplication([])
from fysa.viewer.canvas import BoardCanvas

HALF = np.array([[0, -20], [30, -20], [0, 20], [30, -20], [30, 20], [0, 20]], np.float32)
WIDE = np.array([[-30, -20], [30, -20], [-30, 20], [30, -20], [30, 20], [-30, 20]], np.float32)

def mesh(v):
    return SimpleNamespace(vertices=v, edges=np.zeros((0, 2), np.float32))

c = BoardCanvas()
c.resize(320, 240)
c.show()
app.processEvents()
if not c._drawable:
    print("no OpenGL", c.gl_error)
    sys.exit(77)
c.show_scale_bar = False
c.set_copper(SimpleNamespace(bounds=(-30.0, -20.0, 30.0, 20.0),
                             shapes={(2, "GND"): box(0, -20, 30, 20)},
                             layers={1: mesh(WIDE), 2: mesh(HALF)}), [])
c.layer_order, c.visible_layers, c.layer_z = [2, 1], {1, 2}, {1: 0.0, 2: -3.0}
c.layer_colours = {1: "#ff0000", 2: "#0000ff"}
c.plain_copper = True
c.fit()

def pixel(x):
    img = c.grabFramebuffer()
    px, py = c.world_to_screen(x, 0.0)
    return img.pixelColor(int(px * img.devicePixelRatio()), int(py * img.devicePixelRatio()))

def at(x):
    q = pixel(x)
    if q.red() > 200 and max(q.green(), q.blue()) < 60:
        return "r"
    return "b" if q.blue() > 200 and max(q.green(), q.red()) < 60 else "?"

for mode in ("2d", "3d"):
    c.set_view_mode(mode)
    assert at(15) == "r" and at(-15) == "r", (mode, "above", at(15), at(-15))
    c.flip_board()
    assert c.world_to_screen(15, 0)[0] < 160
    assert at(15) == "b" and at(-15) == "r", (mode, "below", at(15), at(-15))
    c.flip_board()
# The active layer covers the others, whichever side it is on.
c.set_view_mode("2d")
c.active_layer = 2
assert at(15) == "b"

# A plane layer covers what is under it too, unless it is set see-through.
c.faint_layers = {2}
for mode in ("2d", "3d"):
    c.set_view_mode(mode)
    c.active_layer = 2 if mode == "2d" else 1
    if mode == "3d":
        c.flip_board()                      # the plane is the lower layer
    assert at(15) == "b", (mode, at(15))
    c.layer_opacity = {2: 0.5}
    q = pixel(15)
    assert 90 < q.red() < 165 and 90 < q.blue() < 165, (mode, q.getRgb())
    c.layer_opacity = {}
c.flip_board()
c.set_view_mode("2d")
c.active_layer, c.faint_layers = 2, set()

# The selected plane starts at the centre of the view. Count separate yellow
# dashes along its left edge, clear of the corners and any other copper edges.
def dashes():
    img = c.grabFramebuffer()
    column = [img.pixelColor(img.width() // 2, y)
              for y in range(img.height() // 4, 3 * img.height() // 4)]
    yellow = [q.red() > 180 and q.green() > 180 and q.blue() < 80 for q in column]
    return sum(a and not b for a, b in zip(yellow, yellow[1:]))

c.set_selected_nets(frozenset({"GND"}))
assert at(15) == "b" and at(-15) == "r"  # no fill
count = dashes()
assert count >= 5
c.mpp /= 2
assert abs(dashes() - count) <= 1        # same spacing at twice the zoom
c.fit()
c.visible_layers = {1}
assert not dashes()
c.visible_layers = {1, 2}
c.layer_opacity = {2: 0.0}
assert not dashes()
c.layer_opacity = {}
c.set_view_mode("3d")
assert dashes() >= 5
c.set_selected_nets(frozenset())
assert not dashes()

# The lit pass: a green board in place of the layers, a white part on top of
# it that hides from below, and the selected net over the board.
from fysa.viewer.lit_surface import SurfaceDraw, flat_vertices
c.active_layer = 1
c.lit.set_geometry("board", flat_vertices(WIDE))
part = flat_vertices(HALF)
part[:, 2] = 1.0
c.lit.set_geometry("part", part)

def rgb(x):
    img = c.grabFramebuffer()
    px, py = c.world_to_screen(x, 0.0)
    q = img.pixelColor(int(px * img.devicePixelRatio()), int(py * img.devicePixelRatio()))
    return q.red(), q.green(), q.blue()

green, white = (0.0, 0.5, 0.0, 1.0), (0.9, 0.9, 0.9, 1.0)
for projection in ("perspective", "orthographic"):
    c.set_projection(projection)
    c.surface_draws = [SurfaceDraw("board", green, spec=0.0)]
    c.set_view_mode("2d")
    r, g, b = rgb(-15)
    assert g > 60 > max(r, b), (r, g, b)
    c.set_view_mode("3d")
    c.surface_draws = [SurfaceDraw("board", green, spec=0.0, base=True)]
    c.body_draws = {"top": [SurfaceDraw("part", white, spec=0.0, base=True)], "bottom": []}
    r, g, b = rgb(-15)
    assert g > 60 > max(r, b), (r, g, b)
    assert min(rgb(15)) > 120, rgb(15)
    c.set_selected_nets(frozenset({"GND"}))
    assert not dashes()                 # the selection is on the other face
    c.flip_board()
    assert dashes() >= 5
    c.set_selected_nets(frozenset())
    r, g, b = rgb(15)
    assert g > 60 > max(r, b), ("below", r, g, b)
    c.flip_board()
    # Over the layers the part still covers what is under it.
    c.surface_draws = []
    assert min(rgb(15)) > 120 and rgb(-15)[0] > 200, (rgb(15), rgb(-15))

# Of a buffer holding several parts, only the runs asked for are drawn.
two = np.concatenate([part, part])
two[6:, 0] -= 30.0
c.lit.set_geometry("two", two)
c.surface_draws = [SurfaceDraw("board", green, spec=0.0, base=True)]
def parts(first):
    runs = np.array(first, np.int32), np.full(len(first), 6, np.int32)
    c.body_draws = {"top": [SurfaceDraw("two", white, spec=0.0, base=True, ranges=runs)],
                    "bottom": []}
    return min(rgb(-15)) > 120, min(rgb(15)) > 120
assert parts([6]) == (True, False) and parts([0]) == (False, True)
assert parts([0, 6]) == (True, True) and parts([]) == (False, False)

# Each face's paint shows from its own side only.
c.body_draws = {"top": [], "bottom": []}
red, blue = (0.8, 0.0, 0.0, 1.0), (0.0, 0.0, 0.8, 1.0)
c.surface_draws = [SurfaceDraw("board", green, spec=0.0, base=True),
                   SurfaceDraw("board", green, z=-1.6, nz=-1.0, spec=0.0, base=True),
                   SurfaceDraw("board", red, spec=0.0),
                   SurfaceDraw("board", blue, z=-1.6, nz=-1.0, spec=0.0)]
for projection in ("perspective", "orthographic"):
    c.set_projection(projection)
    r, g, b = rgb(-15)
    assert r > 60 > max(g, b), ("top", r, g, b)
    c.flip_board()
    r, g, b = rgb(-15)
    assert b > 60 > max(r, g), ("bottom", r, g, b)
    c.flip_board()
assert c.gl_error is None, c.gl_error
print("ok")
'''


def test_layers_cover_each_other_from_both_sides():
    env = {k: v for k, v in os.environ.items() if k != "QT_QPA_PLATFORM"}
    if sys.platform.startswith("linux") and not env.get("DISPLAY"):
        pytest.skip("no display")
    # In its own process: the test run itself uses the offscreen platform.
    r = subprocess.run([sys.executable, "-c", _SCRIPT], env=env, capture_output=True,
                       text=True, timeout=120)
    if r.returncode == 77:
        pytest.skip(r.stdout.strip())
    assert r.returncode == 0, r.stdout + r.stderr
