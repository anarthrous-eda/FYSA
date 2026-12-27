"""FYSA's 2D line parameters against stored results of independent field
solvers (js-2d-fields and MMTL's bem), see docs/validation-crosscheck.md.

The reference numbers in ``tests/data/crosscheck`` were written by
``scripts/crosscheck_2d.py`` from those programs; the programs themselves
are not needed here. The bounds are the differences that document reports,
rounded up: a change to FYSA's solver or loss model that moves a result
past them fails here.
"""
from __future__ import annotations

import pytest

from scripts.crosscheck_2d import CASES, fysa_case, load



def stored(tool: str) -> dict:
    ref = load(tool)
    assert ref is not None, f"tests/data/crosscheck/2d_{tool}.json is missing"
    return ref


JS2D = stored("js2d")
MMTL = stored("mmtl")
SINGLE = [n for n, c in CASES.items() if not c.get("gap")]
PAIRS = [n for n, c in CASES.items() if c.get("gap")]


@pytest.fixture(scope="module")
def fysa() -> dict:
    return {n: fysa_case(c) for n, c in CASES.items()}


def rel(a: float, b: float) -> float:
    return abs(a / b - 1.0)


def test_references_are_stored():
    assert set(CASES) <= set(JS2D["cases"]) and set(CASES) <= set(MMTL["cases"])


@pytest.mark.parametrize("name", SINGLE)
def test_lossless_impedance_and_effective_dk(fysa, name):
    f = fysa[name]
    for backend in ("quasistatic", "fullwave"):
        ref = JS2D["cases"][name][backend]
        assert rel(f["z0"], ref["z0"]) < 0.006, backend
        assert rel(f["eps_eff"], ref["eps_eff"]) < 0.008, backend
    # MMTL's boundary elements have not settled as far (0.1 % per doubling).
    assert rel(f["z0"], MMTL["cases"][name]["z0"]) < 0.008
    assert rel(f["eps_eff"], MMTL["cases"][name]["eps_eff"]) < 0.013


def test_the_three_references_agree_with_each_other():
    """The spread of the references is the limit of what the comparison can
    show: they are within 0.8 % of each other on Z0."""
    for name in SINGLE:
        a = JS2D["cases"][name]["quasistatic"]["z0"]
        b = JS2D["cases"][name]["fullwave"]["z0"]
        c = MMTL["cases"][name]["z0"]
        assert rel(a, b) < 0.002 and rel(c, b) < 0.008


@pytest.mark.parametrize("name", PAIRS)
def test_pair_modes_and_coupling(fysa, name):
    f = fysa[name]
    for ref in (JS2D["cases"][name]["quasistatic"], JS2D["cases"][name]["fullwave"],
                MMTL["cases"][name]):
        assert rel(f["z_even"], ref["z_even"]) < 0.006
        assert rel(f["z_odd"], ref["z_odd"]) < 0.003
        assert rel(f["k_l"], ref["k_l"]) < 0.025
        assert rel(f["k_c"], ref["k_c"]) < 0.015


@pytest.mark.parametrize("name", SINGLE)
def test_conductor_resistance_from_1_ghz(fysa, name):
    """Against the full-wave solver, which solves the current inside the
    conductors: within 3 % on microstrip and centred stripline, 7 % high on
    the stripline four times nearer one plane."""
    bound = 0.075 if name == "sl_offset" else 0.03
    for fk in ("1e+09", "5e+09", "1e+10"):
        ref = JS2D["cases"][name]["fullwave"]["freqs"][fk]
        assert rel(fysa[name]["freqs"][fk]["r"], ref["r"]) < bound, fk


@pytest.mark.parametrize("name", SINGLE)
def test_conductor_resistance_at_100_mhz(fysa, name):
    """Where the skin depth (6.6 um) is a third of the copper: FYSA's
    sqrt(Rdc^2 + Rac^2) blend reads up to 9 % high."""
    ref = JS2D["cases"][name]["fullwave"]["freqs"]["1e+08"]
    got = fysa[name]["freqs"]["1e+08"]["r"]
    assert got >= ref["r"] and rel(got, ref["r"]) < 0.09


def test_dielectric_conductance_gap_is_as_documented(fysa):
    """FYSA applies the layer's Df to the whole capacitance, so G is high
    wherever part of the field is in air or in a lower-loss ply: +12 to
    +19 % on bare microstrip and on the two-ply stripline, under 3 % under
    soldermask and exact in a homogeneous stripline."""
    for name, lo, hi in (("ms_thin", 0.12, 0.15), ("ms_thick", 0.17, 0.19),
                         ("ms_wide", 0.11, 0.135), ("sl_offset", 0.15, 0.17),
                         ("ms_mask", 0.02, 0.03), ("sl_centred", -0.002, 0.002)):
        ref = JS2D["cases"][name]["quasistatic"]["freqs"]["1e+09"]
        d = fysa[name]["freqs"]["1e+09"]["g"] / ref["g"] - 1.0
        assert lo < d < hi, name


@pytest.mark.parametrize("name", SINGLE)
def test_the_field_solvers_own_conductance_matches(fysa, name):
    """The gap above is in how the simulations take G, not in the solver:
    the solver's own field-weighted G is within 0.3 % of the reference."""
    ref = JS2D["cases"][name]["quasistatic"]["freqs"]["1e+09"]
    assert rel(fysa[name]["g_solver_1ghz"], ref["g"]) < 0.003


@pytest.mark.parametrize("name", SINGLE)
def test_total_loss_is_within_15_percent_and_never_low(fysa, name):
    for fk in ("1e+09", "5e+09", "1e+10"):
        if name == "ms_wide" and fk != "1e+09":
            continue            # dispersion on the 0.8 mm substrate: see the document
        ref = JS2D["cases"][name]["fullwave"]["freqs"][fk]
        d = fysa[name]["freqs"][fk]["alpha_db_m"] / ref["alpha_db_m"] - 1.0
        assert 0.0 < d < 0.15, (name, fk)


def test_pair_resistance_leaves_out_proximity(fysa):
    """FYSA gives each line of a pair its single-line resistance. It matches
    the pair's self term R11, and so sits between the odd- and even-mode
    resistances: 14 % above the odd mode of the tight microstrip pair."""
    for name in PAIRS:
        ref = JS2D["cases"][name]["fullwave"]["freqs"]["5e+09"]
        r = fysa[name]["freqs"]["5e+09"]["r"]
        assert rel(r, ref["r11"]) < 0.02
        assert ref["r_odd"] < r < ref["r_even"]
    odd = JS2D["cases"]["ms_pair"]["fullwave"]["freqs"]["5e+09"]["r_odd"]
    assert fysa["ms_pair"]["freqs"]["5e+09"]["r"] / odd - 1.0 == pytest.approx(0.145, abs=0.01)


def test_flat_mask_model_against_a_conformal_mask(fysa):
    """FYSA's mask fills up to the mask's top right across the section; the
    same trace under a mask that follows the copper reads 2.9 % higher."""
    conformal = JS2D["cases"]["ms_mask_conformal"]["fullwave"]["z0"]
    assert fysa["ms_mask"]["z0"] / conformal - 1.0 == pytest.approx(-0.029, abs=0.004)
