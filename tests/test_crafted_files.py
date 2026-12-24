# Copied from FYTA (github.com/anarthrous-eda/FYTA) tests/test_crafted_files.py at commit b2ab0a4,
# with names changed for FYSA. AGPL-3.0-or-later; see NOTICE.
# Adapted from FYPA (github.com/anarthrous-eda/FYPA) tests/test_crafted_files.py on its
# fix/security-audit branch (from commit a0b699c). AGPL-3.0-or-later; see NOTICE.
"""Damaged or hostile files give an error or a warning, and soon.

Each case here once took minutes, or all the memory. None of them is near
what a real design holds; the limits are in fysa/limits.py.
"""
import time

import numpy as np
import pytest
import shapely


@pytest.fixture(autouse=True)
def soon():
    start = time.monotonic()
    yield
    assert time.monotonic() - start < 20.0


def test_deep_stack_is_one_that_windows_takes():
    from fysa.geometry import deep_stack
    assert deep_stack._STACK_BYTES < 256 << 20


def test_outline_with_thousands_of_equal_teeth():
    # GEOS goes one call deeper for each tooth, which ended the program.
    from fysa.geometry.deep_stack import simplify
    n = 10_000
    comb = np.c_[np.arange(n * 2) * 1.0, np.tile([10.0, 20.0], n)]
    teeth = shapely.Polygon(np.r_[[[0.0, 0.0]], comb, [[n * 2 - 1.0, 0.0]]])
    assert simplify(teeth, 0.05).area == pytest.approx(teeth.area)
    assert simplify(np.array([teeth, None]), 0.05)[1] is None


def test_control_characters_are_written_out():
    from fysa.cli import _shown
    assert _shown("U1\x1b[2J\x9b\ta\n") == "U1\\x1b[2J\\x9b\ta\n"


def test_workers_do_not_import_from_the_current_folder(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    (tmp_path / "fysa.py").write_text("raise SystemExit('planted')")
    (tmp_path / "multiprocessing.py").write_text("raise SystemExit('planted')")
    root = Path(__file__).parents[1]
    for safe in ({}, {"PYTHONSAFEPATH": "1"}):      # also when FYSA starts FYSA
        env = {k: v for k, v in os.environ.items() if k != "PYTHONSAFEPATH"} | safe
        out = subprocess.run([sys.executable, str(root / "FYSA.py"), "--help"],
                             cwd=tmp_path, env=env, capture_output=True, text=True)
        assert out.returncode == 0, out.stderr

@pytest.mark.parametrize("text, value", [("10 mOhms", 0.01), ("1.5 mOhm", 0.0015), ("3V3", 3.3)])
def test_value_with_a_spelt_out_unit(text, value):
    from fysa.units import parse_si_value
    assert parse_si_value(text) == pytest.approx(value)


@pytest.mark.parametrize("line, plain", [
    (b"DocumentPath=sheet.SchDoc", True),
    (b"DocumentPath=..\\lib\\sheet.SchDoc", True),
    (b"OutputPath=\\\\srv\\out", True),
    (b"DocumentPath=\\\\srv\\x\\sheet.SchDoc", False),
    (b"documentpath = //srv/x/sheet.schdoc", False),
    (b"DocumentPath=\\??\\UNC\\srv\\x\\sheet.SchDoc", False),
])
def test_early_read_only_of_projects_without_network_sheets(tmp_path, monkeypatch, line, plain):
    import sys

    from fysa.importers.altium.extract import _cold_board_hint
    monkeypatch.delitem(sys.modules, "altium_monkey", raising=False)
    project = tmp_path / "a.PrjPcb"
    project.write_bytes(b"[Document1]\r\nDocumentPath=a.PcbDoc\r\n[Document2]\r\n" + line)
    hint = _cold_board_hint(project, None, False)
    assert hint == (tmp_path / "a.PcbDoc" if plain else None)
