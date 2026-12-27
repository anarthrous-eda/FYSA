"""Regenerate the power-aware IBIS numbers in docs/validation.md.

    uv run python scripts/validate_whatif_supply.py

Runs the What-if Accurate engine on the synthetic power-aware IBIS models
of tests/prelayout_ibis.py (known answers) and prints a Markdown table:
supply droop against N L dI/dt of the [Composite Current] table, the ISSO
levels against their closed forms, the charge balance of an edge, and
supply droop / ground bounce against an independent implicit-Euler
time-stepper. The same cases are asserted in tests/test_prelayout_supply.py.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fysa.prelayout.netlist import build  # noqa: E402
from tests import prelayout_ibis as syn  # noqa: E402
from tests.test_prelayout_supply import (  # noqa: E402
    R_ON,
    T_RISE,
    VCC,
    _reference,
    _run,
    _topo,
    _window,
)


def main() -> None:
    ibs = Path(tempfile.mkdtemp()) / "synth.ibs"
    syn.write(ibs)
    rows = []
    buf = build(_topo(ibs), "typ").devices[0].buffer
    rise, fall = buf.rise, buf.fall
    assert rise is not None and fall is not None
    assert rise.ix is not None and fall.ix is not None
    err = max(float(np.max(np.abs(ix - syn.extra_current(sw.t))))
              for sw, ix in ((rise, rise.ix), (fall, fall.ix)))
    q = float(np.sum(rise.ix) * (rise.t[1] - rise.t[0]))
    rows.append(("Extra current from the [Composite Current] tables",
                 f"the {syn.IX_PEAK * 1e3:g} mA sin^2 crowbar pulse built in, charge "
                 f"{syn.IX_PEAK * syn.T_EDGE / 2 * 1e12:g} pC",
                 f"within {err * 1e3:.2f} mA; charge {q * 1e12:.3f} pC"))
    tt, icc = syn.composite_current(True, 50.0, 0.0)
    for l_nh in (0.02, 0.1):
        got, want, flux = [], [], []
        for n in (1, 2, 4):
            cr = _run(_topo(ibs, n, "drv_cc", l_vdd_nh=l_nh))
            t, dt = cr.t, float(cr.t[1])
            i = np.interp(t - T_RISE, tt, icc)
            expect = n * l_nh * 1e-9 * np.diff(i, prepend=i[0]) / dt
            sel = _window(t, T_RISE)
            vdd = cr.probes["VR1.vdd"].v
            got.append(float(np.max(VCC - vdd[sel])) * 1e3)
            want.append(float(np.max(expect[sel])) * 1e3)
            flux.append(float(np.sum(VCC - vdd[sel]) * dt) / (n * l_nh * 1e-9 * (icc[-1] - icc[0])))
        rows.append((f"Supply droop, N = 1, 2, 4 drivers through {l_nh:g} nH, each into 50 ohm",
                     "N L dIcc/dt of the table: " + ", ".join(f"{w:.2f}" for w in want) + " mV",
                     ", ".join(f"{g:.2f}" for g in got) + " mV; volt-seconds / (N L dI) = "
                     + ", ".join(f"{f:.4f}" for f in flux)))
    v_rail = VCC - 0.3
    for model, k in (("drv_pa", syn.ksso(0.3)), ("drv_cc", 1.0)):
        cr = _run(_topo(ibs, 1, model, voltage_v=v_rail))
        want = v_rail * (k / R_ON) / (k / R_ON + 1 / 50.0)
        rows.append((f"High level into 50 ohm, supply 0.3 V low, {model} "
                     f"({'with' if k < 1 else 'no'} [ISSO PU])",
                     f"Ksso = {k:.5f}: {want:.5f} V",
                     f"{float(cr.probes['U1.die'].v[-1]):.5f} V"))
    r_rail = 0.01
    topo = _topo(ibs, 1, "drv_cc", r_vdd_mohm=r_rail * 1e3, per_edge=40)
    cr = _run(topo)
    b = build(topo, "typ").devices[0].buffer
    t, dt = cr.t, float(cr.t[1])
    sel = _window(t, T_RISE)
    vdd, vp = cr.probes["VR1.vdd"].v, cr.probes["U1.die"].v
    q_supply = float(np.sum((VCC - vdd)[sel]) * dt / r_rail)
    q_load = float(np.sum(vp[sel]) * dt / 50.0)
    q_comp = syn.C_COMP * float(vp[sel][-1] - vp[sel][0])
    assert b.rise is not None
    kd = np.where(t >= T_RISE, b.rise.at(t - T_RISE)[1], 1.0)
    q_pd = float(np.sum((kd * vp)[sel]) * dt / R_ON)
    plain = _run(_topo(ibs, 1, "drv", r_vdd_mohm=r_rail * 1e3, per_edge=40))
    q_plain = float(np.sum((VCC - plain.probes["VR1.vdd"].v)[sel]) * dt / r_rail)
    rows.append(("Charge from the supply over a rising edge (2.1 ns window)",
                 f"load {q_load * 1e12:.3f} + C_comp {q_comp * 1e12:.3f} + pull-down "
                 f"{q_pd * 1e12:.3f} + crowbar 1.000 = "
                 f"{(q_load + q_comp + q_pd) * 1e12 + 1:.3f} pC",
                 f"{q_supply * 1e12:.3f} pC; less the same run without the table "
                 f"({q_plain * 1e12:.3f} pC): {(q_supply - q_plain) * 1e12:.3f} pC"))
    for load_v in (0.0, VCC):
        topo = _topo(ibs, 4, "drv_pa", load_v=load_v, quiet=1, per_edge=40,
                     l_vdd_nh=1.0, l_vss_nh=1.0)
        cr = _run(topo)
        b = build(topo, "typ").devices[0].buffer
        ref = _reference(cr.t, b, 4, 1e-9, 1e-9, load_v, n_quiet=1)
        got = np.stack([cr.probes[p].v for p in ("VR1.vdd", "VR1.vss", "U1.die", "U5.die")],
                       axis=1)
        swing = np.ptp(ref, axis=0)
        e = np.abs(got - ref)
        m = cr.rails[0]
        rows.append((f"4 switching + 1 quiet low driver, 1 nH in each rail path, loads to "
                     f"{load_v:g} V, against implicit Euler",
                     f"droop {(VCC - ref[:, 0].min()) * 1e3:.1f} mV, bounce "
                     f"{ref[:, 1].max() * 1e3:.1f} mV, quiet output {np.ptp(ref[:, 3]) * 1e3:.1f} "
                     "mV p-p",
                     f"droop {m.droop_v * 1e3:.1f} mV, bounce {m.bounce_v * 1e3:.1f} mV, quiet "
                     f"output {m.quiet_noise_v['U5'] * 1e3:.1f} mV p-p; RMS error "
                     f"{np.max(np.sqrt(np.mean(e ** 2, axis=0)) / swing) * 100:.2f} % of each "
                     f"waveform's swing at worst, largest sample "
                     f"{np.max(e.max(axis=0) / swing) * 100:.1f} %; switching edges "
                     f"{m.edge_delay_s['U1'][0] * 1e12:.1f} ps later than with ideal rails"))
    print("| Check | Expected | Result |\n|---|---|---|")
    for r in rows:
        print("| " + " | ".join(r) + " |")


if __name__ == "__main__":
    main()
