"""Build the measured reference files in this folder from the scikit-rf examples.

  git clone https://github.com/scikit-rf/scikit-rf
  pip install numpy scikit-rf
  python make_reference.py path/to/scikit-rf [output folder]

The measurements are scikit-rf's (BSD 3-Clause, see ../LICENSE), in
doc/source/examples/networktheory. They include the SMA connectors. This
script removes them with scikit-rf's IEEE 370 2x-thru de-embedding
(IEEEP370_SE_NZC_2xThru; IEEE Std 370-2020, Annex on 2x-thru de-embedding),
using each board's own 100 mm line as the 2x-thru: that takes away a connector
and 50 mm of line from each end. What is left is

* the two 20 mm stepped sections of MSL_Stepped_140 (stepped_dut.s2p), and
* 100 mm of plain line out of each 200 mm line, from which the propagation
  constant and the characteristic impedance follow (lines_measured.csv).

Everything stays referenced to 50 ohm.
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import skrf as rf  # ty: ignore[unresolved-import]  (not a FYSA dependency: this script is run by hand)
from skrf.calibration.deembedding import IEEEP370_SE_NZC_2xThru  # ty: ignore[unresolved-import]

C0 = 299792458.0
REPO = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).parent
SRC = REPO / "doc" / "source" / "examples" / "networktheory"
TDR = SRC / "tdr_measurement_vs_simulation" / "measurement"
COMMIT = "2f22cb27d9b3b4b7cbdd0aa6d65b2924672184d9"
LENGTH_M = 0.1                 # line left after de-embedding
STEP_FMAX = 5e9                # above this the two ports stop agreeing, see power_kept() below
# name -> (2x-thru file, 200 mm line file)
LINES = {"msl_2018": (TDR / "P1-MSL_Thru_100-P2.s2p", TDR / "P1-MSL_Thru_200-P2.s2p"),
         "msl_2017": (SRC / "MSL100.s2p", SRC / "MSL200.s2p"),
         "gcpw_2017": (SRC / "CPWG100.s2p", SRC / "CPWG200.s2p")}
STEPPED = TDR / "P1-MSL_Stepped_140-P2.s2p"


def deembed(thru: Path, dut: Path) -> rf.Network:
    return IEEEP370_SE_NZC_2xThru(dummy_2xthru=rf.Network(str(thru)), name="2xthru").deembed(
        rf.Network(str(dut)))


def line_constants(net: rf.Network):
    """Effective Dk, loss (dB/cm) and characteristic impedance of a uniform
    line from its ABCD matrix: cosh(gamma l) = (A + D) / 2, Zc = sqrt(B / C)."""
    a = net.a
    g = np.arccosh((a[:, 0, 0] + a[:, 1, 1]) / 2)
    guide = -np.unwrap(np.angle(net.s[:, 1, 0]))        # picks the branch of arccosh
    up = g.imag + 2 * np.pi * np.round((guide - g.imag) / (2 * np.pi))
    down = -g.imag + 2 * np.pi * np.round((guide + g.imag) / (2 * np.pi))
    beta_l = np.where(abs(up - guide) < abs(down - guide), up, down)
    eeff = (beta_l * C0 / (2 * np.pi * net.f * LENGTH_M)) ** 2
    loss = abs(g.real) * 20 / np.log(10) / (LENGTH_M * 100)
    zc = np.sqrt(a[:, 0, 1] / a[:, 1, 0])
    return eeff, loss, np.where(zc.real < 0, -zc, zc).real


def medians(f, y, grid, half_width_hz=40e6):
    """Median of *y* in a window around each grid frequency: the de-embedded
    line's constants are noisy where the line is a multiple of a half wave."""
    return np.array([np.median(y[abs(f - g) <= half_width_hz]) for g in grid])


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


