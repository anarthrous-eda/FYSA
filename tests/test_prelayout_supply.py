"""Power-aware IBIS in SI Lab: [Composite Current] and [ISSO PU] /
[ISSO PD] parsing, the supply rail block, and simultaneous switching noise
from the Accurate engine against closed forms and an independent
time-stepper (the synthetic models of :mod:`tests.prelayout_ibis`)."""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from fysa.prelayout.netlist import build
from fysa.prelayout.run import Case, run_case, simulate
from fysa.prelayout.topology import Topology

from . import prelayout_ibis as syn

VCC, R_ON = syn.VCC, syn.R_ON
#: The pattern's two edges (s): 0011 at 250 Mb/s starts high, falls at 0 and
#: rises two unit intervals later.
T_FALL, T_RISE = 0.0, 8e-9


@pytest.fixture(scope="module")
def synth(tmp_path_factory) -> Path:
    p = tmp_path_factory.mktemp("ibis") / "synth.ibs"
    syn.write(p)
    return p


def _topo(synth: Path, n: int = 1, model: str = "drv_pa", *, rail: bool = True,
          load_v: float = 0.0, quiet: int = 0, per_edge: int = 12, engine: str = "accurate",
          **rail_params) -> Topology:
    """*n* switching drivers (and *quiet* ones held low), each into 50 ohm
    to *load_v*, on one supply rail block ``VR1`` whose ground node is its
    own unless no ground-path value is given."""
    blocks, wires = [], []
    for i in range(n + quiet):
        params = {"source": "ibis", "ibis_file": str(synth), "ibis_model": model,
                  "package": "none", "rail": "VR1" if rail else ""}
        if i >= n:
            params["data"] = "quiet low"
        blocks.append({"id": f"U{i + 1}", "type": "driver", "params": params})
        term = {"mode": "vtt", "r_ohm": 50, "vtt_v": load_v} if load_v else \
            {"mode": "ground", "r_ohm": 50}
        blocks.append({"id": f"RT{i + 1}", "type": "termination", "params": term})
        wires.append([f"U{i + 1}.out", f"RT{i + 1}.a"])
    blocks.append({"id": "VR1", "type": "rail", "params": rail_params})
    if not any(k in rail_params for k in ("l_vss_nh", "r_vss_mohm")):
        blocks.append({"id": "GND", "type": "ground"})
        wires.append(["VR1.vss", "GND.g"])
    return Topology.from_dict({
        "name": "ssn", "settings": {
            "engine": engine, "samples_per_edge": per_edge,
            "stimulus": {"kind": "pattern", "pattern": "0011", "bit_rate_mbps": 250}},
        "blocks": blocks, "wires": wires})


def _run(topo: Topology, engine: str = "accurate"):
    cr = run_case(topo, Case("typ"), engine)
    assert cr.error is None, cr.error
    return cr


# --- parsing ---------------------------------------------------------------------------

def test_power_aware_keywords_are_read(synth, tmp_path, monkeypatch):
    from fysa.sim import ibis_index
    from fysa.sim.ibis import load_ibis
    f = load_ibis(synth)
    m = f.models["drv_pa"]
    assert m.power_aware and not f.models["drv"].power_aware
    assert len(m.rising) == 2 and len(m.falling) == 2
    for w in (*m.rising, *m.falling):
        # Time-correlated with the V-t table above it (BIRD95).
        assert w.composite is not None
        assert np.array_equal(w.composite.time, w.time)
    t, i = syn.composite_current(True, 50.0, 0.0)
    assert np.allclose(m.rising[0].composite.current("typ"), i, atol=1e-8)
    assert m.isso_pu is not None and m.isso_pd is not None
    assert float(np.interp(0.0, m.isso_pd.voltage, m.isso_pd.typ)) == pytest.approx(VCC / R_ON)
    assert f.models["drv_cc"].isso_pu is None and f.models["drv_cc"].power_aware
    pm = f.components["SYNTH"].pin_mapping
    assert pm["8"].pullup_ref == "PWRBUS" and pm["8"].gnd_clamp_ref == "GNDBUS"
    assert pm["9"].power_clamp_ref is None and pm["10"].pulldown_ref is None
    # The large-file index reads the same, and marks the power-aware models.
    monkeypatch.setattr(ibis_index, "SMALL_FILE_BYTES", 0)
    monkeypatch.setattr(ibis_index, "_libraries", {})
    lib = ibis_index.open_library(synth, cache_dir=tmp_path)
    assert lib.indexed
    assert lib.summaries["drv_pa"].power_aware and not lib.summaries["drv"].power_aware
    mi = lib.model("drv_pa")
    assert np.array_equal(mi.rising[1].composite.typ, m.rising[1].composite.typ)
    assert np.array_equal(mi.isso_pu.typ, m.isso_pu.typ)
    assert lib.components["SYNTH"].pin_mapping["8"].pulldown_ref == "GNDBUS"


