"""The 3D solve without openEMS: models cut from boards, the mesh, the model
file, reading a solve back, results in the circuit, and the store."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import replace

import numpy as np
import pytest

from fysa.sim.channel import export_sparams
from fysa.sim.settings import SimSettings
from fysa.solver3d.block import dc_s, s_function, y_function
from fysa.solver3d.compare import compare_with_fast, fast_s, tdr_of, write_result
from fysa.solver3d.extract import ModelError
from fysa.solver3d.mesh import MeshSettings, build_grid
from fysa.solver3d.openems import drawn_shape, model_xml, ports_quiet
from fysa.solver3d.solve import Result3D, estimate_s, plan_runs
from fysa.solver3d.store import (
    CURRENT,
    GAP,
    NOT_SOLVED,
    STALE,
    VIA,
    Store,
    Target,
    find_targets,
    model_for,
    state_of,
)
from tests.solver3d_boards import PLAIN, board

F = np.linspace(0.125e9, 30e9, 240)


@pytest.fixture(scope="module")
def via(tmp_path_factory):
    b = board("via_through", tmp_path_factory.mktemp("via"))
    t = find_targets(b, ["SIG"], PLAIN, losses=False)[0]
    return b, t, model_for(b, t, PLAIN)


def made_up(m, t_ps: float = 8.0, loss: float = 1.0) -> Result3D:
    """A result for *m*'s two ports: a matched line of *t_ps*."""
    s = np.zeros((len(F), 2, 2), complex)
    s[:, 0, 1] = s[:, 1, 0] = loss * np.exp(-2j * np.pi * F * t_ps * 1e-12)
    return Result3D(F, s, tuple(p.name for p in m.ports), tuple(p.net for p in m.ports),
                    tuple(p.layer_id for p in m.ports), m.title, m.key(), 1000, 0.05, 1.0,
                    (50.0, 50.0), 0.0, port_angles=tuple(p.leaves for p in m.ports))


# --- model and mesh --------------------------------------------------------------------

def test_a_via_and_a_slot_are_found_and_modelled(via, tmp_path):
    _b, t, m = via
    assert t.kind == VIA and len(m.ports) == 2
    assert {p.layer_id for p in m.ports} == {1, 32}
    assert sum(b.signal for b in m.barrels) == 1
    b = board("slot", tmp_path)
    gaps = [x for x in find_targets(b, ["SIG"], PLAIN) if x.kind == GAP]
    assert len(gaps) == 1
    g = model_for(b, gaps[0], PLAIN)
    assert [p.sign for p in g.ports] == [1, -1] and g.ports[0].layer_id == g.ports[1].layer_id


def test_the_fingerprint_follows_the_copper_and_not_the_title(via):
    _b, _t, m = via
    assert replace(m, title="x", notes=("y",)).key() == m.key()
    fat = tuple(replace(b, radius=b.radius + 0.01) for b in m.barrels)
    assert replace(m, barrels=fat).key() != m.key()
    assert replace(m, f_max_hz=20e9).key() != m.key()


def test_the_mesh_grows_gently_and_keeps_the_copper_on_its_lines(via):
    _b, _t, m = via
    cells = []
    for c in (2.25, 3.0, 3.5, 5.0):
        g = build_grid(m, MeshSettings(cells=c))
        cells.append(g.cells)
        for a in (g.x, g.y, g.z):
            d = np.diff(a)
            assert d.min() > 1e-3                              # no sliver cells
            assert (d[1:] / d[:-1]).max() < 2.5 and (d[:-1] / d[1:]).max() < 2.5
        for sh in m.sheets:
            assert np.abs(g.z - sh.z).min() < 1e-6
    assert cells == sorted(cells) and cells[0] < cells[-1] < 2_000_000


