"""Exercise the tutorial files as shipped, including the editable packaged copy."""
from __future__ import annotations

import glob
import os
from pathlib import Path
import shutil
import sys

import numpy as np
import pytest

from fysa import examples
from fysa.prelayout.pdn_examples import pdn_examples
from fysa.prelayout.run import eye_of, simulate
from fysa.prelayout.topology import Topology
from fysa.prelayout.transient import Stimulus, simulate_transient
from fysa.sim.pdn import load_pdn

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def lessons(tmp_path_factory):
    """Materialise only the PDN files from the actual PyInstaller data list."""
    root = tmp_path_factory.mktemp("PDN lessons")
    bundle, copies = root / "_internal", root / "user templates"
    spec = (ROOT / "packaging" / "FYSA.spec").read_text(encoding="utf-8")
    start = spec.index("_assets = [")
    ns = {"os": os, "glob": glob, "_REPO_ROOT": str(ROOT)}
    exec(spec[start:spec.index("# cascadio ships", start)], ns)
    for src, target in ns["_assets"]:
        if Path(target).name == "Multiport_PDN":
            folder = bundle / target
            folder.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(src, folder / Path(src).name)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(examples, "_roots", lambda: [bundle])
        mp.setattr(sys, "frozen", True, raising=False)
        paths = [examples.working_copy(e.path, copies) for e in pdn_examples()]
    assert [p.name for p in paths] == ["01_Quiet_Victim.whatif", "02_Simultaneous_Switching.whatif"]
    assert paths[0].parent == paths[1].parent == copies / "Multiport_PDN"
    guide = paths[0].with_name("README.md").read_text(encoding="utf-8")
    assert all(e.label in guide for e in pdn_examples())
    for path in paths:
        topo = Topology.load(path)
        assert not topo.problems()
        for block, key in (("PDN1", "pdn_file"), ("U1", "ibis_file"), ("U2", "ibis_file")):
            name = topo.block(block).p(key)
            assert not Path(name).is_absolute() and (path.parent / name).is_file()
    return paths


def test_tutorial_matrix_matches_its_shared_rl_tree(lessons):
    file = lessons[0].with_name("shared.s3p")
    lookup = load_pdn({"touchstone": str(file)})
    assert not lookup.problems
    pdn, = lookup.files
    assert [p.target for p in pdn.ports] == ["U1", "U2", "U3"]
    assert all(p.reference_plane == "plane" and p.model == "board_only" for p in pdn.ports)
    assert pdn.freqs_hz[0] == 1 and pdn.freqs_hz[-1] == 100e9
    # Inject independently at each terminal, adding the impedances of the
    # physical paths common to the two terminals in each pair.
    w = 2j * np.pi * pdn.freqs_hz
    common = .040 + 1 / (1 / .50 + 1 / (w * .45e-9))
    spur = .010 + 1 / (1 / .30 + 1 / (w * .18e-9))
    expected = np.empty_like(pdn.z)
    for i, leg in enumerate((.035, .045, .025)):
        for j in range(3):
            expected[:, i, j] = common + (spur if 1 not in (i, j) else 0.) + (leg if i == j else 0.)
    np.testing.assert_allclose(pdn.z, expected, rtol=1e-8)
    index = np.argmin(np.abs(pdn.freqs_hz - 100e6))
    assert abs(pdn.z[index, 2, 0]) == pytest.approx(.376291, abs=1e-6)
    assert abs(pdn.z[index, 2, 1]) == pytest.approx(.268078, abs=1e-6)


def test_quiet_victim_runs_from_packaged_copy(lessons):
    topo = Topology.load(lessons[0])
    result = simulate(topo)
    assert result.engine == "accurate"
    case, = result.cases
    assert not case.error, case.error
    pdn = case.pdns["PDN1"]
    assert pdn.rails == ["VR1", "VR2", "VR3"]
    assert pdn.quiet == [False, True, True]
    np.testing.assert_allclose((1.8 - pdn.supply_v.min(axis=1)) * 1e3, [16.9, 10.6, 16.1], atol=.2)
    assert pdn.currents_a[0].max() == pytest.approx(.024, abs=.001)
    assert abs(pdn.currents_a[1:]).max() < 1e-8
    assert np.ptp(case.probes["RX2.in"].v) < 1e-6
    source = pdn.contributions(2)
    assert source[0].max() == pytest.approx(.0161, abs=.0004)
    assert abs(source[1:]).max() < 1e-8


def test_staggering_passes_supply_limit_check_eye_separately(lessons):
    result = simulate(Topology.load(lessons[1]))
    aligned, staggered = result.cases
    for case, delay, mv in ((aligned, 0, 26.5), (staggered, 1000, 16.1)):
        assert not case.error, case.error
        assert case.case.values == (("U2.delay_ps", delay),)
        victim = next(m for m in case.rails if m.block == "VR3")
        assert victim.droop_v * 1e3 == pytest.approx(mv, abs=.2)
        assert bool(victim.passed) == (delay > 0)
        assert eye_of(result, case, "RX1.in") is not None
        assert "RX1.in" in case.ideal_probes
        ideal = case.ideal_metrics["RX1.in"]
        actual = next(m for m in case.metrics if m.probe == "RX1.in")
        assert .990 < actual.eye_height_v < ideal.eye_height_v
    assert not aligned.passed and staggered.passed


@pytest.mark.parametrize("index,delay,mv", [(0, 0, 16.1), (1, 0, 26.5), (1, 1000, 16.1)])
def test_tutorial_single_shot_measurement(lessons, index, delay, mv):
    topo = Topology.load(lessons[index])
    topo.block("U2").params["delay_ps"] = delay
    result = simulate_transient(topo, Stimulus(kind="board"), duration_s=16e-9, dt_s=20e-12)
    assert (1.8 - min(result.voltages["VR3.supply"])) * 1e3 == pytest.approx(mv, abs=.2)
    assert np.max(result.currents["PDN1.p1"]) > .020
    assert np.max(np.abs(result.currents["PDN1.p3"])) < 1e-8