def test_c_comp_split_is_read():
    from fysa.prelayout.buffer import make_buffer
    from fysa.sim.ibis import parse_ibis
    text = syn.text().replace("[Model]  drv_cc\nModel_type  Output\nPolarity  Non-Inverting\n"
                              "C_comp  1pF  1pF  1pF",
                              "[Model]  drv_cc\nModel_type  Output\nPolarity  Non-Inverting\n"
                              "C_comp_pullup  0.3pF  0.3pF  0.3pF\n"
                              "C_comp_pulldown  0.5pF  0.5pF  0.5pF\n"
                              "C_comp_power_clamp  0.1pF  0.1pF  0.1pF\n"
                              "C_comp_gnd_clamp  0.1pF  0.1pF  0.1pF")
    m = parse_ibis(text).models["drv_cc"]
    assert m.c_comp.typ == pytest.approx(1e-12)
    assert m.c_comp_pullup.typ == pytest.approx(0.3e-12)
    buf = make_buffer(m)
    assert buf.c_comp_up == pytest.approx(0.4e-12)


def test_extra_current_and_ksso_are_recovered(synth):
    """The crowbar pulse built into the [Composite Current] tables comes
    back as the edge's extra current, and the ISSO tables as Ksso."""
    buf = build(_topo(synth), "typ").devices[0].buffer
    for sw in (buf.rise, buf.fall):
        assert sw.ix is not None
        assert np.max(np.abs(sw.ix - syn.extra_current(sw.t))) < 0.05 * syn.IX_PEAK
        charge = float(np.sum(sw.ix) * (sw.t[1] - sw.t[0]))
        assert charge == pytest.approx(syn.IX_PEAK * syn.T_EDGE / 2, rel=0.01)
    for ks in (buf.ksso_pu, buf.ksso_pd):
        assert ks is not None
        assert np.allclose(ks[1], [syn.ksso(v) for v in ks[0]], atol=1e-6)
    plain = build(_topo(synth, model="drv"), "typ").devices[0].buffer
    assert not plain.has_composite and plain.ksso_pu is None


# --- backward compatibility -----------------------------------------------------------

@pytest.mark.parametrize("model", ["drv", "drv_pa"])
def test_zero_rail_impedance_is_the_ideal_run(synth, model):
    """A rail block with no impedance (its ground node wired to ground)
    gives the ideal-rail waveforms."""
    on = _run(_topo(synth, 2, model))
    off = _run(_topo(synth, 2, model, rail=False))
    for label in ("U1.die", "U2.out"):
        assert np.max(np.abs(on.probes[label].v - off.probes[label].v)) < 1e-6
    vdd = on.probes["VR1.vdd"].v
    assert np.max(np.abs(vdd - VCC)) < 1e-6
    assert on.rails[0].droop_v < 1e-6 and not off.rails


def test_zero_impedance_ground_node_settles_at_the_dc_level(synth):
    """With the ground node its own node (C_comp then ends on it) the rail
    path treats the pad kernels itself. Its settled levels are the exact DC
    ones, 1.8 * 50 / 90 V and 0; the ideal-rail path's are a little off
    (its kernels are cut off at Nyquist), and that offset is all the two
    runs differ by once the edge is over."""
    on = _run(_topo(synth, 1, "drv_pa", l_vss_nh=0.0))
    off = _run(_topo(synth, 1, "drv_pa", rail=False))
    high, low = VCC * 50.0 / 90.0, 0.0
    j_low = int(np.searchsorted(on.t, T_RISE - 0.5e-9))
    v_on, v_off = on.probes["U1.die"].v, off.probes["U1.die"].v
    assert v_on[-1] == pytest.approx(high, abs=2e-5) and v_on[j_low] == pytest.approx(low, abs=2e-5)
    assert abs(v_off[-1] - high) < 3e-3 and abs(v_off[j_low] - low) < 3e-3
    assert np.max(np.abs(v_on - v_off)) < 0.02 * VCC
    assert np.max(np.abs(on.probes["VR1.vss"].v)) < 1e-6


