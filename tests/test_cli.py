"""The command line, headless, on the shipped sandboxes."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from fysa.cli import main

from .conftest import KICAD_SANDBOX, REPO, SANDBOX


def test_summary_altium(capsys):
    assert main(["summary", str(SANDBOX), "--clean"]) == 0
    out = capsys.readouterr().out
    assert "Sandbox.PrjPcb (altium)" in out
    assert "4 copper layers, 26 parts, 5 vias" in out
    assert "Nets   : 14 " in out
    assert "plane GND" in out and "mask 0.0102 mm" in out


def test_summary_kicad(capsys):
    assert main(["summary", str(KICAD_SANDBOX)]) == 0
    out = capsys.readouterr().out
    assert "(kicad)" in out and "2 copper layers" in out
    assert "4.50*" in out    # no Dk in the file: the default, flagged


def test_traces_filter(capsys):
    assert main(["traces", str(SANDBOX), "--net", "P1V_TRACE"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert lines[1].split() == ["P1V_TRACE", "Top", "Layer", "1", "30.00", "1"]


def test_xnets_sandbox_has_none(capsys):
    assert main(["xnets", str(SANDBOX)]) == 0
    assert capsys.readouterr().out.startswith("0 extended nets")


def test_missing_design(capsys):
    assert main(["summary", "nope.PrjPcb"]) == 2


def test_launcher_runs():
    r = subprocess.run([sys.executable, str(REPO / "FYSA.py"), "stackup", str(SANDBOX)],
                       capture_output=True, text=True, cwd=REPO, timeout=300,
                       encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert "Bottom Solder" in r.stdout


def test_coupling_command(capsys):
    assert main(["coupling", str(SANDBOX), "--top", "5", "--returns", "5"]) == 0
    out = capsys.readouterr().out
    assert "coupled pairs" in out and "Return paths of" in out


def test_simulation_commands(capsys, tmp_path):
    """The simulation commands run on the sandbox (no aggressors, no pairs:
    they report nothing to do), and sparams writes a Touchstone file."""
    import shutil
    for f in SANDBOX.parent.iterdir():
        if f.is_file():
            shutil.copy(f, tmp_path / f.name)
    design = str(tmp_path / SANDBOX.name)
    assert main(["rules", design, "--classes"]) == 0
    assert "Net classes" in capsys.readouterr().out
    assert main(["rules", design, "--victim-pattern", "P1V_*"]) == 0
    out = capsys.readouterr().out
    assert "victim nets" in out and "Saved" in out
    assert main(["si", design, "--net", "P1V_TRACE", "--set", "clock_hz=10e6"]) == 0
    assert "Nets: " in capsys.readouterr().out
    assert main(["channel", design, "--net", "P1V_TRACE"]) == 0
    assert "Channels:" in capsys.readouterr().out
    s2p = tmp_path / "trace.s2p"
    assert main(["sparams", design, str(s2p), "--net", "P1V_TRACE", "--port", "J12.1",
                 "--port", "J11.1", "--fmax", "5e9", "--points", "50"]) == 0
    assert s2p.is_file() and "2 ports" in capsys.readouterr().out
    # noise --pdn adds a FYPA export to the project's PDN files (--save keeps it).
    import json

    from .test_pdn import fypa_export
    ts = fypa_export(tmp_path, "P1V_TRACE", ["J12", "J11"], 0.05, 0.02)
    assert main(["noise", design, "--pdn", str(ts), "--save"]) == 0
    capsys.readouterr()
    (proj,) = tmp_path.glob("*.fysa")
    files = json.loads(proj.read_text(encoding="utf-8"))["models"]["pdn"]["files"]
    assert [Path(f["touchstone"]).name for f in files] == [ts.name]
    with pytest.raises(SystemExit, match="PDN file not found"):
        main(["noise", design, "--pdn", str(tmp_path / "missing.s2p")])
