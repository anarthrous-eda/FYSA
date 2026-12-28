"""Make FYSA compute what was measured on Antmicro's board, and score it.

  python compare.py          write fysa_*.s2p / .s1p and results.json

Run from the FYSA folder (or with it on PYTHONPATH). FYSA reads the KiCad
board as any other and its numbers come from its S-parameter export
(`fysa.sim.channel.export_sparams`), the path `FYSA sparams` uses. Nothing is
fitted: Dk 4.18 and loss tangent 0.02 are the board's own stackup entries,
and the solder mask's Dk is FYSA's default (the board gives none).

The measurements (`*_vna.csv`, Antmicro, Apache-2.0) are one-port S11 at the
SMA connector, 0.2 - 6 GHz. The connector and its launch are in them and not
in FYSA's result, so magnitudes and resonance frequencies are compared, and
the complex error is given for the record only.

The board's copper is loaded, as it is in the FYSA window and the command
line. FYSA needs it to see that the plane is cut away under each SMA
connector's signal pad: without it the pad becomes a wide line 0.12 mm over a
plane that is not there. *Model surface pads* is off in the tables, because
the connector's own launch is not modelled; `curves(pads=True)` gives the
result with it on.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
BOARD = HERE.parent / "SI_Test_Board.kicad_pcb"
# case -> (net, ports (the first is the one compared), window holding the stub's first resonance)
STUBS = {"stub_short": ("Net-(J10-Pad1)", [("J9", "1"), ("J10", "1")], (3.0e9, 6.0e9)),
         "stub_long": ("Net-(J7-Pad1)", [("J7", "1"), ("J8", "1")], (1.0e9, 3.0e9))}
MEANDERS = {"meander_loose": ("unconnected-(J21-Pad1)", [("J21", "1")]),
            "meander_tight": ("unconnected-(J22-Pad1)", [("J22", "1")])}
BANDS = {"0.2-3 GHz": 3e9, "0.2-6 GHz": 6e9}


def measured(case: str) -> tuple[np.ndarray, np.ndarray]:
    d = np.loadtxt(HERE / f"{case}_vna.csv", delimiter=",", skiprows=1)
    return d[:, 0] * 1e6, d[:, 1] + 1j * d[:, 2]


def rms(a: np.ndarray, b: np.ndarray, mask: np.ndarray) -> float:
    return float(np.sqrt(np.mean(abs(a - b)[mask] ** 2)))


def peak(f: np.ndarray, s: np.ndarray, window: tuple[float, float]) -> tuple[float, float]:
    k = (f >= window[0]) & (f <= window[1])
    i = int(np.argmax(abs(s[k])))
    return float(f[k][i] / 1e9), float(abs(s[k][i]))


def delay_ps(f: np.ndarray, s: np.ndarray, f_max: float = 3e9) -> float:
    """One-way delay of an open-ended line from the slope of its S11 phase."""
    k = f <= f_max
    slope = np.polyfit(f[k], np.unwrap(np.angle(s[k])), 1)[0]
    return float(-slope / (2 * np.pi) / 2 * 1e12)


def curves(board_path: Path = BOARD, pads: bool = False, copper: bool = True) -> dict:
    """FYSA's and the measured curves, as arrays, for any other metric.
    *pads*: with the surface-pad model (see the top of this file)."""
    from fysa.board import load_board
    from fysa.sim.channel import export_sparams
    from fysa.sim.settings import SimSettings
    from fysa.viewer.copper import build_copper
    board = load_board(board_path, use_cache=False)
    if copper:
        board.attach_copper(build_copper(board).shapes)
    out = {}
    for case, (net, ports, *_) in {**STUBS, **MEANDERS}.items():
        f, m = measured(case)
        sim = export_sparams(board, [net], ports, None, freqs=f,
                             settings=SimSettings(pads=pads))
        out[case] = {"freq_hz": f, "measured_s11": m, "fysa": sim.s, "fysa_network": sim}
    return out


def links_fitted() -> dict:
    """The stubs with R3 and R4 read as fitted: what FYSA makes of the board
    as Antmicro drew it, where a field and not KiCad's own mark says "DNP"."""
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / BOARD.name
        p.write_text(BOARD.read_text(encoding="utf-8").replace("(attr smd dnp)", "(attr smd)"),
                     encoding="utf-8")
        return curves(p)


def results(c: dict | None = None, shorted: dict | None = None) -> dict:
    c = c or curves()
    shorted = shorted or links_fitted()
    out: dict = {"stubs": {}, "meanders": {}}
    for case, (_net, ports, window) in STUBS.items():
        f, m, s = c[case]["freq_hz"], c[case]["measured_s11"], c[case]["fysa"]
        fm, am = peak(f, m, window)
        r = {"measured_resonance_GHz": round(fm, 3), "measured_abs_S11_at_resonance": round(am, 3), "ports": {}}
        for i, (part, _pin) in enumerate(ports):
            ff, af = peak(f, s[:, i, i], window)
            r["ports"][part] = {
                "fysa_resonance_GHz": round(ff, 3), "resonance_error_percent": round(100 * (ff / fm - 1), 1),
                "fysa_abs_S11_at_resonance": round(af, 3),
                "abs_S11_rms_error": {b: round(rms(abs(s[:, i, i]), abs(m), f <= hi + 1), 4)
                                      for b, hi in BANDS.items()},
                "complex_S11_rms_error_connector_not_removed": {
                    b: round(rms(s[:, i, i], m, f <= hi + 1), 4) for b, hi in BANDS.items()}}
        low = f <= 0.5e9
        r["abs_S11_below_0.5GHz"] = {
            "measured": round(float(abs(m[low]).mean()), 3),
            "fysa": round(float(abs(s[low, 0, 0]).mean()), 3),
            "fysa_with_R3_R4_fitted": round(float(abs(shorted[case]["fysa"][low, 0, 0]).mean()), 3)}
        out["stubs"][case] = r
    for case in MEANDERS:
        f, m, s = c[case]["freq_hz"], c[case]["measured_s11"], c[case]["fysa"][:, 0, 0]
        out["meanders"][case] = {
            "measured_delay_ps_with_connector": round(delay_ps(f, m), 1), "fysa_delay_ps": round(delay_ps(f, s), 1),
            "measured_abs_S11_max": round(float(abs(m).max()), 3), "measured_abs_S11_min": round(float(abs(m).min()), 3),
            "fysa_abs_S11_min": round(float(abs(s).min()), 3)}
    return out


def write(c: dict, r: dict) -> None:
    from fysa.sim.touchstone import write_touchstone
    for case, d in c.items():
        n = d["fysa_network"].n_ports
        write_touchstone(HERE / f"fysa_{case}.s{n}p", d["fysa_network"])
    (HERE / "results.json").write_text(json.dumps(r, indent=2) + "\n")


if __name__ == "__main__":
    both = curves()
    res = results(both)
    write(both, res)
    print(json.dumps(res, indent=2))
