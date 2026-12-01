"""FYPA's PDN export in the supply path: the Touchstone file and the
``.ports.json`` FYPA writes beside it map ports to parts with no setup."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from tysa.coupling import run_scan
from tysa.project_file import ProjectFile
from tysa.sim.crosstalk import run_noise
from tysa.sim.models import ModelSet
from tysa.sim.pdn import load_pdn, pdn_entries
from tysa.sim.supply import run_supply
from tysa.xnets import build_extended_nets

from .test_coupling import tagged
from .test_sim_noise import _with_supply_pins, supplied_board

F = np.geomspace(1e3, 1e9, 61)


def fypa_export(folder: Path, rail: str, parts: list[str], z_self: float,
                z_transfer: float, *, port_map: bool = True, level: str = "quasi") -> Path:
    """A rail's export as FYPA writes it: Z parameters (ohms, flat here so
    results are easy to check), ``! Port[n] = name`` and the port map."""
    n = len(parts)
    names = [f"{p}_probe" for p in parts]
    lines = [f"! FYPA PDN impedance - rail {rail}", f"! level: {level}, case: As designed"]
    lines += [f"! Port[{k + 1}] = {nm}" for k, nm in enumerate(names)]
    lines.append("# Hz Z RI R 1")
    for f in F:
        vals = [f"{(z_self if r == c else z_transfer):.6e} 0" for r in range(n)
                for c in range(n)]
        if n <= 2:
            lines.append(f"{f:.6e} " + " ".join(vals))
        else:
            for row in range(n):
                chunk = vals[row * n:(row + 1) * n]
                for j in range(0, n, 4):
                    head = f"{f:.6e} " if (row == 0 and j == 0) else "  "
                    lines.append(head + " ".join(chunk[j:j + 4]))
    path = folder / f"{rail}-impedance.s{n}p"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if port_map:
        doc = {"rail": rail, "level": level, "case": "As designed", "parameter": "Z",
               "unit": "ohm", "ports": [{"port": k + 1, "name": nm, "designator": p,
                                         "pins": [], "kind": "component"}
                                        for k, (nm, p) in enumerate(zip(names, parts, strict=True))]}
        path.with_suffix(".ports.json").write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_port_map_resolves_driver_and_victim_ends(tmp_path):
    path = fypa_export(tmp_path, "3V3", ["U1", "U5", "U9"], 0.05, 0.02)
    pdn = load_pdn({"files": [{"touchstone": str(path)}]})
    assert not pdn.problems
    z, src = pdn.transfer("3V3", ["U1"], ("U3", "2"), "U5", F)
    assert z is not None and np.allclose(z, 0.02)
    assert "U1 → U5" in src and "quasi" in src
    # The victim part itself on the rail, by pin or part.
    z, src = pdn.transfer("3V3", ["U1"], ("U9", "4"), None, F)
    assert z is not None and "U1 → U9" in src


def test_one_end_missing_uses_the_self_impedance(tmp_path):
    path = fypa_export(tmp_path, "3V3", ["U5"], 0.05, 0.0)
    pdn = load_pdn({"files": [{"touchstone": str(path)}]})
    z, src = pdn.transfer("3V3", ["U1"], ("U3", "2"), "U5", F)
    assert z is not None and np.allclose(z, 0.05)
    assert "no port on the drivers" in src


def test_no_ports_or_no_file_falls_back_with_a_reason(tmp_path):
    path = fypa_export(tmp_path, "3V3", ["U7"], 0.05, 0.0)
    pdn = load_pdn({"files": [{"touchstone": str(path)}]})
    z, why = pdn.transfer("3V3", ["U1"], ("U3", "2"), "U5", F)
    assert z is None and "no port on the drivers or on U5" in why
    z, why = pdn.transfer("1V8", ["U1"], None, None, F)
    assert z is None and "no FYPA PDN file for 1V8" in why


def test_overrides_and_missing_port_map(tmp_path):
    path = fypa_export(tmp_path, "3V3", ["U1", "U5"], 0.05, 0.02, port_map=False)
    pdn = load_pdn({"files": [{"touchstone": str(path)}]})
    assert pdn.problems and "no FYPA .ports.json" in pdn.problems[0]
    assert pdn.file_for("3V3") is None              # no rail known, nothing mapped
    pdn = load_pdn({"files": [{"touchstone": str(path), "ports": {
        "U1_probe": "rail:3V3", "U5_probe": "U5"}}]})
    assert not pdn.problems
    z, src = pdn.transfer("3V3", ["U1"], ("U3", "2"), "U5", F)
    assert z is not None and np.allclose(z, 0.02) and "rail:3V3 → U5" in src


def test_old_single_file_form_is_still_read():
    old = {"touchstone": "a.s2p", "ports": {"1": "U5"}}
    assert pdn_entries(old) == [{"touchstone": "a.s2p", "ports": {"1": "U5"}}]
    assert pdn_entries({"files": [{"touchstone": "b.s2p"}], **old})[1]["touchstone"] == "b.s2p"


@pytest.fixture(scope="module")
def supplied():
    board = _with_supply_pins(supplied_board()).board()
    project = tagged(["SCLK"], ["AIN"])
    x = build_extended_nets(board)
    scan = run_scan(board, project, xnets=x)
    noise = run_noise(board, project, x, scan)
    return board, project, x, scan, noise


def _supply_lines(supplied, models):
    board, project, x, scan, noise = supplied
    (bud,) = run_supply(board, project, x, scan, noise, models=models).budgets
    return [ln for ln in bud.lines if ln.path == "supply"]


def test_supply_path_uses_fypa_when_it_covers_the_rail(supplied, tmp_path):
    est = _supply_lines(supplied, ModelSet())
    assert est and all("estimated PDN" in ln.detail and ln.estimate for ln in est)
    lo = fypa_export(tmp_path, "3V3", ["U1", "U5"], 0.01, 0.01)
    lines = _supply_lines(supplied, ModelSet(pdn={"files": [{"touchstone": str(lo)}]}))
    (line,) = [ln for ln in lines if ln.source.startswith("3V3")]
    assert not line.estimate and "FYPA quasi PDN" in line.detail and "U1 → U5" in line.detail
    hi_dir = tmp_path / "hi"
    hi_dir.mkdir()
    hi = fypa_export(hi_dir, "3V3", ["U1", "U5"], 1.0, 1.0)
    (line_hi,) = [ln for ln in _supply_lines(
        supplied, ModelSet(pdn={"files": [{"touchstone": str(hi)}]}))
        if ln.source.startswith("3V3")]
    # Linear in the rail impedance: 100x the impedance, 100x the noise.
    assert line_hi.peak_v / line.peak_v == pytest.approx(100.0, rel=1e-6)


def test_project_file_keeps_pdn_paths_relative(tmp_path):
    design = tmp_path / "board.kicad_pcb"
    design.write_text("", encoding="utf-8")
    ts = tmp_path / "pdn" / "3V3-impedance.s2p"
    ts.parent.mkdir()
    ts.write_text("", encoding="utf-8")
    proj = ProjectFile(design_path=str(design))
    proj.models = {"pdn": {"files": [{"touchstone": str(ts)}]}}
    path = tmp_path / "board.tysa"
    proj.save(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["models"]["pdn"]["files"][0]["touchstone"] == str(Path("pdn") / ts.name)
    back = ProjectFile.load(path)
    assert Path(back.models["pdn"]["files"][0]["touchstone"]) == ts.resolve()