def test_model_without_power_aware_keywords_says_so(synth):
    cr = _run(_topo(synth, 1, "drv", l_vdd_nh=0.1))
    text = " ".join(cr.notes)
    assert "drv has no [Composite Current]" in text and "only its pad current" in text
    assert "under-estimated" in text and "no [ISSO PU] / [ISSO PD]" in text
    # The power-aware model on the same rail draws more: its crowbar pulse.
    pa = _run(_topo(synth, 1, "drv_pa", l_vdd_nh=0.1))
    assert not any("[Composite Current]" in n for n in pa.notes)
    assert pa.rails[0].droop_v > cr.rails[0].droop_v


def test_live_engine_keeps_ideal_rails(synth):
    live = _run(_topo(synth, 2, l_vdd_nh=1.0, engine="live"), "live")
    assert any("keep ideal rails" in n and "run Accurate" in n for n in live.notes)
    assert not live.rails
    assert np.ptp(live.probes["VR1.vdd"].v) < 1e-6


def test_topology_checks_and_rename(synth):
    t = _topo(synth, 1)
    assert t.problems() == []
    t.block("U1").params["rail"] = "VR9"
    assert any("no supply rail block called VR9" in p for p in t.problems())
    t.block("U1").params["rail"] = "VR1"
    t.rename_block("VR1", "VDDQ")
    assert t.block("U1").p("rail") == "VDDQ" and t.problems() == []
    again = Topology.from_dict(t.to_dict())
    assert again.block("VDDQ").type == "rail"
    assert [p for p, _ in again.block("VDDQ").pins()] == ["vdd", "vss"]


# --- SSN against closed forms -----------------------------------------------------------

def _window(t: np.ndarray, t_edge: float) -> np.ndarray:
    return (t > t_edge - 0.2e-9) & (t < t_edge + 1.9e-9)


@pytest.mark.parametrize("l_nh", [0.02, 0.1])
def test_supply_droop_is_n_l_didt_of_the_composite_current(synth, l_nh):
    """N identical drivers into the fixture's own load (50 ohm to ground)
    through a shared rail inductance L: while the droop is small beside the
    supply, each draws its [Composite Current] table, so the power node
    sits ``N L dIcc/dt`` below the supply, and the volt-seconds lost are
    ``N L`` times the table's rise."""
    tt, icc = syn.composite_current(True, 50.0, 0.0)
    droops = []
    for n in (1, 2, 4):
        cr = _run(_topo(synth, n, "drv_cc", l_vdd_nh=l_nh))
        t, dt = cr.t, float(cr.t[1])
        vdd = cr.probes["VR1.vdd"].v
        # The engine steps a rail inductance by backward Euler: a backward difference.
        i = np.interp(t - T_RISE, tt, icc)
        expect = n * l_nh * 1e-9 * np.diff(i, prepend=i[0]) / dt
        sel = _window(t, T_RISE)
        droop = float(np.max(VCC - vdd[sel]))
        assert droop == pytest.approx(float(np.max(expect[sel])), rel=0.03)
        assert np.max(np.abs((VCC - vdd) - expect)[sel]) < 0.06 * droop
        flux = float(np.sum(VCC - vdd[sel]) * dt)
        assert flux == pytest.approx(n * l_nh * 1e-9 * (icc[-1] - icc[0]), rel=2e-3)
        assert cr.rails[0].droop_v >= droop - 1e-9
        droops.append(droop)
    assert droops[1] / droops[0] == pytest.approx(2.0, rel=0.02)
    assert droops[2] / droops[0] == pytest.approx(4.0, rel=0.03)


def test_isso_scales_the_drive_by_the_table(synth):
    """With the supply 0.3 V low, [ISSO PU] gives Ksso = 1 - 0.5 * 0.3 / 1.8;
    the high level into 50 ohm is that of a pull-up of R_on / Ksso."""
    v_rail = VCC - 0.3
    for model, k in (("drv_pa", syn.ksso(0.3)), ("drv_cc", 1.0)):
        cr = _run(_topo(synth, 1, model, voltage_v=v_rail))
        high = float(cr.probes["U1.die"].v[-1])
        assert high == pytest.approx(v_rail * (k / R_ON) / (k / R_ON + 1 / 50.0), abs=2e-5)
    assert syn.ksso(0.3) == pytest.approx(0.91667, abs=1e-5)


