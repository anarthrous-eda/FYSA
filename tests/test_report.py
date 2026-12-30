"""Design reports (HTML / PDF), headless."""
from __future__ import annotations

from fysa.cli import main
from fysa.project_file import TAG_AGGRESSOR, ProjectFile
from fysa.report import ReportSettings, build_report, write_report
from fysa.report.model import FAIL, PASS, UNCHECKED

from .conftest import SANDBOX


def test_report_checks(sandbox):
    proj = ProjectFile()
    r = build_report(sandbox, proj, ReportSettings(z0_target=30.0))
    by_net = {(c.net, c.width_mm): c.status for c in r.impedance}
    assert by_net[("P1V_ARC", 0.254)] == PASS          # ~30.6 ohm
    assert by_net[("P1V_TRACE", 1.0)] == FAIL
    assert r.verdict()[0] == FAIL
    assert r.impedance[0].status == FAIL                # failures first
    none = build_report(sandbox, proj, ReportSettings())
    assert none.verdict()[0] == UNCHECKED
    assert all(c.status == UNCHECKED for c in none.impedance)


def test_a_scenario_brings_its_other_analyses(tmp_path):
    from fysa.project_file import TAG_AGGRESSOR, TAG_VICTIM
    from fysa.whatif import WhatIf, WidthChange, compare_scenario
    from tests.test_coupling import parallel_board
    board = parallel_board(0.2).board()
    project = ProjectFile(net_tags={"SCLK": TAG_AGGRESSOR, "AIN": TAG_VICTIM})
    layer = board.stackup.copper[0].name
    s = WhatIf("wide", width_changes=[WidthChange(layer, 0.2, 0.3)])
    project.what_ifs = [s.to_dict()]
    res, _ = compare_scenario(board, project, s, ["coupling"])
    r = build_report(board, project, ReportSettings(include_coupling=False),
                     whatif_results={s.id: res})
    *losses, (what, unit, ((name, _b, _v, change),)) = r.whatifs[0].metrics
    assert [x[:2] for x in losses] == [("Trace loss at 1 GHz", "dB/mm"),
                                       ("Trace loss at 5 GHz", "dB/mm")]
    assert len(losses[0][2]) == len(res.rows) and losses[0][2][0][3].endswith(" %")
    assert (what, unit, name) == ("Worst crosstalk estimate", "%", "SCLK → AIN")
    assert change.startswith("+")
    write_report(r, tmp_path / "r.html")
    assert "Worst crosstalk estimate" in (tmp_path / "r.html").read_text(encoding="utf-8")
    write_report(r, tmp_path / "r.pdf")
    assert (tmp_path / "r.pdf").stat().st_size > 1000


def test_report_scope_tags_and_whatifs(sandbox):
    proj = ProjectFile(net_tags={"P1V_ARC": TAG_AGGRESSOR},
                       what_ifs=[{"name": "thin", "stackup_overrides":
                                  {"Dielectric 2": {"thickness_mm": 0.05}}}])
    r = build_report(sandbox, proj, ReportSettings(z0_target=30.0, scope="tagged",
                                                   detail="failing"))
    assert [c.net for c in r.impedance] == []          # the tagged net passes
    assert [s.name for s in r.signals] == ["P1V_ARC"]
    assert r.whatifs and r.whatifs[0].name == "thin"
    assert r.verdict()[0] == PASS


def test_write_html_pdf_json(sandbox, tmp_path):
    r = build_report(sandbox, ProjectFile(), ReportSettings(z0_target=50.0, author="QA"))
    html, js = write_report(r, tmp_path / "a.html", json_sidecar=True)
    text = html.read_text(encoding="utf-8")
    assert "<style>" in text and "Executive summary" in text and "QA" in text
    assert '"z0_target": 50.0' in js.read_text(encoding="utf-8")
    (pdf,) = write_report(r, tmp_path / "a.pdf")
    assert pdf.read_bytes()[:5] == b"%PDF-"


def test_cli_report_fail_exit(tmp_path, capsys):
    out = tmp_path / "r.html"
    assert main(["report", str(SANDBOX), str(out), "--target", "30", "--fail-exit"]) == 1
    assert "FAIL" in capsys.readouterr().out and out.is_file()
    assert main(["report", str(SANDBOX), str(out)]) == 0


def test_cli_report_json_alone_prints_the_numbers(tmp_path, capsys, monkeypatch):
    import json
    monkeypatch.chdir(tmp_path)
    assert main(["report", str(SANDBOX), "--json", "--target", "30"]) == 0
    assert json.loads(capsys.readouterr().out)["project_name"]
    assert list(tmp_path.iterdir()) == []
    assert main(["report", str(SANDBOX)]) == 2          # nothing asked for
    assert "--json" in capsys.readouterr().err


def test_report_coupling_section(tmp_path):
    from fysa.scan import run_phase1

    from .test_coupling import parallel_board, tagged
    b = parallel_board(gap=0.2)
    b.pour("GND", -1, -3, 8, 3, layer=32)              # leaves a void under x 8..21
    board = b.board()
    proj = tagged(["SCLK"], ["AIN"])
    p1 = run_phase1(board, proj, use_cache=False)
    r = build_report(board, proj, ReportSettings(xtalk_limit_pct=0.1), phase1=p1)
    assert [(c.aggressor, c.victim, c.status) for c in r.coupling] == [("SCLK", "AIN", "WARN")]
    titles = [f.title for f in r.findings]
    assert any("above 0.1 % crosstalk" in t for t in titles)
    assert any("return-path issues" in t for t in titles)
    html, = write_report(r, tmp_path / "c.html")
    text = html.read_text(encoding="utf-8")
    assert "Coupling scan" in text and "Return paths" in text and "void" in text
    pdf, = write_report(r, tmp_path / "c.pdf")
    assert pdf.read_bytes()[:5] == b"%PDF-"
    off = build_report(board, proj, ReportSettings(include_coupling=False))
    assert off.coupling == [] and off.coupling_note == ""
