"""The textbook validation designs give the results their README lists."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from fysa.prelayout.metrics import crossings, rise_time
from fysa.prelayout.run import simulate
from fysa.prelayout.topology import Topology

FOLDER = Path(__file__).resolve().parents[1] / "ExampleDesigns" / "Validation_Textbook"
BOARD = FOLDER / "Textbook_Lines.kicad_pcb"


def run(name):
    res = simulate(Topology.load(FOLDER / "WhatIf" / f"{name}.whatif"))
    assert not [c.error for c in res.cases if c.error]
    return res.cases


def wave(case, block):
    return next(p.v for k, p in case.probes.items() if k.split(".")[0] == block)


def first_up(case, block, level):
    return crossings(case.t, wave(case, block), level)[0][0]


def test_generator_writes_the_committed_files(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "make_textbook_designs", FOLDER / "reference" / "make_designs.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    tool.main(tmp_path)
    written = [p.relative_to(tmp_path) for p in tmp_path.rglob("*") if p.is_file()]
    assert len(written) == 8
    for rel in written:
        assert (tmp_path / rel).read_text(encoding="utf-8") == \
            (FOLDER / rel).read_text(encoding="utf-8"), rel


def test_ringing_follows_the_bounce_diagram():
    case, = run("01_Ringing_Open_Line")
    start = first_up(case, "U1", 0.4)
    far = np.interp(start + np.array([2, 4, 6, 8]) * 1e-9, case.t, wave(case, "U2"))
    assert far == pytest.approx([1.6667, 0.5556, 1.2963, 0.8025], abs=0.015)


def test_capacitive_receiver_rise_time():
    for case in run("02_Capacitive_Receiver"):
        c = case.case.values[0][1] * 1e-12
        got = rise_time(case.t, wave(case, "U2"), 0.0, 1.0)
        assert got == pytest.approx(np.log(4.0) * 50.0 * c, rel=0.02)


def test_mid_line_capacitor_delay():
    bare, *loaded = run("03_Mid_Line_Capacitor")
    t0 = first_up(bare, "U2", 0.5)
    for case in loaded:
        c = case.case.values[0][1] * 1e-12
        assert first_up(case, "U2", 0.5) - t0 == pytest.approx(np.log(2.0) * 25.0 * c, abs=5e-12)


def test_loaded_line_delay():
    path = FOLDER / "WhatIf" / "04_Loaded_Line.whatif"
    times = []
    for c_pf, r in ((1e-6, 50.0), (3.0, 36.4)):
        topo = Topology.load(path)
        for b in topo.blocks:
            if b.type == "capacitor":
                b.params["c_pf"] = c_pf
        topo.block("U2").params["r_in_ohm"] = r
        case = simulate(topo).cases[0]
        times.append(first_up(case, "U2", r / (50.0 + r)))
    bare = 10 * 0.0254 * 2.0 / 299792458.0
    assert bare + times[1] - times[0] == pytest.approx(1.373 * bare, rel=0.02)


@pytest.mark.parametrize("name, book_mv", [("05_Bus_Noise_1_Aggressor", 195.0),
                                           ("06_Bus_Noise_4_Aggressors", 410.0)])
def test_bus_noise(name, book_mv):
    case, = run(name)
    assert np.max(np.abs(wave(case, "RX3"))) * 1e3 == pytest.approx(book_mv, rel=0.10)


def test_board_impedance_and_crosstalk(capsys):
    from fysa.cli import main
    main(["impedance", str(BOARD)])
    rows = {ln.split()[0]: ln.split() for ln in capsys.readouterr().out.splitlines() if ln.strip()}
    assert float(rows["MS_W2H"][4]) == pytest.approx(50.0, rel=0.05)
    main(["coupling", str(BOARD)])
    near, far = {}, {}
    for ln in capsys.readouterr().out.splitlines():
        f = ln.split()
        if len(f) > 7 and f[0].endswith("_A") and f[1].endswith("_B"):
            near[f[0][:-2]], far[f[0][:-2]] = float(f[6]), float(f[7])
    book = {"MS_S1W": 5.0, "MS_S2W": 2.0, "MS_S3W": 1.0, "SL_S1W": 6.0, "SL_S2W": 2.0, "SL_S3W": 0.5}
    assert near == pytest.approx(book, abs=1.0)
    delay_ns = 0.578
    assert [far[f"MS_S{k}W"] for k in (1, 2, 3)] == pytest.approx(
        [4.0 * delay_ns, 2.0 * delay_ns, 1.5 * delay_ns], abs=0.3)
    assert [far[f"SL_S{k}W"] for k in (1, 2, 3)] == pytest.approx([0.0] * 3, abs=0.01)
