"""End-to-end electrical checks for the shared supply model."""
from __future__ import annotations

import numpy as np
import pytest

from fysa.prelayout.dc import operating_point
from fysa.prelayout.multiport import PdnResult, diagnostics, parse_terminations, terminated
from fysa.prelayout.netlist import build
from fysa.prelayout.run import Case, run_case
from fysa.prelayout.topology import Topology
from fysa.prelayout.transient import Stimulus, simulate_transient
from fysa.sim.circuit import GROUND
from tests import prelayout_ibis as syn
from tests.test_prelayout_supply import _topo


def _file(tmp_path, z, freqs=(0., 1e8, 2e10)):
    """A deliberately asymmetric matrix can catch swapped Touchstone columns."""
    n = np.shape(z)[-1]
    path = tmp_path / f"test.s{n}p"
    rows = [f"! Port[{i+1}] = U{i+1}" for i in range(n)] + ["# Hz Z RI R 1"]
    for f, matrix in zip(freqs, np.broadcast_to(z, (len(freqs), n, n)), strict=True):
        data = (matrix.T if n == 2 else matrix).ravel()
        rows.append(f"{f} " + " ".join(f"{v.real:.14g} {v.imag:.14g}" for v in data))
    path.write_text("\n".join(rows) + "\n")
    return path


def _circuit(path, ports=(1, 2), **params):
    topo = Topology.from_dict({"blocks": [], "wires": []})
    topo.add_block("ground", block_id="G")
    for i in reversed(ports):  # resolves by assignment, not schematic order
        topo.add_block("rail", params={"pdn_group": "PDN", "pdn_port": i}, block_id=f"V{i}")
        topo.wires.append((f"V{i}.vss", "G.g"))
    topo.add_block("pdn", params={"pdn_file": str(path), "voltage_v": 1.8, **params},
                   block_id="PDN")
    return topo


def _ports(net):
    return [(net.probes[f"{r}.vdd"][0], GROUND) for r in net.pdns["PDN"].rails]


@pytest.mark.parametrize("z", [np.array([[.03, .003], [.009, .02]]), np.full((2, 2), .01),
                               np.diag([.03, .02]), np.zeros((2, 2))])
def test_all_complex_entries_and_dc_bias(tmp_path, z):
    f = np.array([0., 1., 1e8, 2e10])
    m = z * (1 + 1j * f[:, None, None] * 1e-10)
    m[1] += .01j * z  # A measured 1 Hz sample must keep its reactance.
    net = build(_circuit(_file(tmp_path, m, f)))
    assert net.pdns["PDN"].rails == ["V1", "V2"]
    assert net.pdns["PDN"].quiet == [True, True]
    got = net.circuit.port_impedance(f, _ports(net))
    np.testing.assert_allclose(got, m, atol=2e-12)
    # Simultaneous loads with a relative phase, including the mixed terms.
    injections = np.array([.09, -.04j])
    for k, (nd, gnd) in enumerate(_ports(net)):
        net.circuit.add_isource(f"draw{k}", gnd, nd)
    sol = net.circuit.solve(f)
    for i, (nd, _) in enumerate(_ports(net)):
        actual = sum(sol.transfer(nd, f"draw{k}") * a for k, a in enumerate(injections))
        np.testing.assert_allclose(actual, -(m @ injections)[:, i], atol=2e-12)
    # A DC load on V1 must also pull down the open V2 by Z21 * I1.
    net.circuit.add_r(_ports(net)[0][0], GROUND, 5.)
    op = operating_point(net, True)
    current = 1.8 / (5. + z[0, 0])
    np.testing.assert_allclose([op[nd] for nd, _ in _ports(net)], 1.8 - z[:, 0]*current)
    np.testing.assert_allclose([op[nd] for nd in net.pdns["PDN"].current_nodes],
                               [current, 0.], atol=5e-12)


def test_local_and_unused_port_components(tmp_path):
    # Reduce a 3-port by hand, then stamp local package R/L and pad capacitance.
    b = np.array([[.04, .009, .005], [.009, .02, .007], [.005, .007, .03]])
    path = _file(tmp_path, b)
    f = 1e8
    w = 2j * np.pi * f
    for text, load in [("", np.inf), ("2=open", np.inf), ("2=0.01", .01), ("2=short", 0.)]:
        topo = _circuit(path, (1, 3), terminations=text)
        topo.block("V3").params.update(r_vdd_mohm=5., l_vdd_nh=.1, c_decap_nf=1.,
                                        esr_mohm=20., esl_nh=.05)
        net = build(topo)
        base = b[::2, ::2] - np.outer(b[::2, 1], b[1, ::2]) / (b[1, 1] + load)
        z = base + np.diag([0., .005 + w*.1e-9])
        y_local = np.diag([0., 1/(.02 + w*.05e-9 + 1/(w*1e-9))])
        expected = np.linalg.inv(np.linalg.inv(z) + y_local)
        actual = net.circuit.port_impedance(np.array([f]), _ports(net))[0]
        np.testing.assert_allclose(actual, expected, atol=2e-12)
    np.testing.assert_allclose(terminated(np.ones((1, 3, 3)), [1], {2: 0., 3: 0.}), 0.,
                               atol=1e-12)


@pytest.mark.parametrize("text", ["2=NaN", "3=-1", "2=x", "4=open", "1=short", "2=0,2=10"])
def test_reject_invalid_terminations(text):
    with pytest.raises(ValueError):
        parse_terminations(text, 3, [1])


