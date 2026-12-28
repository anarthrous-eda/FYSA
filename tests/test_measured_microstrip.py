"""FYSA against the measured FR-4 microstrip (docs/validation.md, "Measured
microstrip"; scripts/validate_measured_microstrip.py). The numbers pinned
here are the ones the docs quote."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

from fysa.sim.settings import SimSettings
from fysa.sim.touchstone import read_touchstone
from fysa.validation.similarity import compare_touchstone

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "ExampleDesigns" / "Validation_FR4_Microstrip" / "reference"

#: docs/validation.md: FYSA at its default settings, (S11, S21) per band.
RMS = {"0.1 - 5 GHz": (0.015, 0.006), "0.1 - 10 GHz": (0.030, 0.013),
       "0.1 - 14 GHz": (0.034, 0.018)}
#: The same with the setting *Width steps and open ends* off.
RMS_NO_STEPS = {"0.1 - 5 GHz": (0.022, 0.054), "0.1 - 10 GHz": (0.054, 0.108),
                "0.1 - 14 GHz": (0.065, 0.137)}
#: The same with the setting *Microstrip dispersion* off.
RMS_STATIC = {"0.1 - 5 GHz": (0.011, 0.021), "0.1 - 10 GHz": (0.051, 0.102),
              "0.1 - 14 GHz": (0.094, 0.196)}
SPS = {"0.1 - 5 GHz": (99.0, 99.5), "0.1 - 10 GHz": (97.9, 98.9),
       "0.1 - 14 GHz": (97.4, 98.5)}


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location(
        "validate_measured_microstrip", ROOT / "scripts" / "validate_measured_microstrip.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod                 # its dataclass looks there
    spec.loader.exec_module(mod)
    yield mod
    sys.modules.pop(spec.name, None)


@pytest.fixture(scope="module")
def case(script):
    net = script.load_measured()
    return net, script.fysa_section(net.freqs_hz)


def test_measurement_as_published(script):
    net = script.load_measured()
    assert net.freqs_hz.size == 279
    assert net.freqs_hz[0] == pytest.approx(0.1e9) and net.freqs_hz[-1] == pytest.approx(14e9)
    assert script.baseline() == {"0.1 - 5 GHz": (0.0222, 0.0575),
                                 "0.1 - 10 GHz": (0.0559, 0.1143),
                                 "0.1 - 14 GHz": (0.0671, 0.1467)}


def test_rms_error_against_the_measurement(script, case):
    net, sec = case
    got = script.band_errors(net.freqs_hz, sec.s, net.s)
    for band, (s11, s21) in RMS.items():
        assert got[band][0] == pytest.approx(s11, abs=0.002), band
        assert got[band][1] == pytest.approx(s21, abs=0.004), band


def test_dispersion_lowers_the_error(script, case):
    """Nothing is refitted: Dk, Df and the geometry are the same in both.
    (S11 to 5 GHz is 0.004 better without it.)"""
    net, sec = case
    off = script.fysa_section(net.freqs_hz, SimSettings(dispersion=False))
    got = script.band_errors(net.freqs_hz, sec.s, net.s)
    was = script.band_errors(net.freqs_hz, off.s, net.s)
    for band, (s11, s21) in RMS_STATIC.items():
        assert was[band] == pytest.approx((s11, s21), abs=0.004), band
        assert got[band][1] < 0.4 * was[band][1], band
        assert got[band][0] < (0.65 * was[band][0] if band != "0.1 - 5 GHz" else 0.017), band


def test_the_width_steps_were_the_missing_delay(script, case):
    """2.5 % of phase was missing at every frequency from 1 GHz up, here and
    in the closed-form baseline."""
    net, sec = case
    off = script.fysa_section(net.freqs_hz, SimSettings(steps=False))
    was = script.band_errors(net.freqs_hz, off.s, net.s)
    for band, (s11, s21) in RMS_NO_STEPS.items():
        assert was[band] == pytest.approx((s11, s21), abs=0.004), band
    pm, p0, p1 = (script.phase_deg(script.means(x)[1]) for x in (net.s, off.s, sec.s))
    for ghz in (1, 2, 5, 10, 14):
        i = int(np.argmin(abs(net.freqs_hz - ghz * 1e9)))
        assert 0.02 < 1 - p0[i] / pm[i] < 0.035 and abs(1 - p1[i] / pm[i]) < 0.008, ghz


def test_without_steps_fysa_matches_the_closed_form_baseline(script, case):
    """Both have the same dispersion formula, and no step."""
    net, _sec = case
    sec = script.fysa_section(net.freqs_hz, SimSettings(steps=False))
    got, base = script.band_errors(net.freqs_hz, sec.s, net.s), script.baseline()
    for band in RMS:
        assert got[band] == pytest.approx(base[band], abs=0.011), band


def test_similarity_against_the_measurement(script, case):
    net, sec = case
    got = script.band_similarity(net.freqs_hz, sec.s, net.s)
    for band, (s11, s21) in SPS.items():
        assert got[band][0] == pytest.approx(s11, abs=0.3), band
        assert got[band][1] == pytest.approx(s21, abs=0.3), band


def test_magnitude_and_phase(script, case):
    net, sec = case
    mag = script.magnitude_errors(net.freqs_hz, sec.s, net.s)
    assert mag["0.1 - 5 GHz"] == pytest.approx((0.014, 0.004), abs=0.002)
    assert mag["0.1 - 10 GHz"] == pytest.approx((0.026, 0.010), abs=0.003)
    assert mag["0.1 - 14 GHz"] == pytest.approx((0.029, 0.010), abs=0.003)
    f = net.freqs_hz
    pm = script.phase_deg(script.means(net.s)[1])
    pf = script.phase_deg(script.means(sec.s)[1])
    for ghz, measured, fysa in ((1, 49.4, 49.3), (10, 457.5, 456.7), (14, 645.9, 648.0)):
        i = int(np.argmin(abs(f - ghz * 1e9)))
        assert pm[i] == pytest.approx(measured, abs=0.1)
        assert pf[i] == pytest.approx(fysa, abs=0.6)


def test_wide_line_against_its_own_measurement(script, case):
    """The 2.941 mm line: the effective Dk rises with frequency, in FYSA as
    measured. (Dk was fitted on this line with the same dispersion formula.)"""
    net, sec = case
    f = net.freqs_hz
    f50, e50, l50 = script.measured_50ohm()
    e = (sec.gamma_wide.imag * script.C0 / (2 * np.pi * f)) ** 2
    loss = sec.gamma_wide.real * script.NP_TO_DB / 100.0
    for ghz, e_meas, e_fysa, l_meas, l_fysa in ((1, 3.623, 3.630, 0.032, 0.037),
                                                 (10, 3.840, 3.853, 0.370, 0.367),
                                                 (14, 3.946, 3.978, 0.571, 0.519)):
        i = int(np.argmin(abs(f - ghz * 1e9)))
        j = int(np.argmin(abs(f50 - ghz * 1e9)))
        assert e50[j] == pytest.approx(e_meas, abs=0.001)
        assert l50[j] == pytest.approx(l_meas, abs=0.001)
        assert e[i] == pytest.approx(e_fysa, abs=0.01)
        assert loss[i] == pytest.approx(l_fysa, abs=0.004)
    i1 = int(np.argmin(abs(f - 1e9)))
    assert sec.z_ref[i1].real == pytest.approx(47.63, abs=0.1)
    assert sec.z_narrow[i1].real == pytest.approx(85.41, abs=0.2)


def test_section_is_a_physical_line(script, case):
    net, sec = case
    s = sec.s
    assert np.allclose(s[:, 0, 1], s[:, 1, 0], atol=1e-12)        # reciprocal
    assert np.allclose(s[:, 0, 0], s[:, 1, 1], atol=1e-12)        # symmetric
    assert np.all(np.linalg.svd(s, compute_uv=False)[:, 0] < 1.0)  # lossy
    # Lossless, the reference is real and the section conserves power.
    static = SimSettings(losses=False, dispersion=False, steps=False)
    ll = script.fysa_section(net.freqs_hz, static)
    assert np.allclose(ll.z_ref.imag, 0.0, atol=1e-9)
    assert ll.z_ref.real == pytest.approx(47.613, abs=0.05)
    assert np.allclose(abs(ll.s[:, 0, 0]) ** 2 + abs(ll.s[:, 1, 0]) ** 2, 1.0, atol=1e-9)
    # Its first S11 null is the README's hand-worked 4.135 GHz, on a finer sweep.
    fine = np.linspace(3.9e9, 4.4e9, 501)
    s11 = abs(script.fysa_section(fine, static).s[:, 0, 0])
    assert fine[int(np.argmin(s11))] == pytest.approx(4.135e9, abs=0.01e9)
    # With dispersion it still conserves power, and the reference rises.
    ld = script.fysa_section(net.freqs_hz, SimSettings(losses=False))
    assert np.allclose(ld.z_ref.imag, 0.0, atol=1e-9) and ld.z_ref[-1].real > 52.0
    assert np.allclose(abs(ld.s[:, 0, 0]) ** 2 + abs(ld.s[:, 1, 0]) ** 2, 1.0, atol=1e-9)


def test_committed_files_are_what_the_script_writes(script, case):
    net, sec = case
    saved = read_touchstone(REFERENCE / "fysa_line_90ohm_step.s2p")
    assert np.allclose(saved.freqs_hz, net.freqs_hz)
    assert np.allclose(saved.s, sec.s, atol=2e-3)
    assert (REFERENCE / "fysa_vs_measured.png").stat().st_size > 10_000
    # The whole-matrix score the docs quote for the two files.
    for fmax, score, tier in ((5e9, 98.0, "acceptable"), (10e9, 96.4, "acceptable"),
                              (14e9, 94.9, "acceptable")):
        c = compare_touchstone(REFERENCE / "fysa_line_90ohm_step.s2p",
                               REFERENCE / "line_90ohm_step.s2p", f_max_hz=fmax)
        assert c.score == pytest.approx(score, abs=0.3) and c.tier == tier