def test_isso_on_a_risen_ground(synth):
    """A low output sinking current through a resistive ground path: the
    ground node rises by I R, and [ISSO PD] weakens the pull-down by Ksso
    of that rise. The level solves I = Ksso(Vss) (V - Vss) / R_on."""
    r_gnd = 5.0
    out = {}
    for model, isso in (("drv_pa", True), ("drv_cc", False)):
        cr = _run(_topo(synth, 1, model, load_v=VCC, r_vss_mohm=r_gnd * 1e3))
        j = int(np.searchsorted(cr.t, T_RISE - 0.5e-9))        # settled low
        v, vss = float(cr.probes["U1.die"].v[j]), float(cr.probes["VR1.vss"].v[j])
        cur = 0.02
        for _ in range(200):
            k = syn.ksso(cur * r_gnd) if isso else 1.0
            cur = VCC / (50.0 + r_gnd + R_ON / k)
        assert vss == pytest.approx(cur * r_gnd, abs=5e-5)
        assert v == pytest.approx(VCC - cur * 50.0, abs=5e-5)
        out[model] = cur
    assert out["drv_pa"] < out["drv_cc"]


def test_supply_charge_is_load_charge_plus_crowbar_charge(synth):
    """Over a rising edge the charge drawn from the supply (the current in
    the rail's series resistance) equals what reaches the load and C_comp,
    what the pull-down still passes to ground while it turns off, and the
    crowbar charge built into the model, IX_PEAK * T_EDGE / 2."""
    r_rail = 0.01
    topo = _topo(synth, 1, "drv_cc", r_vdd_mohm=r_rail * 1e3, per_edge=40)
    cr = _run(topo)
    buf = build(topo, "typ").devices[0].buffer
    t, dt = cr.t, float(cr.t[1])
    sel = _window(t, T_RISE)
    vdd, vp = cr.probes["VR1.vdd"].v, cr.probes["U1.die"].v
    q_supply = float(np.sum((VCC - vdd)[sel]) * dt / r_rail)
    q_load = float(np.sum(vp[sel]) * dt / 50.0)
    q_comp = syn.C_COMP * float(vp[sel][-1] - vp[sel][0])
    kd = np.where(t >= T_RISE, buf.rise.at(t - T_RISE)[1], 1.0)
    q_pulldown = float(np.sum((kd * vp)[sel]) * dt / R_ON)
    q_crowbar = syn.IX_PEAK * syn.T_EDGE / 2
    assert q_crowbar == pytest.approx(1e-12)
    assert q_supply == pytest.approx(q_load + q_comp + q_pulldown + q_crowbar, rel=5e-3)
    # Without the table exactly that charge is missing from the supply current.
    plain = _run(_topo(synth, 1, "drv", r_vdd_mohm=r_rail * 1e3, per_edge=40))
    q_plain = float(np.sum((VCC - plain.probes["VR1.vdd"].v)[sel]) * dt / r_rail)
    assert q_supply - q_plain == pytest.approx(q_crowbar, rel=0.02)


# --- SSN against an independent time-stepper -------------------------------------------

