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
    # MMTL's layers are flat, so it has no mask that follows the copper.
    assert set(CASES) == set(JS2D["cases"]) and set(CASES) - {"ms_mask"} == set(MMTL["cases"])


@pytest.mark.parametrize("name", SINGLE)
def test_lossless_impedance_and_effective_dk(fysa, name):
    f = fysa[name]
    for backend in ("quasistatic", "fullwave"):
        ref = JS2D["cases"][name][backend]
        assert rel(f["z0"], ref["z0"]) < 0.006, backend
        assert rel(f["eps_eff"], ref["eps_eff"]) < 0.008, backend
    if name not in MMTL["cases"]:
        return
    # MMTL's boundary elements have not settled as far (0.1 % per doubling).
    assert rel(f["z0"], MMTL["cases"][name]["z0"]) < 0.008
    assert rel(f["eps_eff"], MMTL["cases"][name]["eps_eff"]) < 0.013


def test_the_three_references_agree_with_each_other():
    """The spread of the references is the limit of what the comparison can
    show: they are within 0.8 % of each other on Z0."""
    for name in SINGLE:
        a = JS2D["cases"][name]["quasistatic"]["z0"]
        b = JS2D["cases"][name]["fullwave"]["z0"]
        assert rel(a, b) < 0.002
        if name in MMTL["cases"]:
            assert rel(MMTL["cases"][name]["z0"], b) < 0.008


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
    conductors: within 2.5 %, the stripline four times nearer one plane
    included."""
    for fk in ("1e+09", "5e+09", "1e+10"):
        ref = JS2D["cases"][name]["fullwave"]["freqs"][fk]
        assert rel(fysa[name]["freqs"][fk]["r"], ref["r"]) < 0.025, fk


@pytest.mark.parametrize("name", SINGLE)
def test_conductor_resistance_at_100_mhz(fysa, name):
    """Where the skin depth (6.6 um) is a third of the copper: FYSA's
    sqrt(Rdc^2 + Rac^2) blend reads up to 9 % high."""
    ref = JS2D["cases"][name]["fullwave"]["freqs"]["1e+08"]
    got = fysa[name]["freqs"]["1e+08"]["r"]
    assert got >= ref["r"] and rel(got, ref["r"]) < 0.09


@pytest.mark.parametrize("name", SINGLE)
def test_the_simulations_dielectric_conductance_matches(fysa, name):
    """Air above a microstrip has no loss, and unlike plies count by the
    field in each (dispersion adds up to 0.1 % at 1 GHz)."""
    ref = JS2D["cases"][name]["quasistatic"]["freqs"]["1e+09"]
    assert rel(fysa[name]["freqs"]["1e+09"]["g"], ref["g"]) < 0.004


@pytest.mark.parametrize("name", SINGLE)
def test_the_field_solvers_own_conductance_matches(fysa, name):
    """The solver's own field-weighted G is within 0.3 % of the reference."""
    ref = JS2D["cases"][name]["quasistatic"]["freqs"]["1e+09"]
    assert rel(fysa[name]["g_solver_1ghz"], ref["g"]) < 0.003


@pytest.mark.parametrize("name", SINGLE)
def test_total_loss(fysa, name):
    """Within 2 %, but for the wide line on 0.8 mm at 10 GHz: 5 % low, where
    the reference's two solvers differ by 7 %."""
    for fk in ("1e+09", "5e+09", "1e+10"):
        ref = JS2D["cases"][name]["fullwave"]["freqs"][fk]
        bound = 0.055 if (name, fk) == ("ms_wide", "1e+10") else 0.02
        assert rel(fysa[name]["freqs"][fk]["alpha_db_m"], ref["alpha_db_m"]) < bound, fk


@pytest.mark.parametrize("name", PAIRS)
def test_pair_resistance_counts_proximity(fysa, name):
    """The odd-mode resistance is up to 13 % under a single line's: the solver's
    matrix has it, within 2 % of the full-wave solver from 1 GHz."""
    for fk in ("1e+09", "5e+09", "1e+10"):
        ref, got = JS2D["cases"][name]["fullwave"]["freqs"][fk], fysa[name]["freqs"][fk]
        for q in ("r11", "r_odd", "r_even"):
            assert rel(got[q], ref[q]) < 0.02, (q, fk)
