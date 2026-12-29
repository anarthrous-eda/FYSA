"""The test files that one of several parallel CI jobs runs.

    uv run python packaging/ci_part.py 1 3     # the first of three parts

Run by .github/workflows/ci.yml. Every ``test_*.py`` under tests/ goes to
exactly one part, so a new test file is picked up without being listed
anywhere. The longest files are dealt out first, each to the part with the
least work so far.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# Seconds per file, only to keep the parts about equally long: a wrong or missing
# number never leaves a test out. Measured 2026-12-29 on two cores, files over
# 10 s; from `pytest -n 4 --dist loadfile --junitxml=times.xml`, whose times
# are summed over the tests of each file.
SECONDS = {
    "tests/test_solver3d_openems.py": 128,
    "tests/test_viewer.py": 118,
    "tests/test_ddr.py": 89,
    "tests/test_driver_setup.py": 67,
    "tests/test_plane_gap.py": 62,
    "tests/test_prelayout_supply.py": 54,
    "tests/test_channel_ber.py": 47,
    "tests/test_results_views.py": 47,
    "tests/test_example_board.py": 45,
    "tests/test_coupling.py": 39,
    "tests/test_solver2d.py": 39,
    "tests/test_targets_checks.py": 37,
    "tests/test_trace_props.py": 37,
    "tests/test_whatif_workspace.py": 34,
    "tests/test_prelayout_gui.py": 34,
    "tests/test_si_accurate.py": 33,
    "tests/test_whatif.py": 32,
    "tests/test_whatif_routing.py": 28,
    "tests/test_whatif_extraction_ui.py": 25,
    "tests/test_eye_mask_views.py": 25,
    "tests/test_crosscheck_2d.py": 18,
    "tests/test_live_theme.py": 18,
    "tests/test_sim_channel.py": 17,
    "tests/test_via_pads.py": 17,
    "tests/test_sim_noise.py": 17,
    "tests/test_prelayout.py": 16,
    "tests/test_prelayout_extras.py": 13,
    "tests/test_stackup_tab.py": 12,
    "tests/test_startup.py": 12,
    "tests/test_board_extraction.py": 12,
    "tests/test_bundles.py": 11,
    "tests/test_board_whatif_geometry.py": 11,
    "tests/test_update_ui.py": 11,
    "tests/test_project_versions.py": 10,
}
DEFAULT_SECONDS = 2


def test_files() -> list[str]:
    """Every test file, relative to the repository."""
    return sorted(p.relative_to(REPO).as_posix() for p in (REPO / "tests").rglob("test_*.py"))


def split(files: list[str], parts: int) -> list[list[str]]:
    """*files* dealt out to *parts* lists of about the same running time."""
    out: list[list[str]] = [[] for _ in range(parts)]
    load = [0.0] * parts
    for f in sorted(files, key=lambda f: (-SECONDS.get(f, DEFAULT_SECONDS), f)):
        i = load.index(min(load))
        out[i].append(f)
        load[i] += SECONDS.get(f, DEFAULT_SECONDS)
    return out


def main(part: int, parts: int) -> int:
    if not 1 <= part <= parts:
        raise SystemExit(f"There is no part {part} of {parts}.")
    print("\n".join(split(test_files(), parts)[part - 1]))
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]), int(sys.argv[2])))