def _reference(t_out: np.ndarray, buf, n: int, l_vdd: float, l_vss: float, load_v: float,
               n_quiet: int = 0, sub: int = 50) -> np.ndarray:
    """``(len(t), 4)``: power node, ground node, a switching pad and a quiet
    low pad of the synthetic power-aware driver, by implicit Euler on its
    circuit equations (resistive transistors of R_ON / K, C_comp to the
    ground node, the crowbar current, linear Ksso) - nothing of FYSA's
    engine but the buffer's switching coefficients."""
    h = float(t_out[1] - t_out[0]) / sub
    edges = [(T_FALL, False), (T_RISE, True)]

    def state(t: float) -> tuple[float, float, float]:
        sw, te = buf.rise, None
        for when, rising in edges:
            if t >= when:
                sw, te = (buf.rise if rising else buf.fall), when
        if te is None:
            return 1.0, 0.0, 0.0
        ku, kd = sw.at(np.array([t - te]))
        return float(ku[0]), float(kd[0]), float(sw.extra(np.array([t - te]))[0])

    c = syn.C_COMP / h
    g_l = 1 / 50.0
    vdd, vss = VCC, 0.0
    vp = (VCC / R_ON + load_v * g_l) / (1 / R_ON + g_l)
    vq = load_v * g_l / (1 / R_ON + g_l)
    i_up = n * (VCC - vp) / R_ON
    i_dn = n_quiet * vq / R_ON
    out = np.zeros((len(t_out), 4))
    t = 0.0
    for j in range(len(t_out)):
        out[j] = (vdd, vss, vp, vq)
        for _ in range(sub):
            t += h
            ku, kd, ix = state(t)
            # Ksso from the last sub-step's rails (they move little in h).
            gu = ku * syn.ksso(VCC - vdd) / R_ON
            gd = kd * syn.ksso(vss) / R_ON
            gq = syn.ksso(vss) / R_ON
            # Unknowns: vdd, vss, vp, vq.
            a = np.zeros((4, 4))
            b = np.zeros(4)
            # L d(I_up)/dt = VCC - vdd, I_up = n (gu (vdd - vp) + ix)
            a[0] = [1 + l_vdd * n * gu / h, 0, -l_vdd * n * gu / h, 0]
            b[0] = VCC + l_vdd * (i_up - n * ix) / h
            # L d(I_dn)/dt = vss, I_dn = n (gd (vp - vss) + ix + C d(vp - vss)/dt)
            #                         + nq (gq (vq - vss) + C d(vq - vss)/dt)
            k_p, k_q = n * (gd + c), n_quiet * (gq + c)
            a[1] = [0, 1 + l_vss * (k_p + k_q) / h, -l_vss * k_p / h, -l_vss * k_q / h]
            hist = n * (ix - c * (vp - vss)) - n_quiet * c * (vq - vss)
            b[1] = l_vss * (hist - i_dn) / h
            # Pads: C d(v - vss)/dt = pull-up - pull-down - load
            a[2] = [-gu, -c - gd, c + gu + gd + g_l, 0]
            b[2] = c * (vp - vss) + load_v * g_l
            a[3] = [0, -c - gq, 0, c + gq + g_l]
            b[3] = c * (vq - vss) + load_v * g_l
            vp0, vq0, vss0 = vp, vq, vss
            vdd, vss, vp, vq = np.linalg.solve(a, b)
            i_up = n * (gu * (vdd - vp) + ix)
            i_dn = n * (gd * (vp - vss) + ix + c * ((vp - vss) - (vp0 - vss0))) \
                + n_quiet * (gq * (vq - vss) + c * ((vq - vss) - (vq0 - vss0)))
    return out


@pytest.mark.parametrize("load_v", [0.0, VCC])
def test_rail_noise_matches_an_independent_time_stepper(synth, load_v):
    """Four switching drivers and one quiet low output on 1 nH in each rail
    path: supply droop, ground bounce, the switching pads and the noise on
    the quiet output against implicit Euler on the same circuit."""
    topo = _topo(synth, 4, "drv_pa", load_v=load_v, quiet=1, per_edge=40,
                 l_vdd_nh=1.0, l_vss_nh=1.0)
    cr = _run(topo)
    buf = build(topo, "typ").devices[0].buffer
    ref = _reference(cr.t, buf, 4, 1e-9, 1e-9, load_v, n_quiet=1)
    got = np.stack([cr.probes[p].v for p in ("VR1.vdd", "VR1.vss", "U1.die", "U5.die")], axis=1)
    swing = np.ptp(ref, axis=0)
    assert swing[0] > 0.2 and swing[1] > 0.02          # real supply and ground noise
    err = np.abs(got - ref)
    # RMS within 1 % of each waveform's swing; the worst sample (at the
    # instant a transistor shuts off) within 8 %.
    assert np.all(np.sqrt(np.mean(err ** 2, axis=0)) < 0.01 * swing)
    assert np.all(np.max(err, axis=0) < 0.08 * swing)
    m = cr.rails[0]
    assert m.droop_v == pytest.approx(VCC - ref[:, 0].min(), rel=0.03)
    assert m.bounce_v == pytest.approx(ref[:, 1].max(), rel=0.03)
    assert m.quiet_noise_v["U5"] == pytest.approx(np.ptp(ref[:, 3]), rel=0.05)


# --- results, CLI, report ---------------------------------------------------------------

