"""Make FYSA compute what was measured, and score it.

  python compare.py          compare, write fysa_*.{s2p,csv} and results.json
  python compare.py --fit    fit Dk and loss tangent on each board's 3 mm line,
                             write fit.json (then run make_board.py)

Run from the FYSA folder (or with it on PYTHONPATH). FYSA's numbers come from
its S-parameter export (`fysa.sim.channel.export_sparams`) on the boards in
this example, which is the path `FYSA sparams` and the Channels tab use.

The fit touches only the plain 3 mm line: Dk is set so FYSA's effective Dk
matches the measured mean over FIT_BAND, loss tangent so its loss does. The
stepped line and the coplanar line are predictions.
"""
from __future__ import annotations

import csv
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
C0 = 299792458.0
FIT_BAND = (0.5e9, 5.0e9)
BANDS = {"0.01-2 GHz": 2e9, "0.01-5 GHz": 5e9}
LENGTH_M = 0.1


def _fysa():
    from fysa.board import load_board
    from fysa.sim.channel import export_sparams
    from fysa.sim.touchstone import read_touchstone
    from fysa.viewer.copper import build_copper

    def load(path):
        # With its copper, as in the FYSA window and the command line: the
        # ground beside the coplanar line is read from it.
        board = load_board(path, use_cache=False)
        board.attach_copper(build_copper(board).shapes)
        return board
    return load, export_sparams, read_touchstone


def measured_lines() -> dict[str, np.ndarray]:
    with open(HERE / "lines_measured.csv", newline="") as fh:
        rows = list(csv.reader(fh))
    data = np.array(rows[1:], float)
    return {name: data[:, i] for i, name in enumerate(rows[0])}


def line_constants(f: np.ndarray, s: np.ndarray, z_ref: float = 50.0):
    """Effective Dk, loss (dB/cm) and characteristic impedance of a uniform
    line LENGTH_M long from its S-parameters, through the ABCD matrix:
    cosh(gamma l) = A, Zc = sqrt(B / C) (Pozar, Microwave Engineering,
    4th ed., table 4.1 and 4.2)."""
    s11, s12, s21, s22 = s[:, 0, 0], s[:, 0, 1], s[:, 1, 0], s[:, 1, 1]
    a = ((1 + s11) * (1 - s22) + s12 * s21) / (2 * s21)
    b = z_ref * ((1 + s11) * (1 + s22) - s12 * s21) / (2 * s21)
    c = ((1 - s11) * (1 - s22) - s12 * s21) / (2 * s21) / z_ref
    g = np.arccosh(a)
    guide = -np.unwrap(np.angle(s21))
    up = g.imag + 2 * np.pi * np.round((guide - g.imag) / (2 * np.pi))
    down = -g.imag + 2 * np.pi * np.round((guide + g.imag) / (2 * np.pi))
    beta_l = np.where(abs(up - guide) < abs(down - guide), up, down)
    eeff = (beta_l * C0 / (2 * np.pi * f * LENGTH_M)) ** 2
    loss = abs(g.real) * 20 / np.log(10) / (LENGTH_M * 100)
    zc = np.sqrt(b / c)
    return eeff, loss, np.where(zc.real < 0, -zc, zc).real


def fysa_line(board_path: Path, net: str, ports, f: np.ndarray):
    load_board, export_sparams, _ = _fysa()
    board = load_board(board_path)
    return line_constants(f, export_sparams(board, [net], ports, None, freqs=f).s)


def fit() -> dict:
    """Dk and loss tangent of each board from its 3 mm line alone."""
    import make_board
    m = measured_lines()
    f = m["freq_GHz"] * 1e9
    band = (f >= FIT_BAND[0]) & (f <= FIT_BAND[1])
    out = {}
    for key, col, name in (("stepped_2018", "msl_2018", "FR4_Stepped"), ("gcpw_2017", "msl_2017", "FR4_GCPW")):
        want_e, want_l = m[f"{col}_eeff"][band].mean(), m[f"{col}_loss_dB_per_cm"][band].mean()
        dk, df = 4.5, 0.02
        with tempfile.TemporaryDirectory() as tmp:
            for _ in range(4):               # eeff and loss are close to linear in Dk and Df
                make_board.main(tmp, {k: {"dk": dk, "df": df} for k in ("stepped_2018", "gcpw_2017")})
                e, l, _ = fysa_line(Path(tmp) / f"{name}.kicad_pcb", "L3_100MM", [("P1", "1"), ("P2", "1")], f)
                # Copper loss alone. Not 0: FYSA reads a loss tangent of 0 as "not given".
                make_board.main(tmp, {k: {"dk": dk, "df": 1e-6} for k in ("stepped_2018", "gcpw_2017")})
                _, l0, _ = fysa_line(Path(tmp) / f"{name}.kicad_pcb", "L3_100MM", [("P1", "1"), ("P2", "1")], f)
                e, l, l0 = e[band].mean(), l[band].mean(), l0[band].mean()
                dk = round(1 + (dk - 1) * (want_e - 1) / (e - 1), 4)
                df = round(df * (want_l - l0) / (l - l0), 5)
        out[key] = {"dk": dk, "df": df, "fitted_on": f"{col} 3 mm line, {FIT_BAND[0] / 1e9:g}-{FIT_BAND[1] / 1e9:g} GHz",
                    "fysa_copper_loss_share_of_measured_loss": round(float(l0 / want_l), 3)}
    return out


