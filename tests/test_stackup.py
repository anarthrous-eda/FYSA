"""SI stackup: gaps, Dk, soldermask, depths."""
from __future__ import annotations

import pytest

from tysa.importers.altium.extract import (
    STACK_PLY_COPPER,
    STACK_PLY_DIELECTRIC,
    STACK_PLY_SOLDERMASK,
    RawStackPly,
)
from tysa.stackup import DEFAULT_DIELECTRIC_DK, DEFAULT_SOLDERMASK_DK, Gap, Ply, build_stackup

from .design_builder import DesignBuilder, two_layer_stackup

MIL = 0.0254


def _ply(t: float, dk: float | None) -> Ply:
    return Ply(name="p", kind=STACK_PLY_DIELECTRIC, thickness_mm=t, dk=dk, df=None,
               dk_assumed=False, layer_id=0, z_top_mm=0.0)


def test_series_dk_of_two_plies():
    # Parallel plates: h / (h1/e1 + h2/e2).
    g = Gap((_ply(1.0, 4.5), _ply(0.5, 4.0)))
    assert g.thickness_mm == pytest.approx(1.5)
    assert g.dk == pytest.approx(1.5 / (1.0 / 4.5 + 0.5 / 4.0))


def test_sandbox_stackup(sandbox):
    st = sandbox.stackup
    assert [c.name for c in st.copper] == ["Top Layer", "L2", "L3", "Bottom Layer"]
    top, l2, l3, bot = st.copper
    assert top.above is None and bot.below is None
    assert top.below is not None and l2.below is not None
    assert top.below.thickness_mm == pytest.approx(2.8 * MIL)
    assert top.below.dk == pytest.approx(4.1)
    assert l2.below.thickness_mm == pytest.approx(12.6 * MIL)
    assert l2.below.dk == pytest.approx(4.8)
    assert l3.above is l2.below or l3.above == l2.below
    assert l2.is_plane and l2.plane_net == "P1V_PLANE_TEST"
    assert l3.is_plane and l3.plane_net == "GND"
    # Soldermask sits over the outer layers, not in a gap.
    assert top.mask is not None and bot.mask is not None
    assert top.mask.thickness_mm == pytest.approx(0.4 * MIL)
    assert bot.mask.dk == pytest.approx(3.5)
    assert not st.notes
    # Depths: the top copper face is z = 0.
    assert top.z_top_mm == 0.0
    assert l2.z_top_mm == pytest.approx(1.4 * MIL + 2.8 * MIL)
    assert st.dielectric_between(1, 39) == pytest.approx(2.8 * MIL)
    assert st.dielectric_between(1, 40) == pytest.approx(
        (2.8 + 1.378 + 12.6) * MIL)
    assert st.total_thickness_mm == pytest.approx(
        (0.4 + 1.4 + 2.8 + 1.378 + 12.6 + 1.378 + 2.8 + 1.4 + 0.4) * MIL)


def test_flat_stackup_fallback_drops_gap_below_bottom():
    b = DesignBuilder()
    # FYPA's Altium reader can leave the bottom mask as a gap below Bottom.
    stack = list(two_layer_stackup(gap_mm=1.2, dk=4.0))
    from dataclasses import replace
    stack[1] = replace(stack[1], dielectric_thickness_mm=0.0102, dielectric_dk=3.5)
    b.stackup = tuple(stack)
    st = build_stackup(b.project())
    assert [c.layer_id for c in st.copper] == [1, 32]
    assert st.copper[0].below is not None
    assert st.copper[0].below.thickness_mm == pytest.approx(1.2)
    assert st.copper[1].below is None
    assert st.total_thickness_mm == pytest.approx(1.2 + 0.07)
    assert any("No ply-by-ply stack" in n for n in st.notes)


def test_missing_dk_is_assumed_and_flagged():
    b = DesignBuilder()
    b.plies = (
        RawStackPly("F.Mask", STACK_PLY_SOLDERMASK, 0.01),
        RawStackPly("F.Cu", STACK_PLY_COPPER, 0.035, layer_id=1),
        RawStackPly("core", STACK_PLY_DIELECTRIC, 1.5),
        RawStackPly("B.Cu", STACK_PLY_COPPER, 0.035, layer_id=32),
    )
    st = build_stackup(b.project())
    top = st.copper[0]
    assert top.below is not None
    assert top.below.dk == pytest.approx(DEFAULT_DIELECTRIC_DK)
    assert top.below.dk_assumed
    assert top.mask is not None and top.mask.dk == DEFAULT_SOLDERMASK_DK
    assert st.copper[1].mask is None
    assert top.z_top_mm == 0.0 and st.plies[0].z_top_mm == pytest.approx(-0.01)
    assert any("No Dk stored" in n for n in st.notes)


def test_plies_that_disagree_with_the_layers_are_not_used():
    b = DesignBuilder()
    b.plies = (RawStackPly("F.Cu", STACK_PLY_COPPER, 0.035, layer_id=1),
               RawStackPly("core", STACK_PLY_DIELECTRIC, 1.5, dk=4.0))
    st = build_stackup(b.project())
    assert [c.layer_id for c in st.copper] == [1, 32]
    assert any("does not match" in n for n in st.notes)