def _ssn(synth: Path, **rail) -> Topology:
    return _topo(synth, 4, "drv_pa", quiet=1, l_vdd_nh=1.0, l_vss_nh=1.0, **rail)


def test_rail_results_and_limit(synth):
    res = simulate(_ssn(synth, limit_mv=100.0))
    cr = res.cases[0]
    m = cr.rails[0]
    assert m.block == "VR1" and m.passed is False and cr.passed is False
    assert m.droop_v > 0.1 and m.bounce_v > 0.01
    # The quiet low output shares the ground node and shows its bounce.
    assert 0.3 * m.bounce_v < m.quiet_noise_v["U5"] < 1.5 * (m.bounce_v + m.undershoot_v)
    # Rail noise slows the switching outputs: later than with ideal rails.
    assert set(m.edge_delay_s) == {"U1", "U2", "U3", "U4"}
    mean, worst = m.edge_delay_s["U1"]
    assert 1e-12 < mean < 200e-12 and worst >= mean
    row = next(r for r in res.rows() if r["Receiver"] == "VR1 (supply rail)")
    assert row["Result"] == "FAIL" and row["Rail limit mV"] == "100"
    assert float(row["Supply droop mV"]) == pytest.approx(m.droop_v * 1e3, abs=0.06)
    assert "Supply droop mV" in res.to_csv()
    assert any("exceeds the 100 mV limit" in n for n in res.notes)
    ok = simulate(_ssn(synth, limit_mv=900.0, compare_ideal=False)).cases[0]
    assert ok.rails[0].passed is True and ok.passed is True and not ok.rails[0].edge_delay_s
    none = simulate(_ssn(synth)).cases[0]
    assert none.rails[0].passed is None


def test_decoupling_reduces_the_noise(synth):
    bare = _run(_ssn(synth)).rails[0]
    decap = _run(_ssn(synth, c_decap_nf=1.0)).rails[0]
    assert decap.droop_v < 0.5 * bare.droop_v and decap.bounce_v < bare.bounce_v


def _board(synth: Path, window_ns: float) -> Topology:
    """A fuller circuit on one rail: three switching and one quiet driver
    through their packages into lines and receivers, a current-mode
    differential driver, a disabled driver, and a small decoupling
    capacitor that resonates with the supply inductance."""
    def drv(model: str, **kw) -> dict:
        return {"source": "ibis", "ibis_file": str(synth), "ibis_model": model,
                "package": "ibis", "rail": "VR1", **kw}
    blocks = [{"id": "VR1", "type": "rail", "params": {
        "l_vdd_nh": 1.0, "l_vss_nh": 1.0, "r_vdd_mohm": 20, "r_vss_mohm": 20,
        "c_decap_nf": 0.2, "compare_ideal": False}}]
    wires = []
    for i in range(4):
        blocks += [
            {"id": f"U{i}", "type": "driver",
             "params": drv("drv_pa", data="main" if i < 3 else "quiet low")},
            {"id": f"T{i}", "type": "tline",
             "params": {"z0_ohm": 50, "length_mm": 80, "loss_db_per_mm": 0.005}},
            {"id": f"R{i}", "type": "receiver", "params": {
                "source": "ibis", "ibis_file": str(synth), "ibis_model": "rcv",
                "package": "none"}}]
        wires += [[f"U{i}.out", f"T{i}.a"], [f"T{i}.b", f"R{i}.in"]]
    blocks += [{"id": "UD", "type": "driver", "params": drv("lvds_out", diff=True, ami="off")},
               {"id": "TD", "type": "tline", "params": {"diff": True, "length_mm": 50}},
               {"id": "RD", "type": "receiver", "params": {"diff": True}},
               {"id": "UX", "type": "driver", "params": drv("drv_pa", enabled=False)},
               {"id": "RX", "type": "termination", "params": {}}]
    wires += [["UD.out", "TD.a"], ["TD.b", "RD.in"], ["UX.out", "RX.a"]]
    return Topology.from_dict({
        "name": "board", "settings": {"engine": "accurate",
                                      "stimulus": {"kind": "step", "window_ns": window_ns}},
        "blocks": blocks, "wires": wires})


