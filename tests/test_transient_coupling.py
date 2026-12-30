"""A second terminated through via loads the first via's finite plane pair."""
from dataclasses import asdict, replace

import numpy as np
import pytest

from fysa.prelayout.topology import Topology
from fysa.prelayout.transient import Stimulus, coupled_transitions, simulate_transient
from fysa.prelayout.transient_coupling import coupled_admittance
from fysa.sim.netparams import y_to_s
from fysa.sim.transient_via import via_admittance
from fysa.transient import Transition


def two_vias(*, reverse=False, termination=50.):
    topo = Topology()
    for k, x in enumerate((15., 20.), 1):
        topo.add_block("driver", block_id=f"TX{k}", params={
            "data": "main" if k == 1 else "quiet low", "r_out_ohm": 50.})
        via = topo.add_block("via", block_id=f"V{k}")
        via.origin["transition"] = asdict(Transition(x_mm=x))
        la, lb = (3, 2) if reverse and k == 2 else (2, 3)
        via.origin["transition_pair"] = [la, lb, 15., 7.5]
        topo.add_block("receiver", block_id=f"RX{k}", params={
            "r_in_ohm": termination if k == 2 else 50., "c_in_pf": 0.})
        topo.wires.extend([(f"TX{k}.out", f"V{k}.a"), (f"V{k}.b", f"RX{k}.in")])
    return topo


@pytest.mark.parametrize("count", [0, 1, 4])
def test_single_barrel_limit_and_passivity(count):
    t = Transition().ring(count, 1.2)
    freq = np.r_[0., 1., np.geomspace(1e4, 20e9, 310)]
    members = {"V1": (t, 1)}
    y = coupled_admittance(members)(freq)
    np.testing.assert_allclose(y, via_admittance(t, freq), atol=2e-9)
    members["V2"] = (replace(t, x_mm=20.), -1)
    y = coupled_admittance(members)(freq)
    s = y_to_s(y, 50.)
    np.testing.assert_allclose(s, s.transpose(0, 2, 1), atol=1e-8)
    assert np.max(np.linalg.svd(s, compute_uv=False)) < 1.000001
    if count == 0:
        # Common current has no return at DC. The two barrels still form
        # a DC loop for opposing plane currents.
        np.testing.assert_allclose(y[0] @ [1., 0., -1., 0.], 0., atol=1e-9)
        assert abs(y[0, 0, 2]) > 1.


def test_only_physical_plane_pair_matches_and_unmodelled_stubs_stay_separate():
    t = two_vias(reverse=True)
    assert coupled_transitions(t, "V1", Transition())["V2"][1] == -1
    v = t.block("V2")
    v.params["stub_a_mm"] = .4
    assert len(coupled_transitions(t, "V1", Transition())) == 1
    v.params["stub_a_mm"] = 0.
    v.origin["transition_pair"][-1] += 20.
    assert len(coupled_transitions(t, "V1", Transition())) == 1
    del v.origin["transition_pair"]
    assert len(coupled_transitions(t, "V1", Transition())) == 1


def test_termination_feeds_back_and_preserves_each_terminal_current():
    t = Transition()

    def run(topo, coupled=True):
        return simulate_transient(topo, Stimulus(kind="pulse", delay_s=.15e-9,
                                  width_s=.25e-9, rise_s=40e-12, fall_s=40e-12),
                                  dt_s=4e-12, duration_s=1.5e-9,
                                  via_admittance={"V1": lambda f: via_admittance(t, f)},
                                  coupled_vias=("V1", t) if coupled else None)

    solo = run(two_vias(), False)
    loaded = run(two_vias())
    reverse = run(two_vias(reverse=True))
    open_rx = run(two_vias(termination=50000.))
    assert np.max(abs(solo.voltages["RX2.in"])) < 1e-9
    assert np.max(abs(loaded.voltages["RX2.in"])) > .005
    assert np.max(abs(open_rx.voltages["RX1.in"] - loaded.voltages["RX1.in"])) > .0001
    np.testing.assert_allclose(loaded.voltages["RX2.in"], -reverse.voltages["RX2.in"], atol=1e-6)
    for result in (loaded, reverse):
        for k in (1, 2):
            i = result.currents
            np.testing.assert_allclose(i[f"V{k}.a"], i[f"TX{k}"], atol=1e-7)
            np.testing.assert_allclose(i[f"V{k}.b"], -i[f"RX{k}"], atol=1e-7)
