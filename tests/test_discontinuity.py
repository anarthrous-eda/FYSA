"""Width steps and open ends (fysa.sim.discontinuity)."""
from __future__ import annotations

import json

import numpy as np
import pytest

from fysa.sim.channel import export_sparams
from fysa.sim.discontinuity import open_end_m, step_cl
from fysa.sim.settings import SimSettings
from fysa.viewer.copper import build_copper
from scripts import validate_steps as v

from .test_coupling import four_layer_stackup
from .design_builder import DesignBuilder


def test_the_formulas_against_the_3d_solves():
    ref = json.loads(v.STORED.read_text())
    for q in ref["steps"]:
        c, l = v.fysa(q["wide_mm"], q["narrow_mm"])
        assert c == pytest.approx(q["c_ff"], abs=max(1.5, 0.35 * q["c_ff"])), q
        assert l == pytest.approx(q["l_ph"], abs=max(5.0, 0.35 * q["l_ph"])), q
    for q in ref["ends"]:
        assert v.fysa(q["width_mm"], 0)[0] == pytest.approx(q["c_ff"], rel=0.15), q


def test_a_step_is_nothing_at_equal_widths_and_grows_smoothly():
    assert step_cl(1e-3, 1e-3, 1e-3, 4.3, 1e-12) == (0.0, 0.0)
    r = np.linspace(1.01, 8, 300)
    cl = np.array([step_cl(x * 1e-3, 1e-3, 1e-3, 4.3, 1e-9) for x in r])
    assert (np.diff(cl, axis=0) >= -1e-18).all()
    assert np.diff(cl[:, 0]).max() < 0.05 * cl[-1, 0]


def test_open_end_is_about_half_the_height():
    # The usual rule for a wide trace on FR-4: 0.4 to 0.5 of the height.
    assert 0.4 < open_end_m(2e-3, 1e-3, 4.3, 3.3) / 1e-3 < 0.5


def line(w1: float, w2: float, layer: int = 1):
    d = DesignBuilder(stackup=four_layer_stackup())
    d.part("U1", "IC", {"1": "SIG"}, at=(0, 0))
    d.part("U2", "IC", {"1": "SIG"}, at=(20, 0))
    d.track("SIG", (0, 0), (10, 0), width=w1, layer=layer)
    d.track("SIG", (10, 0), (20, 0), width=w2, layer=layer)
    d.pour("GND", -5, -5, 25, 5, 2)
    b = d.board()
    b.attach_copper(build_copper(b).shapes)
    return b


def s_of(b, **kw):
    return export_sparams(b, ["SIG"], [("U1", "1"), ("U2", "1")], None, freqs=np.array([10e9]),
                          settings=SimSettings(pads=False, losses=False, **kw)).s[0]


def test_steps_are_in_the_circuit_and_can_be_turned_off():
    stepped, plain = line(0.6, 0.15), line(0.2, 0.2)
    assert 1e-3 < np.abs(s_of(stepped) - s_of(stepped, steps=False)).max() < 0.1
    assert np.allclose(s_of(plain), s_of(plain, steps=False), atol=1e-12)
    # Still reciprocal and lossless.
    s = s_of(stepped)
    assert abs(s[0, 1] - s[1, 0]) < 1e-9 and abs(s[0, 0]) ** 2 + abs(s[1, 0]) ** 2 == pytest.approx(
        1.0, abs=1e-6)


def test_an_end_with_nothing_on_it_is_open():
    d = DesignBuilder(stackup=four_layer_stackup())
    d.part("U1", "IC", {"1": "SIG"}, at=(0, 0))
    d.part("U2", "IC", {"1": "SIG"}, at=(20, 0))
    d.track("SIG", (0, 0), (20, 0), width=0.2, layer=1)
    d.track("SIG", (10, 0), (10, 4), width=0.2, layer=1)
    b = d.board()
    # A stub acting longer turns S21 further.
    assert np.angle(s_of(b)[1, 0]) != pytest.approx(np.angle(s_of(b, steps=False)[1, 0]), abs=1e-4)