@pytest.mark.parametrize("corner", ["typ", "max"])
def test_many_buffers_with_lines_and_decoupling_step_stably(synth, corner):
    """High-impedance buffers (a current-mode pair, a disabled driver) on
    the rail, packages, lines and a ringing decoupling capacitor: the rail
    noise stays that of the circuit (this once grew without bound at the
    time step's rate), and does not depend on the simulated time."""
    short = run_case(_board(synth, 20), Case(corner), "accurate")
    long = run_case(_board(synth, 60), Case(corner), "accurate")
    assert short.error is None and long.error is None
    a, b = short.rails[0], long.rails[0]
    assert 0.05 < a.droop_v < 0.2 and 0.05 < a.bounce_v < 0.2
    assert a.droop_v == pytest.approx(b.droop_v, rel=0.05)
    assert a.bounce_v == pytest.approx(b.bounce_v, rel=0.05)


def test_pdn_touchstone_is_the_same_series_impedance(synth, tmp_path):
    """A Touchstone PDN whose port is R + jwL gives the rail an R-L path."""
    r, l_h = 0.02, 0.5e-9
    f = np.linspace(0.0, 40e9, 801)
    z = r + 2j * np.pi * f * l_h
    lines = ["! Port[1] = U1", "# Hz Z RI R 1"]
    lines += [f"{fi:.6e} {zi.real:.9e} {zi.imag:.9e}" for fi, zi in zip(f, z, strict=True)]
    (tmp_path / "rail.s1p").write_text("\n".join(lines) + "\n")
    a = _run(_topo(synth, 2, "drv_pa", pdn_file=str(tmp_path / "rail.s1p")))
    b = _run(_topo(synth, 2, "drv_pa", r_vdd_mohm=r * 1e3, l_vdd_nh=l_h * 1e9))
    assert b.rails[0].droop_v > 0.05
    assert np.max(np.abs(a.probes["VR1.vdd"].v - b.probes["VR1.vdd"].v)) < 0.02 * b.rails[0].droop_v
    bad = _topo(synth, 1, pdn_file=str(tmp_path / "rail.s1p"), pdn_port=2)
    assert "no port 2" in (run_case(bad, Case("typ"), "accurate").error or "")


def test_pdn_components_reported_and_matched_without_dropping_user_input(synth, tmp_path):
    from fysa.prelayout.report import write_html
    from .test_pdn import port_model_export
    path = port_model_export(tmp_path)
    topo = _topo(synth, pdn_file=str(path), r_vdd_mohm=2., l_vdd_nh=0.45, c_decap_nf=200.)
    result = simulate(topo)
    case = result.cases[0]
    assert case.error is None
    note = case.pdn_summaries["VR1"]
    assert "IC die" in note and "Possible double counting" in note
    assert "Power path R, Power path L, Decoupling C" in note
    assert "Die C 200 nF" in note
    assert build(topo, "typ").rails[0].c_decap_f == pytest.approx(200e-9)
    html = write_html(topo, result, tmp_path / "supply.html").read_text(encoding="utf-8")
    assert "Possible double counting" in html and "IC die" in html
    topo.block("VR1").params["pdn_port"] = 2
    note = build(topo, "typ").pdn_summaries["VR1"]
    assert "PCB plane" in note and "double counting" not in note


def test_pdn_extra_components_and_board_only(synth, tmp_path):
    from .test_pdn import port_model_export
    topo = _topo(synth, pdn_file=str(port_model_export(tmp_path)), l_vdd_nh=0.2,
                 r_vdd_mohm=1., c_decap_nf=10., l_vss_nh=0.35)
    note = build(topo, "typ").pdn_summaries["VR1"]
    assert "joint" in note and "double counting" not in note
    topo.block("VR1").params.update(l_vdd_nh=0.35, c_decap_nf=200.)
    assert "Power path L" in build(topo, "typ").pdn_summaries["VR1"]
    port_model_export(tmp_path, board_only=True)
    note = build(topo, "typ").pdn_summaries["VR1"]
    assert "board only" in note and "double counting" not in note
    topo.block("VR1").params["l_vdd_nh"] = 0.1
    assert "Power path L" in build(topo, "typ").pdn_summaries["VR1"]


def test_transient_pdn_model_notes(synth, tmp_path):
    from fysa.prelayout.transient import Stimulus, simulate_transient
    from .test_pdn import port_model_export
    topo = _topo(synth, pdn_file=str(port_model_export(tmp_path)), l_vdd_nh=0.35)
    result = simulate_transient(topo, Stimulus(), duration_s=3e-9, dt_s=4e-12)
    assert any("IC die" in n and "Possible double counting" in n for n in result.notes)