def test_the_model_file_drives_one_port_and_probes_all(via):
    _b, _t, m = via
    root = ET.fromstring(model_xml(m, build_grid(m), 1))
    names = [e.get("Name") for e in root.iter() if e.tag == "ProbeBox"]
    for k in (0, 1):
        assert any(n.startswith(f"u{k}_") for n in names)
        assert any(n.startswith(f"i{k}_") for n in names)
    assert len(list(root.iter("Excitation"))) >= 1
    assert "PML_8" in ET.tostring(root, encoding="unicode")


def test_round_copper_is_drawn_a_third_of_a_cell_small_but_trace_edges_are_not(via):
    import shapely
    _b, _t, m = via
    g = build_grid(m)
    d = g.fine_mm / 3
    pad = shapely.Point(0, 0).buffer(0.3)
    m = replace(m, edges=((1, 0.1, 1), (1, -0.1, -1)))
    trace = shapely.box(-2.0, -0.1, 0.0, 0.1)
    drawn = drawn_shape(shapely.union_all([pad, trace]), m, g)
    assert drawn.bounds[3] == pytest.approx(0.3 - d, abs=2e-3)       # the round pad's edge
    cut = drawn.intersection(shapely.LineString([(-1.0, -1.0), (-1.0, 1.0)]))
    assert cut.length == pytest.approx(0.2, abs=1e-6)                # the trace keeps its width


def test_the_estimate_grows_with_the_mesh_and_ports_share_the_cores(via):
    _b, _t, m = via
    q, n, f = (estimate_s(m, x, cpus=4) for x in ("quick", "normal", "fine"))
    assert q < n < f < 200
    assert estimate_s(m, "normal", check=True, cpus=4) > 1.4 * n
    assert plan_runs(4, 8) == (4, 2) and plan_runs(2, 1) == (1, 1) and plan_runs(2, 16) == (2, 8)


def test_a_run_is_over_when_every_port_is_quiet(tmp_path):
    t = np.arange(0, 400e-12, 1e-12)
    pulse = np.exp(-((t - 50e-12) / 15e-12) ** 2)

    def put(name, v):
        np.savetxt(tmp_path / name, np.stack([t, v], axis=1), header="t v", comments="% ")
    put("u0_0_0", pulse)
    put("u1_0_0", 0.1 * pulse)
    assert ports_quiet(tmp_path)
    put("u1_0_0", 0.1 * pulse + 0.01 * np.sin(2e11 * t))      # still ringing
    assert not ports_quiet(tmp_path)


# --- in the circuit --------------------------------------------------------------------

def test_a_result_is_right_at_dc_passive_and_exact_on_its_grid(via):
    r = made_up(via[2], loss=0.98)
    fn = s_function(r.freqs_hz, r.s, r.port_nets)
    assert fn(np.array([1.0]))[0] == pytest.approx(dc_s(["A", "A"]), abs=1e-6)
    assert dc_s(["A", "B"]) == pytest.approx(np.eye(2))        # two nets: open circuits
    assert fn(F[40:]) == pytest.approx(r.s[40:], abs=1e-9)
    s = fn(np.linspace(1e6, 80e9, 500))
    assert np.linalg.norm(s, 2, axis=(1, 2)).max() <= 1 + 1e-9
    active = s_function(r.freqs_hz, r.s * 1.2, r.port_nets)(F)
    assert np.linalg.norm(active, 2, axis=(1, 2)).max() <= 1 + 1e-9
    y = y_function(r.freqs_hz, r.s, r.port_nets)(np.array([10e9]))
    assert np.all(np.isfinite(y)) and y[0, 0, 1] == pytest.approx(y[0, 1, 0])


