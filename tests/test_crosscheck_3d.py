"""FYSA's via and line models against stored openEMS (3D FDTD) results, see
docs/validation-crosscheck.md.

The Touchstone files in ``tests/data/crosscheck/openems`` were written by
``scripts/crosscheck_3d_openems.py``; openEMS is not needed here. These
tests pin what the document reports: where FYSA agrees with the 3D result,
and the size of each gap where it does not. A change to FYSA's via or line
model that moves a figure past its bound fails here, and the document then
needs the new numbers.
"""
from __future__ import annotations

import numpy as np
import pytest

from scripts import crosscheck_3d as cc
from scripts.crosscheck_3d_structures import MESH_LEVELS_MM, STRUCTURES

BEST = "fine"


def result(name: str, level: str = BEST) -> dict:
    out = cc.compare(name, level)
    assert out is not None, f"no stored openEMS result for {name} at the {level} mesh"
    return out


def at(rows: list[dict], f_ghz: float) -> dict:
    return min(rows, key=lambda r: abs(r["f_ghz"] - f_ghz))


def test_every_structure_has_a_stored_result():
    for name in STRUCTURES:
        level = "medium" if name == "via_stub_nopad" else BEST
        assert cc.load_openems(name, level) is not None, name
    f, s11, s21, info = cc.load_openems("line", BEST)
    assert f[0] == pytest.approx(0.1e9) and f[-1] == pytest.approx(30e9)
    assert info["reference_planes_mm"] == [-6.0, 6.0]


def test_openems_plain_line_matches_the_2d_solve():
    """The check on openEMS itself: at every mesh its line is within 0.3 %
    of FYSA's 2D impedance and 0.3 % of its delay, and reflects under
    -40 dB."""
    rows = cc.line_check()
    assert [r["level"] for r in rows] == ["coarse", "medium", "fine"]
    for r in rows:
        assert r["z_2ghz"] / r["fysa_z"] == pytest.approx(1.0, abs=0.003), r["level"]
        assert r["delay_ps_per_mm"] / r["fysa_delay_ps_per_mm"] == pytest.approx(1.0, abs=0.004)
        assert r["max_s11_db"] < -40.0
    zc, ec = cc.line_closed_form()
    assert rows[-1]["z_2ghz"] == pytest.approx(zc, rel=0.01)


def test_openems_results_are_settled_across_three_meshes():
    """Mesh convergence: across 67, 50 and 33 um cells the via's delay, its
    effective impedance and the stub's null each stay within 4 %, and the
    slot's S21 at 10 GHz within 0.1 dB."""
    via = {lv: result("via_through", lv) for lv in ("coarse", "medium", "fine")}
    delays = [v["openems_excess_delay_ps"] for v in via.values()]
    assert max(delays) / min(delays) < 1.04
    z = [v["openems_z_eff"] for v in via.values()]
    assert max(z) / min(z) < 1.04
    nulls = [result("via_stub", lv)["openems_null"][0] for lv in ("coarse", "medium", "fine")]
    assert max(nulls) / min(nulls) < 1.04
    slot = [at(result("slot", lv)["rows"], 10.0)["openems_s21_db"]
            for lv in ("coarse", "medium", "fine")]
    assert max(slot) - min(slot) < 0.1


def test_via_delay_and_insertion_loss_to_20_ghz():
    """Through via with two ground vias: FYSA's delay is 3 to 6 % short
    (the spread is openEMS's own, between meshes) and its |S21| within
    0.6 dB of openEMS to 20 GHz, always on the high side (FYSA has no power
    going into the plane pair)."""
    r = result("via_through")
    assert r["fysa_excess_delay_ps"] / r["openems_excess_delay_ps"] == pytest.approx(0.955, abs=0.03)
    assert r["max_s21_db_diff_to_20ghz"] < 0.6
    assert all(row["fysa_s21_db"] > row["openems_s21_db"] for row in r["rows"])


def test_via_impedance_gap_is_as_documented():
    """The coaxial barrel reads about 28 % below the effective impedance of
    the 3D via, and 44 % below with no ground via: FYSA shows a capacitive
    via where the 3D one is inductive."""
    r = result("via_through")
    assert r["fysa_z_eff"] == pytest.approx(r["via"]["z0"], rel=0.02)   # the figure means Z0
    assert r["fysa_z_eff"] / r["openems_z_eff"] == pytest.approx(0.72, abs=0.03)
    assert r["fysa_series_l_nh"] < 0 < r["openems_series_l_nh"]
    alone = result("via_through_noreturn")
    assert alone["fysa_z_eff"] / alone["openems_z_eff"] == pytest.approx(0.56, abs=0.03)


def test_power_into_the_plane_pair_is_not_in_fysa():
    r = at(result("via_through")["rows"], 20.0)
    assert 0.10 < r["openems_power_lost"] < 0.18
    alone = at(result("via_through_noreturn")["rows"], 10.0)
    assert 0.20 < alone["openems_power_lost"] < 0.30
    assert alone["fysa_s21_db"] - alone["openems_s21_db"] > 1.0


def test_stub_null_gap_is_as_documented():
    """FYSA puts the 1.4 mm stub's null at c / (4 L sqrt(Dk)) = 26 GHz; the
    3D result is 20.2 to 20.8 GHz. Without the pad at the stub's end it is
    22.7 GHz (same mesh as the 20.2), so the pad is under half of the gap."""
    r = result("via_stub")
    assert r["fysa_null"][0] / 1e9 == pytest.approx(26.0, abs=0.2)
    assert r["fysa_null"][0] / r["openems_null"][0] == pytest.approx(1.27, abs=0.04)
    assert r["fysa_shunt_c_ff"] / r["openems_shunt_c_ff"] == pytest.approx(1.76, abs=0.1)
    bare = result("via_stub_nopad", "medium")
    padded = result("via_stub", "medium")
    assert padded["openems_null"][0] < bare["openems_null"][0] < r["fysa_null"][0]
    assert bare["openems_null"][0] / 1e9 == pytest.approx(22.7, abs=0.3)


@pytest.mark.parametrize("name", ["slot", "split"])
def test_plane_gap_is_not_in_fysas_line_model(name):
    """With *Model plane gaps* off (as the cross-check is run) FYSA solves
    the trace as if the plane were solid: no reflection and no loss, where
    openEMS loses 4 to 6 dB at 10 GHz. The gap model itself is held to the
    same openEMS runs in tests/test_plane_gap.py."""
    r = result(name)
    row = at(r["rows"], 10.0)
    assert row["fysa_s21_db"] > -0.01 and row["fysa_s11_db"] < -100.0
    assert -6.5 < row["openems_s21_db"] < -3.5
    assert r["openems_series_l_nh"] > 0.7


def test_stored_meshes_are_the_documented_ones():
    for level, d in MESH_LEVELS_MM.items():
        ref = cc.load_openems("line", level)
        if ref is not None:
            assert ref[3]["cell_mm"] == pytest.approx(d)
    assert np.isclose(MESH_LEVELS_MM["fine"], 0.2 / 6)
