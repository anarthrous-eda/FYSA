"""FYPA's PDN export in the supply path: the Touchstone file and the
``.ports.json`` FYPA writes beside it map ports to parts with no setup."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from fysa.coupling import run_scan
from fysa.project_file import ProjectFile
from fysa.sim.crosstalk import run_noise
from fysa.sim.models import ModelSet
from fysa.sim.pdn import load_pdn, pdn_entries
from fysa.sim.supply import run_supply
from fysa.xnets import build_extended_nets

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


def port_model_export(folder: Path, *, board_only: bool = False) -> Path:
    """A die and a board port. A board-only export retains the settings,
    but applies only the via to the pad."""
    path = fypa_export(folder, "3V3", ["U1", "U5"], 0.05, 0.02)
    sidecar = path.with_suffix(".ports.json")
    doc = json.loads(sidecar.read_text(encoding="utf-8"))
    doc.update(model_version=2, model="board_only" if board_only else "joint",
               reference_plane="pad" if board_only else "selected")
    header = f"! FYPA model v2: {doc['model']}, reference: {doc['reference_plane']}\n"
    path.write_text(header + path.read_text(encoding="utf-8"), encoding="utf-8")
    package = {"via_l_h": 0.1e-9, "package_r_ohm": 0.002,
               "package_l_h": 0.35e-9, "package_c_f": 200e-9}
    doc["ports"][0].update(reference_plane="pad" if board_only else "die", **package,
                           included_elements=["via_l_h"] if board_only else list(package))
    doc["ports"][1].update(reference_plane="pad" if board_only else "plane", included_elements=[])
    # The port numbers define the order, not the position in the JSON list.
    doc["ports"].reverse()
    sidecar.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_joint_model_identifies_both_ends_and_survives_an_override(tmp_path):
    path = port_model_export(tmp_path)
    pdn = load_pdn({"touchstone": str(path), "ports": {"U1_probe": "U3.10"}})
    assert not pdn.problems
    driver, victim = pdn.files[0].ports
    assert (driver.target, driver.origin) == ("U3.10", "override")
    assert driver.reference_plane == "die" and victim.reference_plane == "plane"
    assert driver.included_elements["package_c_f"] == pytest.approx(200e-9)
    z, src = pdn.transfer("3V3", ["U3"], ("U5", "1"), None, F)
    assert z is not None and np.allclose(z, 0.02)
    for token in ("IC die", "PCB plane", "Via L 0.1 nH", "Package R 2 mOhm",
                  "Package L 0.35 nH", "Die C 200 nF"):
        assert token in src
    # A file with an asymmetric two-port uses Z21 for current from 1 to 2.
    pdn.files[0].z[:, 1, 0] = 0.012j
    z, _ = pdn.transfer("3V3", ["U3"], ("U5", "1"), None, F)
    assert z is not None and np.allclose(z, 0.012)


def test_board_only_uses_included_elements_not_stored_settings(tmp_path):
    path = port_model_export(tmp_path, board_only=True)
    pdn = load_pdn({"touchstone": str(path)})
    assert not pdn.problems
    port = pdn.files[0].ports[0]
    assert port.included_elements == {"via_l_h": 0.1e-9}
    assert "IC pad (board only)" in port.description
    assert "Package" not in port.description and "Die C" not in port.description


def test_legacy_package_transfer_remains_readable_with_warning(tmp_path):
    path = fypa_export(tmp_path, "3V3", ["U1", "U5"], 0.05, 0.02)
    sidecar = path.with_suffix(".ports.json")
    doc = json.loads(sidecar.read_text(encoding="utf-8"))
    doc["ports"][0]["package_c_f"] = 200e-9
    sidecar.write_text(json.dumps(doc), encoding="utf-8")
    pdn = load_pdn({"touchstone": str(path)})
    assert "Legacy FYPA" in pdn.problems[0]
    z, src = pdn.transfer("3V3", ["U1"], ("U5", "1"), None, F)
    assert z is not None and np.allclose(z, 0.02)
    assert "self impedance only" in src and "Re-export" in src


def test_v2_header_catches_swapped_or_missing_sidecar(tmp_path):
    path = port_model_export(tmp_path)
    sidecar = path.with_suffix(".ports.json")
    joint = sidecar.read_bytes()
    port_model_export(tmp_path, board_only=True)
    sidecar.write_bytes(joint)
    pdn = load_pdn({"touchstone": str(path)})
    assert "model does not match" in pdn.problems[0]
    assert not pdn.files[0].ports[0].included_elements
    sidecar.unlink()
    pdn = load_pdn({"touchstone": str(path)})
    assert "Missing FYPA" in pdn.problems[0]
    assert len(pdn.files[0].ports) == 2


@pytest.mark.parametrize("bad", [{"name": "U7"}, {"included_elements": ["bad_key"]},
                                 {"reference_plane": "invalid"}, {"via_l_h": "nan"}])
def test_stale_map_preserves_explicit_mapping_only(tmp_path, bad):
    path = port_model_export(tmp_path)
    sidecar = path.with_suffix(".ports.json")
    doc = json.loads(sidecar.read_text(encoding="utf-8"))
    doc["ports"][1].update(bad)
    sidecar.write_text(json.dumps(doc), encoding="utf-8")
    pdn = load_pdn({"touchstone": str(path), "ports": {"U1_probe": "rail:3V3", "U5_probe": "U5"}})
    assert "Cannot use .ports.json" in pdn.problems[0]
    assert pdn.files[0].ports[0].target == "rail:3V3"
    assert not pdn.files[0].ports[0].included_elements
    z, _ = pdn.transfer("3V3", [], ("U5", "1"), None, F)
    assert z is not None and np.allclose(z, 0.02)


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
    path = tmp_path / "board.fysa"
    proj.save(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["models"]["pdn"]["files"][0]["touchstone"] == str(Path("pdn") / ts.name)
    back = ProjectFile.load(path)
    assert Path(back.models["pdn"]["files"][0]["touchstone"]) == ts.resolve()