def test_cli_and_report(synth, tmp_path, capsys):
    from fysa.prelayout import cli
    from fysa.prelayout.report import write_html
    topo = _ssn(synth, limit_mv=100.0)
    path = topo.save(tmp_path / "ssn.whatif")
    import argparse
    p = argparse.ArgumentParser()
    cli.add_parser(p.add_subparsers(dest="command"))
    code = cli.run(p.parse_args(["whatif", "run", str(path), "--csv",
                                 str(tmp_path / "out.csv")]))
    out = capsys.readouterr().out
    assert code == 1
    assert "VR1 (supply rail)" in out and "supply droop" in out and "ground bounce" in out
    assert "limit 100 mV: FAIL" in out and "quiet outputs p-p mV: U5" in out
    assert "Rail noise mV" in (tmp_path / "out.csv").read_text()
    res = simulate(topo)
    html = write_html(topo, res, tmp_path / "r.html").read_text(encoding="utf-8")
    assert "Supply rails" in html and "VR1 (supply rail)" in html and "Supply rail" in html


def test_rail_block_in_the_editor(synth, tmp_path_factory):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                      str(tmp_path_factory.mktemp("qsettings")))
    _app = QApplication.instance() or QApplication([])
    from fysa.viewer.prelayout.schematic import symbol_pixmap
    from fysa.viewer.prelayout.window import open_whatif_window
    assert not symbol_pixmap("rail", 34).isNull()
    path = _ssn(synth).save(tmp_path_factory.mktemp("w") / "ssn.whatif")
    w = open_whatif_window(path)
    try:
        assert w.wait_idle(60000)
        assert w.topo.block("VR1").type == "rail"
        assert "VR1" in w.scene.blocks
        # Its properties show in the inspector like any block's.
        w.scene.select_block("VR1")
        assert w.inspector.block_id == "VR1"
        assert {"l_vdd_nh", "l_vss_nh", "c_decap_nf", "limit_mv"} <= set(w.inspector._edits)
        w.scene.select_block("U1")
        assert "rail" in w.inspector._edits
        # Editable through the generic property path, with undo.
        w._on_param("VR1", "l_vdd_nh", 2.5)
        assert w.wait_idle(60000)
        assert w.topo.block("VR1").p("l_vdd_nh") == 2.5
        w.undo.undo()
        assert w.topo.block("VR1").p("l_vdd_nh") == 1.0
        from .test_pdn import port_model_export
        w._on_param("VR1", "pdn_file", str(port_model_export(path.parent)))
        w._on_param("VR1", "l_vdd_nh", 0.35)
        w.run()
        assert w.wait_idle(60000)
        w.scene.select_block("VR1")
        assert "IC die" in w.inspector.summary.text()
        assert "Possible double counting" in w.inspector.summary.text()
        w._on_param("U1", "rail", "")
        assert w.wait_idle(60000)
        assert w.topo.block("U1").p("rail") == ""
        n = len(w.topo.blocks)
        w._on_add("rail", 0.0, 400.0)
        assert len(w.topo.blocks) == n + 1 and w.topo.blocks[-1].id.startswith("VR")
    finally:
        w.setWindowModified(False)
        w.undo.setClean()
        w.close()


@pytest.mark.skipif(not os.environ.get("FYSA_POWER_AWARE_IBIS"),
                    reason="set FYSA_POWER_AWARE_IBIS to 'FILE.ibs:MODEL' of a vendor's "
                           "IBIS 5.0+ model with [Composite Current] (not redistributable)")
def test_vendor_power_aware_model():
    """A real power-aware model on 1 nH rails: it parses, the extra current
    is finite, and four drivers make more rail noise than one."""
    spec = os.environ["FYSA_POWER_AWARE_IBIS"]
    file, _, model = spec.rpartition(":")
    buf = build(_topo(Path(file), 1, model), "typ").devices[0].buffer
    assert buf.has_composite
    for sw in (buf.rise, buf.fall):
        assert sw is not None and sw.ix is not None and np.all(np.isfinite(sw.ix))
    one = _run(_topo(Path(file), 1, model, l_vdd_nh=1.0, l_vss_nh=1.0)).rails[0]
    four = _run(_topo(Path(file), 4, model, l_vdd_nh=1.0, l_vss_nh=1.0)).rails[0]
    assert four.worst_v > one.worst_v > 0
