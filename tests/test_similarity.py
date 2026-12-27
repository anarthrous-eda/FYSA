"""fysa.validation.similarity: the S-parameters similarity (Shlepnev 2021,
arXiv:2105.10057) and the RMS complex error, on cases worked by hand."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from fysa.sim.touchstone import Network, write_touchstone
from fysa.validation import similarity as sim
from fysa.validation.similarity import (
    compare,
    compare_touchstone,
    element_similarities,
    modified_hausdorff_distance,
    rms_complex_error,
    similarity,
    similarity_tier,
)

F = np.linspace(0.1e9, 10e9, 100)             # 100 MHz steps


def _line(f, delay_s=1e-9, loss=0.02):
    return np.exp(-loss * f / 1e9) * np.exp(-2j * np.pi * f * delay_s)


def test_identical_curves_score_100_and_zero_error():
    s = _line(F)
    assert similarity(F, s, s) == 100.0
    assert rms_complex_error(s, s) == 0.0
    assert similarity_tier(100.0) == "good"


def test_two_points_by_hand():
    # A = (0, 0) at 1 and 2 GHz; B = 0.1 and 0.3 at the same frequencies.
    # Nearest points are the ones at the same frequency (the others are a
    # whole unit of frequency away): distances 0.1 and 0.3, mean 0.2.
    f = np.array([1e9, 2e9])
    a, b = np.zeros(2, complex), np.array([0.1, 0.3j])
    assert modified_hausdorff_distance(f, a, f, b) == pytest.approx(0.2)
    assert similarity(f, a, b) == pytest.approx(80.0)
    assert rms_complex_error(a, b) == pytest.approx(math.sqrt((0.01 + 0.09) / 2))


def test_constant_offset_costs_its_size():
    a = np.full(F.size, 0.5 + 0.0j)
    assert similarity(F, a, a + 0.03j) == pytest.approx(97.0)
    assert similarity(F, a, a - 0.4) == pytest.approx(60.0)
    # A passive pair can be at most 2 apart; the score stops at 0.
    assert similarity(F, a * 2, -a * 2) == 0.0


def test_frequency_axis_unit():
    # The same flat curve sampled 20 MHz higher: a point's nearest neighbour
    # is 20 MHz away, 0.02 of a 1 GHz unit, 0.002 of a 10 GHz one. The shared
    # band drops one end point of each sweep, which leaves one of the 99
    # points 80 MHz from its neighbour: (98 x 0.02 + 0.08) / 99 = 0.0206.
    a = np.full(F.size, 0.5 + 0.0j)
    assert similarity(F, a, a, freq_b_hz=F + 20e6) == pytest.approx(97.94, abs=0.005)
    assert similarity(F, a, a, freq_b_hz=F + 20e6, f_norm_hz=10e9) == \
        pytest.approx(99.794, abs=0.001)


def test_delay_error_and_sweep_density():
    # 1 % more delay on a 1 ns line. On a shared grid a point can always
    # match its own frequency, so the distance is at most the mean |a - b|.
    for n, low, high in ((100, 82.0, 85.0), (1000, 93.0, 96.0)):
        f = np.linspace(0.1e9, 10e9, n)
        a, b = _line(f), _line(f, delay_s=1.01e-9)
        mean_abs = float(np.mean(abs(a - b)))
        assert rms_complex_error(a, b) == pytest.approx(0.31, abs=0.005)
        assert mean_abs == pytest.approx(0.276, abs=0.002)
        sps = similarity(f, a, b)
        assert sps >= 100.0 * (1.0 - mean_abs) - 1e-9
        # At 100 MHz steps (36 degrees of this line) neighbours are far apart
        # and the score is close to that bound; at 10 MHz steps a point finds
        # the same value at a nearby frequency and the score is much higher.
        assert low < sps < high, n


def test_directed_and_symmetric():
    # A is every other point of B, and B's other points are far from A.
    b = np.where(np.arange(F.size) % 2 == 0, 0.2, 0.9).astype(complex)
    fa, a = F[::2], b[::2]
    assert similarity(fa, a, b, freq_b_hz=F, directed=True) == 100.0
    both = similarity(fa, a, b, freq_b_hz=F)
    # Half of B's points are 0.7 in value and 0.1 of a unit in frequency
    # from the nearest point of A; the other half are on A.
    assert both == pytest.approx(100.0 * (1.0 - 0.5 * math.hypot(0.7, 0.1)), abs=0.5)
    # The shared band ends at A's last point, one short of B's.
    assert modified_hausdorff_distance(F[:-1], b[:-1], fa, a, directed=True) == \
        pytest.approx(1.0 - both / 100.0)


def test_matrix_scores_its_worst_element():
    s = np.zeros((F.size, 2, 2), complex)
    s[:, 0, 0] = s[:, 1, 1] = 0.1
    s[:, 0, 1] = s[:, 1, 0] = _line(F)
    t = s.copy()
    t[:, 1, 0] += 0.05
    el = element_similarities(F, s, t)
    assert el.shape == (2, 2)
    assert el[1, 0] == pytest.approx(95.0, abs=0.05)
    assert el[0, 0] == el[0, 1] == el[1, 1] == 100.0
    assert similarity(F, s, t) == el.min()


def test_band_limits_and_shared_band():
    a = np.full(F.size, 0.5 + 0.0j)
    b = a + np.where(F > 5e9, 0.2, 0.0)
    assert similarity(F, a, b, f_max_hz=5e9) == 100.0
    assert similarity(F, a, b, f_min_hz=5.05e9) == pytest.approx(80.0)
    assert rms_complex_error(a, b, F, f_max_hz=5e9) == 0.0
    assert rms_complex_error(a, b, F, f_min_hz=5.05e9) == pytest.approx(0.2)
    # Only the band both sweeps cover is compared.
    keep = F <= 5e9
    assert similarity(F[keep], a[keep], b, freq_b_hz=F) == 100.0
    with pytest.raises(ValueError, match="share no frequency band"):
        similarity(F, a, a, freq_b_hz=F + 100e9)


def test_bad_input_is_refused():
    a = np.zeros(F.size, complex)
    with pytest.raises(ValueError):
        similarity(F[:-1], a, a)
    with pytest.raises(ValueError):
        rms_complex_error(a, a[:-1])
    with pytest.raises(ValueError):
        rms_complex_error(a, a, f_max_hz=1e9)
    with pytest.raises(ValueError):
        similarity(F, a, a, f_norm_hz=0.0)


def test_tiers():
    assert [similarity_tier(x) for x in (99.0, 98.99, 90.0, 89.9, 80.0, 79.9, 0.0)] == \
        ["good", "acceptable", "acceptable", "inconclusive", "inconclusive", "bad", "bad"]


def test_chunked_distance_matches_one_pass(monkeypatch):
    a, b = _line(F), _line(F, delay_s=1.05e-9)
    whole = modified_hausdorff_distance(F, a, F, b)
    monkeypatch.setattr(sim, "_CHUNK", 7)
    assert modified_hausdorff_distance(F, a, F, b) == pytest.approx(whole, rel=1e-12)


def _two_port(f, s21, z0=50.0):
    s = np.zeros((f.size, 2, 2), complex)
    s[:, 0, 1] = s[:, 1, 0] = s21
    return Network(freqs_hz=f, s=s, z0=np.full(2, z0))


def test_touchstone_files_and_command_line(tmp_path: Path, capsys):
    pa, pb, pc = (tmp_path / n for n in ("a.s2p", "b.s2p", "c.s2p"))
    write_touchstone(pa, _two_port(F, _line(F)), port_names=["1", "2"])
    write_touchstone(pb, _two_port(F, _line(F) + 0.04), port_names=["1", "2"])
    write_touchstone(pc, _two_port(F, _line(F), z0=75.0), port_names=["1", "2"])
    c = compare_touchstone(pa, pb)
    assert c.score == pytest.approx(96.0, abs=0.05) and c.tier == "acceptable"
    assert c.rms is not None and c.rms[1, 0] == pytest.approx(0.04, abs=1e-6)
    assert c.rms[0, 0] == 0.0 and c.sps[0, 0] == 100.0
    assert (c.f_min_hz, c.f_max_hz) == (pytest.approx(0.1e9), pytest.approx(10e9))
    with pytest.raises(ValueError, match="reference impedances differ"):
        compare_touchstone(pa, pc)

    assert sim.main([str(pa), str(pb), "--fmax-ghz", "5"]) == 0
    out = capsys.readouterr().out
    assert "Band 0.1 to 5 GHz" in out and "Similarity 96.0" in out and "acceptable" in out
    assert "S21: SPS 96.0" in out and "RMS complex error 0.0400" in out
    assert sim.main([str(pa), str(pc)]) == 2
    assert sim.main([str(pa), str(tmp_path / "missing.s2p")]) == 2


def test_different_grids_give_no_rms():
    c = compare(F, _two_port(F, _line(F)).s, F[::3], _two_port(F[::3], _line(F[::3])).s)
    assert c.rms is None
    assert "RMS error not given" in sim.format_comparison(c)