def test_a_kept_result_replaces_the_via_and_a_change_retires_it(tmp_path):
    b = board("via_through", tmp_path)
    t = find_targets(b, ["SIG"], PLAIN, losses=False)[0]
    ports = [("J1", "1"), ("J2", "1")]

    def run(**k):
        return export_sparams(b, ["SIG"], ports, None, freqs=F, settings=replace(PLAIN, **k)).s
    fast = run()
    assert state_of(b, t, PLAIN)[0] == NOT_SOLVED
    m = model_for(b, t, PLAIN)
    Store.of(b).save(t, made_up(m, t_ps=30.0))
    assert state_of(b, t, PLAIN)[0] == CURRENT
    with_3d = run()
    k = len(F) // 6                                            # 5 GHz
    extra = np.angle(fast[k, 1, 0] / with_3d[k, 1, 0]) / (2 * np.pi * F[k])
    assert 15e-12 < extra < 32e-12                             # the 30 ps, less the via's own
    assert run(use_3d=False) == pytest.approx(fast)
    other = replace(PLAIN, via_unused_pads=True)               # the copper is another now
    if model_for(b, t, other).key() != m.key():
        assert state_of(b, t, other)[0] == STALE
        assert run(via_unused_pads=True) == pytest.approx(run(via_unused_pads=True, use_3d=False))


def test_store_round_trip_replaces_the_place_and_survives_a_bad_file(via, tmp_path):
    _b, t, m = via
    st = Store(tmp_path)
    r = made_up(m)
    r.quality, r.mesh_change = "fine", 0.01
    st.save(t, r)
    back = st.load(r.key)
    assert back is not None and back.s == pytest.approx(r.s)
    assert (back.quality, back.mesh_change, back.port_angles) == ("fine", 0.01, r.port_angles)
    again = made_up(m)
    again.key = "other"
    st.save(replace(t, f_max_hz=20e9), again)                  # the same via, another band
    assert [k for _t, k in st.entries()] == ["other"]
    (tmp_path / "broken.json").write_text("{")
    assert [k for _t, k in st.entries()] == ["other"]
    st.remove("other")
    assert st.entries() == [] and st.load("other") is None


def test_a_target_that_left_the_board_is_an_error(via):
    b, t, _m = via
    gone = Target(VIA, (("SIG", 99.0, 99.0),))
    with pytest.raises(ModelError, match="no via"):
        model_for(b, gone, PLAIN)
    assert Target.from_dict(t.to_dict()) == t


# --- comparison ------------------------------------------------------------------------

def test_comparison_with_itself_is_good_and_with_a_wrong_result_is_not(via):
    b, t, m = via
    r = made_up(m)
    fast = fast_s(b, t, r, F, PLAIN)
    assert np.linalg.norm(fast, 2, axis=(1, 2)).max() <= 1 + 1e-6
    r.s = fast
    c = compare_with_fast(b, t, r, PLAIN)
    assert c.similarity > 99.9 and c.tier == "good" and "agrees" in c.verdict
    r = made_up(m, t_ps=60.0, loss=0.5)
    c = compare_with_fast(b, t, r, PLAIN)
    assert c.tier in ("bad", "inconclusive") and "use the 3D result" in c.verdict


def test_tdr_reads_a_resistor_and_a_matched_line():
    s = np.zeros((len(F), 1, 1), complex) + 0.2                # 75 ohm at the port
    _t, z = tdr_of(F, s, ["A"], 0)
    assert np.median(z[len(z) // 2:]) > 50.0
    line = np.zeros((len(F), 2, 2), complex)
    line[:, 0, 1] = line[:, 1, 0] = np.exp(-2j * np.pi * F * 5e-12)
    _t, z = tdr_of(F, line, ["A", "A"], 0)
    assert z == pytest.approx(50.0, abs=0.5)


def test_touchstone_export_names_the_ports(via, tmp_path):
    from fysa.sim.touchstone import read_touchstone
    r = made_up(via[2])
    write_result(tmp_path / "v.s2p", r)
    n = read_touchstone(tmp_path / "v.s2p")
    assert n.s == pytest.approx(r.s, abs=1e-6) and n.n_ports == 2
    assert "SIG" in (tmp_path / "v.s2p").read_text()


def test_setting_is_on_by_default():
    assert SimSettings().use_3d