def rms(a: np.ndarray, b: np.ndarray, mask: np.ndarray) -> float:
    return float(np.sqrt(np.mean(abs(a - b)[mask] ** 2)))


def curves() -> dict:
    """FYSA's and the measured curves, as arrays, for any other metric."""
    load_board, export_sparams, read_touchstone = _fysa()
    ref = read_touchstone(HERE / "stepped_dut.s2p")
    stepped = load_board(ROOT / "FR4_Stepped.kicad_pcb")
    sim = export_sparams(stepped, ["STEP_8MM_1MM"], [("P3", "1"), ("P4", "1")], None, freqs=ref.freqs_hz)
    m = measured_lines()
    f = m["freq_GHz"] * 1e9
    lines = {"freq_hz": f}
    for col, name, net, ports in (("msl_2018", "FR4_Stepped", "L3_100MM", [("P1", "1"), ("P2", "1")]),
                                  ("msl_2017", "FR4_GCPW", "L3_100MM", [("P1", "1"), ("P2", "1")]),
                                  ("gcpw_2017", "FR4_GCPW", "GCPW_100MM", [("P3", "1"), ("P4", "1")])):
        e, l, z = fysa_line(ROOT / f"{name}.kicad_pcb", net, ports, f)
        lines[col] = {"fysa": {"eeff": e, "loss_dB_per_cm": l, "z_ohm": z},
                      "measured": {k: m[f"{col}_{k}"] for k in ("eeff", "loss_dB_per_cm", "z_ohm")}}
    return {"stepped": {"freq_hz": ref.freqs_hz, "measured": ref.s, "fysa": sim.s, "fysa_network": sim},
            "lines": lines}


def results(c: dict | None = None) -> dict:
    c = c or curves()
    st = c["stepped"]
    f, ms, fs = st["freq_hz"], st["measured"], st["fysa"]
    out: dict = {"fit": json.loads((HERE / "fit.json").read_text()), "stepped_line_rms_error": {}}
    for label, hi in BANDS.items():
        k = f <= hi + 1
        out["stepped_line_rms_error"][label] = {
            "S11": round(rms(fs[:, 0, 0], ms[:, 0, 0], k), 4), "S21": round(rms(fs[:, 1, 0], ms[:, 1, 0], k), 4),
            "S22": round(rms(fs[:, 1, 1], ms[:, 1, 1], k), 4),
            "S11_magnitude_only": round(rms(abs(fs[:, 0, 0]), abs(ms[:, 0, 0]), k), 4),
            "S21_magnitude_only": round(rms(abs(fs[:, 1, 0]), abs(ms[:, 1, 0]), k), 4)}
    # First |S21| minimum: where the two sections reflect most.
    k = f <= 3e9
    out["stepped_line_first_S21_minimum"] = {
        "fysa_GHz": round(float(f[k][np.argmin(abs(fs[k, 1, 0]))] / 1e9), 3),
        "measured_GHz": round(float(f[k][np.argmin(abs(ms[k, 1, 0]))] / 1e9), 3),
        "fysa_abs_S21": round(float(abs(fs[k, 1, 0]).min()), 4),
        "measured_abs_S21": round(float(abs(ms[k, 1, 0]).min()), 4)}
    lf = c["lines"]["freq_hz"]
    band = (lf >= FIT_BAND[0]) & (lf <= FIT_BAND[1])
    out["lines_mean_0.5-5GHz"] = {}
    for col in ("msl_2018", "msl_2017", "gcpw_2017"):
        d = c["lines"][col]
        out["lines_mean_0.5-5GHz"][col] = {
            who: {q: round(float(d[who][q][band].mean()), 4 if q == "loss_dB_per_cm" else 3)
                  for q in ("eeff", "loss_dB_per_cm", "z_ohm")} for who in ("fysa", "measured")}
    return out


def write(c: dict, r: dict) -> None:
    from fysa.sim.touchstone import write_touchstone
    write_touchstone(HERE / "fysa_stepped.s2p", c["stepped"]["fysa_network"])
    lf = c["lines"]["freq_hz"]
    cols, header = [lf / 1e9], ["freq_GHz"]
    for col in ("msl_2018", "msl_2017", "gcpw_2017"):
        for q in ("eeff", "loss_dB_per_cm", "z_ohm"):
            cols.append(c["lines"][col]["fysa"][q])
            header.append(f"{col}_{q}")
    np.savetxt(HERE / "fysa_lines.csv", np.column_stack(cols), delimiter=",", header=",".join(header),
               comments="", fmt=["%.1f"] + ["%.5f"] * (len(cols) - 1))
    (HERE / "results.json").write_text(json.dumps(r, indent=2) + "\n")


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    if "--fit" in sys.argv:
        found = fit()
        (HERE / "fit.json").write_text(json.dumps(found, indent=2) + "\n")
        print(json.dumps(found, indent=2))
    else:
        both = curves()
        res = results(both)
        write(both, res)
        print(json.dumps(res, indent=2))
