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
                             layers={1: mesh(WIDE), 2: mesh(HALF)}), [])
c.layer_order, c.visible_layers, c.layer_z = [2, 1], {1, 2}, {1: 0.0, 2: -3.0}
c.layer_colours = {1: "#ff0000", 2: "#0000ff"}
c.background = "#000000"
c.layer_alpha = lambda lid: 1.0
c.fit()

def at(x):
    img = c.grabFramebuffer()
    px, py = c.world_to_screen(x, 0.0)
    q = img.pixelColor(int(px * img.devicePixelRatio()), int(py * img.devicePixelRatio()))
    return "r" if q.red() > 200 and q.blue() < 60 else "b" if q.blue() > 200 else "?"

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
