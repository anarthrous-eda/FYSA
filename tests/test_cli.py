"""The command line, headless, on the shipped sandboxes."""
from __future__ import annotations

import subprocess
import sys

from tysa.cli import main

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
    r = subprocess.run([sys.executable, str(REPO / "TYSA.py"), "stackup", str(SANDBOX)],
                       capture_output=True, text=True, cwd=REPO, timeout=300,
                       encoding="utf-8")
    assert r.returncode == 0, r.stderr
    assert "Bottom Solder" in r.stdout


def test_coupling_command(capsys):
    assert main(["coupling", str(SANDBOX), "--top", "5", "--returns", "5"]) == 0
    out = capsys.readouterr().out
    assert "coupled pairs" in out and "Return paths of" in out