grid = np.arange(0.1e9, 8.0001e9, 0.1e9)
cols, header = [grid / 1e9], ["freq_GHz"]
for name, (thru, long_line) in LINES.items():
    d = deembed(thru, long_line)
    for label, y in zip(("eeff", "loss_dB_per_cm", "z_ohm"), line_constants(d), strict=True):
        cols.append(medians(d.f, y, grid))
        header.append(f"{name}_{label}")
np.savetxt(OUT / "lines_measured.csv", np.column_stack(cols), delimiter=",", header=",".join(header),
           comments="", fmt=["%.1f"] + ["%.5f"] * (len(cols) - 1))

step = deembed(LINES["msl_2018"][0], STEPPED)
keep = (step.f >= 10e6 - 1) & (step.f <= STEP_FMAX + 1) & (np.round(step.f / 1e6) % 10 == 0)
f, s = step.f[keep], step.s[keep]
with open(OUT / "stepped_dut.s2p", "w", newline="\n") as fh:
    fh.write("! 20 mm x 8 mm then 20 mm x 1 mm microstrip, 1.5 mm FR-4, 50 um copper\n"
             "! Measured by the scikit-rf developers (BSD 3-Clause), Anritsu MS46524B, 19 Feb 2018\n"
             "! Connectors and 50 mm of 3 mm line each side removed by IEEE 370 2x-thru de-embedding\n"
             "! Port 1 is the 8 mm end. Reference impedance 50 ohm.\n"
             "# GHz S RI R 50\n! freq  S11  S21  S12  S22\n")
    for i in range(len(f)):
        v = [s[i, 0, 0], s[i, 1, 0], s[i, 0, 1], s[i, 1, 1]]
        fh.write(f"{f[i] / 1e9:.3f} " + " ".join(f"{x.real:.6f} {x.imag:.6f}" for x in v) + "\n")

sv = np.linalg.svd(s, compute_uv=False)[:, 0]


def power_kept(lo: float, hi: float) -> dict:
    """Smallest share of the power sent into each port that comes back out of
    either port, between *lo* and *hi*. A low-loss line keeps nearly all of
    it, and the same from both ends."""
    k = (step.f >= lo) & (step.f <= hi)
    p = abs(step.s[k]) ** 2
    return {"into_8mm_end": round(float((p[:, 0, 0] + p[:, 1, 0]).min()), 3),
            "into_1mm_end": round(float((p[:, 1, 1] + p[:, 0, 1]).min()), 3)}


meta = {
    "source": {"repository": "https://github.com/scikit-rf/scikit-rf", "commit": COMMIT,
               "licence": "BSD-3-Clause", "instrument": "Anritsu MS46524B",
               "measured": {"msl_2018 and stepped": "2018-02-19", "msl_2017 and gcpw_2017": "2017-03-21"},
               "files_sha256": {str(p.relative_to(REPO)).replace("\\", "/"): sha(p)
                                for p in sorted({STEPPED, *[q for v in LINES.values() for q in v]})}},
    "geometry_mm_as_stated_by_the_examples": {
        "stepped_2018": {"height": 1.5, "copper": 0.05, "feed_width": 3.0,
                         "sections_length_width": [[20.0, 8.0], [20.0, 1.0]]},
        "msl_2017": {"height": 1.55, "copper": 0.05, "width": 3.0},
        "gcpw_2017": {"height": 1.55, "copper": 0.05, "width": 1.7, "gap_to_top_ground": 0.5}},
    "stepped_dut": {"frequency_GHz": [float(f[0] / 1e9), float(f[-1] / 1e9)], "points": int(len(f)),
                    "largest_singular_value": round(float(sv.max()), 4),
                    "max_abs_S21_minus_S12": round(float(abs(s[:, 1, 0] - s[:, 0, 1]).max()), 4),
                    "least_power_kept": {"0.01-5 GHz": power_kept(10e6, 5e9), "5-7 GHz": power_kept(5e9, 7e9)}},
}
(OUT / "reference.json").write_text(json.dumps(meta, indent=2) + "\n")
if __name__ == "__main__":
    print(json.dumps(meta, indent=2))