def test_bad_port_voltage_or_owner_is_an_error(tmp_path):
    topo = _circuit(_file(tmp_path, np.eye(2)))
    rail = topo.block("V2")
    for change, why in [({"pdn_group": "gone"}, "unknown shared"),
                        ({"pdn_port": 1}, "assigned twice"),
                        ({"pdn_port": 3}, "no port 3"),
                        ({"voltage_v": 3.3}, "conflicts"),
                        ({"pdn_file": "rail.s2p"}, "standalone")]:
        saved = rail.params.copy()
        rail.params.update(change)
        with pytest.raises(ValueError, match=why):
            build(topo)
        rail.params = saved


def test_diagnostics_screen_passivity_and_early_energy():
    f = np.linspace(0., 1.e9, 513)
    t = 30e-9
    z = np.full((len(f), 2, 2), .006 + 0j)
    z[:, 0, 0] = z[:, 1, 1] = .01
    z[:, 1, 0] = z[:, 0, 1] = .006 * np.exp(-2j*np.pi*f*t)
    assert not diagnostics(f, z)
    assert any("Causality" in s for s in diagnostics(f, z.conj()))
    z[:, 0, 1] = z[:, 1, 0] = .011  # passive-looking diagonal, active common path
    assert any("Passivity" in s for s in diagnostics(f, z))


@pytest.mark.parametrize("n", [63, 64])
def test_attribution_retains_opposing_phase_and_dc(n):
    dt = 1e-9
    x = np.cos(2*np.pi*np.arange(n)*3/n)
    currents = np.stack([.1 + x, -2*x])
    p = PdnResult("PDN", 1., ["R", "S"], [1, 2], ["U", "V"], ["die", "pad"],
                  [False, False], np.array([0., 1.e9]),
                  np.array([[[.02, .01], [.01, .04]]]*2), np.zeros_like(currents),
                  currents, dt_s=dt)
    parts = p.contributions(0)
    np.testing.assert_allclose(parts.sum(axis=0), .002, atol=1e-12)
    hz, phasors = p.spectrum(0)
    assert hz[3] == pytest.approx(3/(dt*n))
    np.testing.assert_allclose(phasors[:, 3], [.02, -.02], atol=1e-12)
    np.testing.assert_allclose(phasors[:, 0], [.002, 0.], atol=1e-12)


def test_accurate_and_transient_quiet_rail_follow_exact_resistive_transfer(tmp_path):
    ibis = tmp_path / "synth.ibs"
    syn.write(ibis)
    r = np.array([[.25, .06], [.06, .2]])
    path = _file(tmp_path, r, (0., 1e8, 1e9))  # force the coverage advisory
    topo = _topo(ibis, pdn_group="PDN", pdn_port=1)
    topo.add_block("pdn", params={"pdn_file": str(path), "voltage_v": syn.VCC}, block_id="PDN")
    topo.add_block("rail", params={"pdn_group": "PDN", "pdn_port": 2, "limit_mv": .01},
                   block_id="VR2")
    topo.wires.append(("VR2.vss", "GND.g"))
    cr = run_case(topo, Case("typ"), "accurate")
    assert cr.error is None, cr.error
    assert cr.pdns["PDN"].quiet == [False, True]
    assert cr.rails[-1].passed is False
    assert any("last sample" in note for note in cr.pdns["PDN"].notes)
    assert cr.ideal_probes["U1.out"].v.shape == cr.t.shape
    transient = simulate_transient(topo, Stimulus(), duration_s=5e-9, dt_s=5e-12)
    for volts, current in [(cr.pdns["PDN"].supply_v, cr.pdns["PDN"].currents_a),
                           (np.stack([transient.voltages[f"VR{i}.supply"] for i in [1, 2]]),
                            np.stack([transient.currents[f"PDN.p{i}"] for i in [1, 2]]))]:
        assert np.ptp(volts[1]) > .0005
        np.testing.assert_allclose(current[1], 0., atol=1e-9)
        np.testing.assert_allclose(syn.VCC - volts, r @ current, atol=1e-6)
    live = run_case(topo, Case("typ"), "live")
    assert live.error is None and not live.pdns
    assert any("ideal rails" in text for text in live.notes)


def test_one_bound_port_preserves_standalone_model(tmp_path):
    ibis = tmp_path / "synth.ibs"
    syn.write(ibis)
    path = _file(tmp_path, np.array([[.2, .08], [.08, .25]]))
    topo = _topo(ibis, pdn_port=2, pdn_file=str(path))
    expected = run_case(topo, Case("typ"), "accurate")
    topo.add_block("pdn", params={"pdn_file": str(path), "voltage_v": syn.VCC}, block_id="PDN")
    topo.block("VR1").params.update(pdn_file="", pdn_group="PDN")
    actual = run_case(topo, Case("typ"), "accurate")
    assert expected.error is actual.error is None
    np.testing.assert_allclose(expected.probes["VR1.vdd"].v, actual.probes["VR1.vdd"].v,
                               atol=1e-6)


def test_ideal_baseline_keeps_pdn_bias_when_ibis_voltage_differs(tmp_path):
    ibis = tmp_path / "synth.ibs"
    syn.write(ibis)
    path = _file(tmp_path, np.array([[.2, .08], [.08, .25]]))
    bias = syn.VCC - .08
    topo = _topo(ibis, pdn_group="PDN", pdn_port=1, r_vdd_mohm=40., l_vdd_nh=.05)
    topo.add_block("pdn", params={"pdn_file": str(path), "voltage_v": bias}, block_id="PDN")
    cr = run_case(topo, Case("typ"), "accurate")
    assert not cr.error, cr.error
    np.testing.assert_allclose(cr.ideal_probes["VR1.vdd"].v, bias, atol=1e-7)
    assert np.min(cr.probes["VR1.vdd"].v) < bias - .001
    assert topo.block("VR1").p("pdn_group") == "PDN"
