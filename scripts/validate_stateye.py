"""Regenerate the numbers of "Statistical eye, jitter and DFE" in
docs/validation.md.

    uv run python scripts/validate_stateye.py

Prints Markdown tables of the statistical eye (fysa/sim/stateye.py), the
jitter model (fysa/sim/jitter.py) and the receive DFE (fysa/sim/dfe.py)
against closed forms, peak distortion and a long bit-by-bit run. The same
cases are asserted in tests/test_stateye.py, tests/test_jitter.py,
tests/test_dfe.py and tests/test_channel_ber.py. Takes about a minute.
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fysa.project_file import ProjectFile  # noqa: E402
from fysa.sim.channel import simulate_channel  # noqa: E402
from fysa.sim.dfe import DfeSpec, adapt_dfe  # noqa: E402
from fysa.sim.eye import peak_distortion, prbs  # noqa: E402
from fysa.sim.jitter import (  # noqa: E402
    JitterSpec,
    dual_dirac_eye_closure,
    q_of_ber,
    tail_of_q,
    total_jitter,
)
from fysa.sim.settings import SimSettings  # noqa: E402
from fysa.sim.stateye import isi_density, statistical_eye  # noqa: E402
from tests.test_dfe import CURSORS, MAIN  # noqa: E402
from tests.test_sim_channel import pair_board  # noqa: E402
from tests.test_stateye import SPU, cursor_pulse, flat_pulse, rc_pulse  # noqa: E402


def table(head: list[str], rows: list[list[str]]) -> None:
    print("| " + " | ".join(head) + " |")
    print("|" + "---|" * len(head))
    for r in rows:
        print("| " + " | ".join(r) + " |")
    print()


def q_scale() -> None:
    print("### Q scale\n")
    table(["BER", "Q = sqrt2 erfcinv(2 BER)", "2 Q"],
          [[f"{b:g}", f"{q_of_ber(b):.4f}", f"{2 * q_of_ber(b):.3f}"]
           for b in (1e-6, 1e-9, 1e-12, 1e-15)])
    print(f"Q(1e-12) / Q(4e-12) - 1 = {q_of_ber(1e-12) / q_of_ber(4e-12) - 1:.4f}\n")


def noise() -> None:
    print("### ISI-free channel in Gaussian noise (levels +/- 0.5 V)\n")
    rows = []
    for sigma in (0.07, 0.08, 0.1, 0.15):
        eye = statistical_eye(flat_pulse(), SPU, noise_rms_v=sigma)
        v, ber = eye.bathtub_voltage()
        got, want = float(ber[len(v) // 2]), float(tail_of_q(0.5 / sigma))
        rows.append([f"{sigma * 1e3:g} mV", f"{want:.4e}", f"{got:.4e}",
                     f"{(got / want - 1) * 100:+.2f} %"])
    table(["Noise (rms)", "Qf(A / sigma)", "Statistical eye", "Difference"], rows)
    rows = []
    for ber in (1e-6, 1e-12, 1e-15):
        eye = statistical_eye(flat_pulse(), SPU, noise_rms_v=0.03, target_ber=ber)
        want = 2 * (0.5 - 0.03 * q_of_ber(2 * ber))
        rows.append([f"{ber:g}", f"{want * 1e3:.2f} mV", f"{eye.height_v * 1e3:.2f} mV",
                     f"{(eye.height_v - want) * 1e3:+.2f} mV"])
    table(["BER (30 mV noise)", "2 (A - sigma Q(2 BER))", "Eye height", "Difference"], rows)


def discrete() -> None:
    print("### Two-tap channel (main 1, post-cursor 0.25)\n")
    p = cursor_pulse({0: 1.0, 1: 0.25})
    v, m = isi_density(p, SPU, 3 * SPU + SPU // 2)
    dv = v[1] - v[0]
    table(["Value of a one", "Expected probability", "Probability within a bin of it"],
          [[f"{c:g} V", "0.5", f"{m[np.abs(v - c) <= dv].sum():.12f}"] for c in (0.375, 0.625)])
    print(f"bin {dv * 1e3:.3f} mV, mean {float((v * m).sum()):.6f} V\n")


def worst_case() -> None:
    print("### Low BER against peak distortion\n")
    rng = np.random.default_rng(7)
    cursors = {k: float(c) for k, c in zip(range(-3, 9), rng.uniform(-0.06, 0.06, 12),
                                           strict=True)}
    cursors[0] = 1.0
    rows = []
    for name, p in (("12 random cursors within +/- 0.06", cursor_pulse(cursors, n_ui=16,
                                                                      main_ui=4)),
                    ("RC channel, time constant 0.6 UI", rc_pulse(0.6))):
        pda = peak_distortion(p, SPU, v_high=0.5, v_low=-0.5).height_v
        eye = statistical_eye(p, SPU, target_ber=1e-15)
        dv = eye.v[1] - eye.v[0]
        rows.append([name, f"{pda * 1e3:.2f} mV", f"{eye.height_v * 1e3:.2f} mV",
                     f"{(eye.height_v - pda) / dv:+.2f} bins of {dv * 1e3:.2f} mV"])
    table(["Pulse", "Peak distortion", "Statistical eye at 1e-15", "Difference"], rows)


def bit_by_bit() -> None:
    print("### Against 1.2 million PRBS23 bits (RC channel 0.8 UI, 50 mV noise)\n")
    spu, sigma, n_bits = 16, 0.05, 1_200_000
    p = rc_pulse(0.8, spu, 30)
    eye = statistical_eye(p, spu, noise_rms_v=sigma)
    _t, bath = eye.bathtub_time()
    bits = prbs(23, n_bits=n_bits)
    a = np.where(bits != 0, 0.5, -0.5)
    centre = int(eye.sample_indices[np.argmin(np.abs(eye.t_ui))])
    rng = np.random.default_rng(1)
    rows = []
    for off in (-4, -2, 2, 3):
        idx = centre + off
        row = int(np.nonzero(eye.sample_indices == idx)[0][0])
        x = np.convolve(a, p[idx % spu::spu])[idx // spu: idx // spu + n_bits] \
            + rng.normal(0.0, sigma, n_bits)
        errors = int(np.count_nonzero((x > 0) != (bits != 0)))
        want = float(bath[row]) * n_bits
        rows.append([f"phase {off / spu:+.4f} UI, threshold 0", f"{bath[row]:.3e}",
                     f"{want:.0f}", str(errors), f"{(errors - want) / np.sqrt(want):+.1f}"])
    v, bv = eye.bathtub_voltage()
    x = np.convolve(a, p[centre % spu::spu])[centre // spu: centre // spu + n_bits] \
        + rng.normal(0.0, sigma, n_bits)
    for thr in (-0.12, 0.1, 0.14):
        j = int(np.argmin(np.abs(v - thr)))
        errors = int(np.count_nonzero((x > v[j]) != (bits != 0)))
        want = float(bv[j]) * n_bits
        rows.append([f"centre, threshold {v[j] * 1e3:+.0f} mV", f"{bv[j]:.3e}", f"{want:.0f}",
                     str(errors), f"{(errors - want) / np.sqrt(want):+.1f}"])
    table(["Sampling point", "Statistical BER", "Errors expected", "Errors counted",
           "Difference (standard deviations)"], rows)


def jitter() -> None:
    print("### Jitter on an ISI-free channel (128 samples a UI)\n")
    spu, rj, dj = 128, 0.02, 0.2
    eye = statistical_eye(flat_pulse(spu), spu, jitter=JitterSpec(rj, dj),
                          max_phases_per_ui=spu)
    b = eye.jitter_budget()
    table(["Quantity (RJ 0.02 UI rms, DJ 0.2 UI)", "Expected", "Statistical eye"], [
        ["Eye closure at 1e-12", f"{dual_dirac_eye_closure(rj, dj):.4f} UI "
         "(DJ + 2 Q(4 BER) RJ)", f"{1 - eye.width_ui:.4f} UI"],
        ["TJ = DJ + 2 Q(BER) RJ", f"{total_jitter(rj, dj):.4f} UI", f"{b.tj_ui:.4f} UI (fitted)"],
        ["Fitted RJ", f"{rj:g} UI", f"{b.rj_rms_ui:.5f} UI"],
        ["Fitted DJ", f"{dj:g} UI", f"{b.dj_pp_ui:.4f} UI"]])
    eye = statistical_eye(flat_pulse(spu), spu, jitter=JitterSpec(sj_pp_ui=0.3),
                          max_phases_per_ui=spu)
    print(f"Sinusoidal jitter 0.3 UI pk-pk alone: closure {1 - eye.width_ui:.4f} UI "
          f"(one sample is {1 / spu:.4f} UI)\n")


def dfe() -> None:
    print("### DFE on a known pulse\n")
    p = cursor_pulse(CURSORS)
    rows = []
    for name, spec in (("none", DfeSpec()), ("2 taps", DfeSpec(n_taps=2)),
                       ("3 taps, limit 0.25 of main", DfeSpec(n_taps=3, tap_limit=0.25))):
        d = adapt_dfe(p, SPU, spec, sample_index=MAIN)
        after = {k: float(d.pulse[MAIN + k * SPU]) for k in CURSORS}
        pda = peak_distortion(d.pulse, SPU, v_high=0.5, v_low=-0.5).height_v
        eye = statistical_eye(d.pulse, SPU, sample_index=MAIN)
        rows.append([name, ", ".join(f"{t:g}" for t in d.taps) or "-",
                     ", ".join(f"{after[k]:g}" for k in sorted(after)),
                     f"{pda:.3f} V", f"{eye.height_v:.3f} V"])
    print("Cursors -1 .. 4 before: " + ", ".join(f"{CURSORS[k]:g}" for k in sorted(CURSORS)) + "\n")
    table(["DFE", "Taps", "Cursors -1 .. 4 after", "Peak-distortion eye",
           "Statistical eye at 1e-12"], rows)


def channel() -> None:
    print("### A 200 mm pair at 10 Gb/s (tests/test_channel_ber.py)\n")
    board = pair_board(length=200.0).board()
    rows = []
    fast = SimSettings(data_rate_bps=10e9, tx_rise_s=30e-12)
    for name, s in (("no equaliser", fast), ("2-tap DFE", replace(fast, dfe_taps=2)),
                    ("2-tap DFE, RJ 0.01 UI, DJ 0.1 UI, 3 mV noise",
                     replace(fast, dfe_taps=2, rj_rms_ui=0.01, dj_pp_ui=0.1, rx_noise_v=3e-3))):
        r = simulate_channel(board, ProjectFile(), ["LNK_P", "LNK_N"], settings=s)
        assert r is not None and r.eye is not None and r.pda is not None
        assert r.stat_eye is not None and r.jitter is not None
        rows.append([name, f"{r.il_db_nyquist:.1f} dB", f"{r.eye.height_v * 1e3:.0f} mV",
                     f"{r.pda.height_v * 1e3:.0f} mV", f"{r.stat_eye.height_v * 1e3:.0f} mV",
                     f"{r.stat_eye.width_ui:.2f} UI", f"{r.jitter.tj_ui:.2f} UI"])
    table(["Receiver", "Loss at Nyquist", "PRBS7 eye (508 bits)", "Peak distortion",
           "Eye at BER 1e-12", "Width at 1e-12", "TJ at 1e-12"], rows)


if __name__ == "__main__":
    for part in (q_scale, noise, discrete, worst_case, bit_by_bit, jitter, dfe, channel):
        part()
