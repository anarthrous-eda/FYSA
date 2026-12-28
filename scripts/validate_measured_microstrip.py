"""FYSA against a measured microstrip: the 20 mm, 0.880 mm section between
two 2.941 mm lines of ExampleDesigns/Validation_FR4_Microstrip, 0.1 - 14 GHz.

    uv run python scripts/validate_measured_microstrip.py            # the tables
    uv run python scripts/validate_measured_microstrip.py --write    # and the plot and .s2p
    uv run --with scikit-rf python scripts/validate_measured_microstrip.py --closed-form

Prints the Markdown tables of the "Measured microstrip" section of
docs/validation.md. Paste them there when a model changes.

What is computed
----------------
* The board is loaded as a user would load it, and the net ``L90_STEP`` is
  turned into FYSA's own simulation circuit (``build_net_circuit``): three
  line sections with Z0 and effective Dk from the 2D field solver and, at the
  default settings, skin-effect loss with 1 um rms Hammerstad roughness and the
  Djordjevic-Sarkar wideband dielectric. Nothing is set by hand: Dk 4.849 and
  Df 0.0213 are the board file's, which were fitted on the separate 50 ohm
  line with a closed-form model, not with FYSA and not on this section.
* The narrow section's own two-port (its admittance block in that circuit)
  is referenced to FYSA's characteristic impedance of the 2.941 mm line, also
  taken from that circuit, complex and frequency dependent. That is the
  measurement's reference: a (multiline) TRL calibration references the
  S-parameters to the characteristic impedance of its line standards (R. B.
  Marks, "A multiline method of network analyzer calibration", IEEE Trans.
  MTT 39(7), 1991). With the same reference impedance ``Zr`` on both ports
  the pseudo-wave S-matrix is ``(Z - Zr)(Z + Zr)^-1``, here written with Y as
  ``(I - Zr Y)(I + Zr Y)^-1`` (R. B. Marks and D. F. Williams, "A general
  waveguide circuit theory", J. Res. NIST 97(5), 1992, sec. 3).
* Errors are the README's "Baseline to beat" definition
  (``reference/make_reference.py``): the RMS of ``|model - measured|`` over
  every measured point up to the band's top, on S11 (mean of S11 and S22)
  and S21 (mean of S21 and S12). The similarity score is
  ``fysa.validation.similarity``.

The two width steps are in the section, as the setting *Width steps and open
ends* puts them into any simulation. The row without dispersion turns the setting *Microstrip dispersion* off.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fysa.board import load_board  # noqa: E402
from fysa.sim.discontinuity import open_end_m, step_cl  # noqa: E402
from fysa.sim.netcircuit import build_net_circuit  # noqa: E402
from fysa.sim.settings import SimSettings  # noqa: E402
from fysa.sim.touchstone import Network, read_touchstone, write_touchstone  # noqa: E402
from fysa.validation.similarity import (  # noqa: E402
    rms_complex_error,
    similarity,
    similarity_tier,
)

EXAMPLE = ROOT / "ExampleDesigns" / "Validation_FR4_Microstrip"
REFERENCE = EXAMPLE / "reference"
BOARD = EXAMPLE / "FR4_Microstrip.kicad_pcb"
MEASURED = REFERENCE / "line_90ohm_step.s2p"
MEASURED_50 = REFERENCE / "line_50ohm_eeff_loss.csv"
NET = "L90_STEP"
WIDE_MM, NARROW_MM, LENGTH_MM = 2.941, 0.880, 20.0
BANDS = (("0.1 - 5 GHz", 5e9), ("0.1 - 10 GHz", 10e9), ("0.1 - 14 GHz", 14e9))
C0 = 299_792_458.0
NP_TO_DB = 20.0 / np.log(10.0)


@dataclass(frozen=True)
class Section:
    """FYSA's narrow section over frequency."""
    freqs_hz: np.ndarray
    s: np.ndarray               # (F, 2, 2), referenced to z_ref
    z_ref: np.ndarray           # (F,) FYSA's Zc of the wide line
    z_narrow: np.ndarray        # (F,) FYSA's Zc of the narrow line
    gamma_wide: np.ndarray      # (F,) propagation constants (1/m)
    gamma_narrow: np.ndarray


def load_measured() -> Network:
    return read_touchstone(MEASURED)


def means(s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``(S11, S21)`` as the baseline takes them: each the mean of the two
    directions."""
    return (s[:, 0, 0] + s[:, 1, 1]) / 2.0, (s[:, 1, 0] + s[:, 0, 1]) / 2.0


def _line_constants(y: np.ndarray, length_m: float, freqs_hz: np.ndarray, eps_guess: float
                    ) -> tuple[np.ndarray, np.ndarray]:
    """``(Zc, gamma)`` of a uniform line from its two-port admittance:
    ``Y11 = coth(gl) / Zc`` and ``Y12 = -csch(gl) / Zc``, so ``Zc^-2 = Y11^2
    - Y12^2`` and ``cosh(gl) = -Y11 / Y12``. The branch of ``gl`` is the one
    nearest the phase of a line of effective Dk *eps_guess*."""
    yc = np.sqrt(y[:, 0, 0] ** 2 - y[:, 0, 1] ** 2)
    yc = np.where(yc.real < 0, -yc, yc)
    gl = np.arccosh(-y[:, 0, 0] / y[:, 0, 1])
    gl = np.where(gl.real < 0, -gl, gl)
    guess = 2.0 * np.pi * freqs_hz * np.sqrt(eps_guess) / C0 * length_m
    # arccosh gives the phase folded into 0..pi: unfold it next to the guess.
    k = np.round((guess - gl.imag) / (2.0 * np.pi))
    up = gl.imag + 2.0 * np.pi * k
    k2 = np.round((guess + gl.imag) / (2.0 * np.pi))
    down = -gl.imag + 2.0 * np.pi * k2
    phase = np.where(np.abs(up - guess) <= np.abs(down - guess), up, down)
    return 1.0 / yc, (gl.real + 1j * phase) / length_m


def fysa_section(freqs_hz: np.ndarray, settings: SimSettings | None = None, *,
                 real_reference: bool = False, board=None) -> Section:
    """FYSA's S-parameters of the narrow section, referenced to its own
    2.941 mm line (see the module docstring). ``real_reference`` uses that
    line's lossless Z0 instead of the complex characteristic impedance."""
    board = board if board is not None else load_board(BOARD, use_cache=False)
    nc = build_net_circuit(board, [NET], settings=settings or SimSettings(), depth=0,
                           include_pins=False)
    lines = nc.graph.lines
    widths = [round(p.width_mm, 4) for p in lines]
    if sorted(widths) != sorted([WIDE_MM, NARROW_MM, WIDE_MM]) or nc.graph.coupled:
        raise RuntimeError(f"{NET} is not wide / narrow / wide lines: {widths}")
    i_narrow, i_wide = widths.index(NARROW_MM), widths.index(WIDE_MM)
    if abs(lines[i_narrow].length_mm - LENGTH_MM) > 1e-6:
        raise RuntimeError(f"narrow section is {lines[i_narrow].length_mm} mm long")
    # build_net_circuit adds one admittance block per line, in the lines' order.
    f = np.asarray(freqs_hz, float)
    y_narrow = nc.circuit.blocks[i_narrow].y(f)
    y_wide = nc.circuit.blocks[i_wide].y(f)
    from fysa.solver2d.board_xsec import trace_impedance
    layer = lines[i_narrow].layer_id
    ti_wide = trace_impedance(board.stackup, layer, WIDE_MM)
    ti_narrow = trace_impedance(board.stackup, layer, NARROW_MM)
    z_wide, g_wide = _line_constants(y_wide, lines[i_wide].length_mm * 1e-3, f,
                                     ti_wide.eps_eff)
    z_narrow, g_narrow = _line_constants(y_narrow, LENGTH_MM * 1e-3, f, ti_narrow.eps_eff)
    z_ref = np.full(f.size, ti_wide.z0, complex) if real_reference else z_wide
    if (settings or SimSettings()).steps:
        y_narrow = with_steps(y_narrow, f, board.stackup.layer(layer), ti_wide)
    eye = np.eye(2)
    zy = z_ref[:, None, None] * y_narrow
    # (I - Zr Y)(I + Zr Y)^-1; the two factors commute.
    s = np.linalg.solve(eye + zy, eye - zy)
    return Section(f, s, z_ref, z_narrow, g_wide, g_narrow)


def with_steps(y: np.ndarray, freqs_hz: np.ndarray, layer, wide) -> np.ndarray:
    """The narrow section's admittance *y* with FYSA's model of the width
    step at each end: C on the wide side, then L in series."""
    h, dk = layer.below.thickness_mm * 1e-3, layer.below.dk
    c_open = open_end_m(WIDE_MM * 1e-3, h, dk, wide.eps_eff) * wide.c_pf_per_mm * 1e-9
    c_f, l_h = step_cl(WIDE_MM * 1e-3, NARROW_MM * 1e-3, h, dk, c_open)
    jw, eye = 2j * np.pi * freqs_hz[:, None, None], np.eye(2)
    return np.linalg.inv(np.linalg.inv(y) + jw * l_h * eye) + jw * c_f * eye


def band_errors(freqs_hz: np.ndarray, s: np.ndarray, measured: np.ndarray
                ) -> dict[str, tuple[float, float]]:
    """``{band: (S11 RMS error, S21 RMS error)}`` by the baseline's definition."""
    a11, a21 = means(s)
    m11, m21 = means(measured)
    return {name: (rms_complex_error(a11, m11, freqs_hz, f_max_hz=hi),
                   rms_complex_error(a21, m21, freqs_hz, f_max_hz=hi))
            for name, hi in BANDS}


def band_similarity(freqs_hz: np.ndarray, s: np.ndarray, measured: np.ndarray
                    ) -> dict[str, tuple[float, float]]:
    """``{band: (SPS of S11, SPS of S21)}`` in percent, on the same means."""
    a11, a21 = means(s)
    m11, m21 = means(measured)
    return {name: (similarity(freqs_hz, a11, m11, f_max_hz=hi),
                   similarity(freqs_hz, a21, m21, f_max_hz=hi))
            for name, hi in BANDS}


def magnitude_errors(freqs_hz: np.ndarray, s: np.ndarray, measured: np.ndarray
                     ) -> dict[str, tuple[float, float]]:
    """RMS of the difference of the magnitudes only (phase ignored)."""
    a11, a21 = means(s)
    m11, m21 = means(measured)
    out = {}
    for name, hi in BANDS:
        k = freqs_hz <= hi
        out[name] = (float(np.sqrt(np.mean((abs(a11) - abs(m11))[k] ** 2))),
                     float(np.sqrt(np.mean((abs(a21) - abs(m21))[k] ** 2))))
    return out


def phase_deg(s21: np.ndarray) -> np.ndarray:
    """Unwrapped phase lag of S21 (degrees, growing with frequency)."""
    return -np.degrees(np.unwrap(np.angle(s21)))


def baseline() -> dict[str, tuple[float, float]]:
    """The closed-form baseline of reference.json."""
    ref = json.loads((REFERENCE / "reference.json").read_text(encoding="utf-8"))
    pred = ref["closed_form_baseline"]["prediction_of_90ohm_line"]
    return {name: (pred[name.replace(" - ", "-")]["S11_rms_error"],
                   pred[name.replace(" - ", "-")]["S21_rms_error"]) for name, _ in BANDS}


def measured_50ohm() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(f, effective Dk, loss dB/cm)`` measured on the 2.941 mm line."""
    with open(MEASURED_50, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return (np.array([float(r["freq_GHz"]) for r in rows]) * 1e9,
            np.array([float(r["eeff"]) for r in rows]),
            np.array([float(r["loss_dB_per_cm"]) for r in rows]))


def closed_form(freqs_hz: np.ndarray, dispersion: bool):
    """The baseline's closed-form model (scikit-rf ``MLine``, as
    ``reference/make_reference.py``), with Kirschning-Jansen dispersion on or
    off; Dk and Df are reference.json's rounded fit. Needs scikit-rf."""
    import importlib
    rf = importlib.import_module("skrf")       # optional: not a FYSA dependency
    ref = json.loads((REFERENCE / "reference.json").read_text(encoding="utf-8"))
    dk, df = (ref["closed_form_baseline"][k] for k in ("dk_1GHz", "df_1GHz"))

    def line(width_m):
        m = rf.media.MLine(rf.Frequency.from_f(freqs_hz, unit="hz"), w=width_m, h=1.55e-3,
                           t=35e-6, ep_r=dk, tand=df, rho=1.72e-8, rough=0,
                           model="hammerstadjensen",
                           disp="kirschningjansen" if dispersion else "none",
                           diel="djordjevicsvensson", f_epr_tand=1e9)
        return m.gamma, m.z0_characteristic

    _, z50 = line(WIDE_MM * 1e-3)
    g, z = line(NARROW_MM * 1e-3)
    r = (z - z50) / (z + z50)
    p = np.exp(-g * LENGTH_MM * 1e-3)
    d = 1 - (r * p) ** 2
    s11, s21 = r * (1 - p ** 2) / d, p * (1 - r ** 2) / d
    s = np.empty((freqs_hz.size, 2, 2), complex)
    s[:, 0, 0] = s[:, 1, 1] = s11
    s[:, 0, 1] = s[:, 1, 0] = s21
    return s


def filling_factor(board) -> float:
    """``eps_r (eps_eff - 1) / (eps_eff (eps_r - 1))`` of the 2.941 mm line:
    the factor on the substrate's loss tangent in a microstrip's dielectric
    attenuation (D. M. Pozar, Microwave Engineering, 4th ed., sec. 3.8, eq.
    3.198), from FYSA's own static effective Dk and the board's Dk."""
    from fysa.solver2d.board_xsec import trace_impedance
    ref = json.loads((REFERENCE / "reference.json").read_text(encoding="utf-8"))
    er = ref["closed_form_baseline"]["dk_1GHz"]
    layer = next(p.layer_id for p in build_net_circuit(
        board, [NET], depth=0, include_pins=False).graph.lines)
    ee = trace_impedance(board.stackup, layer, WIDE_MM).eps_eff
    return er * (ee - 1.0) / (ee * (er - 1.0))


def _row(label: str, e: dict[str, tuple[float, float]], digits: int = 3) -> str:
    cells = " | ".join(f"{e[n][0]:.{digits}f} | {e[n][1]:.{digits}f}" for n, _ in BANDS)
    return f"| {label} | {cells} |"


def _header(first: str) -> list[str]:
    return [f"| {first} | " + " | ".join(f"S11, {n} | S21, {n}" for n, _ in BANDS) + " |",
            "|---|" + "---|" * (2 * len(BANDS))]


def report(with_closed_form: bool = False) -> str:
    net = load_measured()
    f, meas = net.freqs_hz, net.s
    board = load_board(BOARD, use_cache=False)
    default = fysa_section(f, board=board)
    out: list[str] = []

    out += ["RMS complex error against the measurement (lower is better):", ""]
    out += _header("Model")
    out.append(_row("Closed-form baseline (with dispersion)", baseline()))
    out.append(_row("**FYSA, default settings**", band_errors(f, default.s, meas)))
    variants = (
        ("FYSA, no width steps", fysa_section(f, SimSettings(steps=False), board=board)),
        ("FYSA, smooth copper", fysa_section(f, SimSettings(roughness_um=0.0), board=board)),
        ("FYSA, dispersion off", fysa_section(f, SimSettings(dispersion=False), board=board)),
        ("FYSA, lossless", fysa_section(f, SimSettings(losses=False), board=board)),
        ("FYSA, real reference impedance", fysa_section(f, board=board, real_reference=True)),
    )
    for label, sec in variants:
        out.append(_row(label, band_errors(f, sec.s, meas)))
    if with_closed_form:
        for label, disp in (("Closed form recomputed, with dispersion", True),
                            ("Closed form recomputed, dispersion off", False)):
            out.append(_row(label, band_errors(f, closed_form(f, disp), meas)))
    out += ["", "FYSA, magnitudes only (RMS of the difference of |S|):", ""]
    out += _header("Model")
    out.append(_row("FYSA, default settings", magnitude_errors(f, default.s, meas)))

    out += ["", "S-parameters similarity (percent, f_norm 1 GHz, both directions):", ""]
    out += _header("Model")
    sps = band_similarity(f, default.s, meas)
    out.append(_row("FYSA, default settings", sps, 1))
    out.append("| Tier | " + " | ".join(
        f"{similarity_tier(sps[n][0])} | {similarity_tier(sps[n][1])}" for n, _ in BANDS) + " |")
    if with_closed_form:
        out.append(_row("Closed form recomputed, with dispersion",
                        band_similarity(f, closed_form(f, True), meas), 1))

    out += ["", "Where the error comes from. Phase lag of S21 (degrees):", "",
            "| Frequency | Measured | FYSA | FYSA short by |", "|---|---|---|---|"]
    pm, pf = phase_deg(means(meas)[1]), phase_deg(means(default.s)[1])
    for ghz in (1, 2, 5, 10, 14):
        i = int(np.argmin(abs(f - ghz * 1e9)))
        out.append(f"| {ghz} GHz | {pm[i]:.1f} | {pf[i]:.1f} | "
                   f"{pm[i] - pf[i]:.1f} ({100 * (1 - pf[i] / pm[i]):.1f} %) |")

    f50, e50, l50 = measured_50ohm()
    w = 2.0 * np.pi * f
    e_fysa = (default.gamma_wide.imag * C0 / w) ** 2
    l_fysa = default.gamma_wide.real * NP_TO_DB / 100.0
    out += ["", "The 2.941 mm line on its own (the line Dk and Df were fitted on):", "",
            "| Frequency | Effective Dk, measured | FYSA | Loss dB/cm, measured | FYSA |",
            "|---|---|---|---|---|"]
    for ghz in (1, 2, 5, 10, 14):
        i = int(np.argmin(abs(f - ghz * 1e9)))
        j = int(np.argmin(abs(f50 - ghz * 1e9)))
        out.append(f"| {ghz} GHz | {e50[j]:.3f} | {e_fysa[i]:.3f} | {l50[j]:.3f} | "
                   f"{l_fysa[i]:.3f} |")
    i1 = int(np.argmin(abs(f - 1e9)))
    out += ["", f"FYSA at 1 GHz: wide line {default.z_ref[i1].real:.2f} ohm, narrow line "
                f"{default.z_narrow[i1].real:.2f} ohm."]
    smooth = variants[1][1]
    out.append(f"FYSA loss of the wide line at 1 GHz with smooth copper: "
               f"{smooth.gamma_wide.real[i1] * NP_TO_DB / 100.0:.3f} dB/cm.")
    out.append(f"Share of the wide line's field in the dielectric, as the loss tangent "
               f"should be weighted: {filling_factor(board):.3f}.")
    return "\n".join(out)


def write_outputs() -> None:
    """The plot and FYSA's S-parameters, into the example's reference folder."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from fysa.plot_style import LIGHT, style_axes

    net = load_measured()
    f, meas = net.freqs_hz, net.s
    sec = fysa_section(f)
    write_touchstone(
        REFERENCE / "fysa_line_90ohm_step.s2p",
        Network(freqs_hz=f, s=sec.s, z0=np.full(2, 50.0)),
        port_names=["narrow section, end 1", "narrow section, end 2"],
        comments=["FYSA's model of the 20 mm x 0.880 mm microstrip of line_90ohm_step.s2p",
                  "Written by scripts/validate_measured_microstrip.py --write",
                  "REFERENCE IMPEDANCE IS FYSA'S 2.941 mm LINE ITSELF (complex), NOT 50 OHM.",
                  "'R 50' below is a placeholder, as in the measured file."])

    g = f / 1e9
    a11, a21 = means(sec.s)
    m11, m21 = means(meas)
    c_meas, c_fysa = LIGHT.colours[0], LIGHT.colours[1]
    fig, axes = plt.subplots(2, 2, figsize=(11, 7), dpi=130, sharex=True)
    panels = (
        (axes[0, 0], abs(m11), abs(a11), "|S11|"),
        (axes[0, 1], abs(m21), abs(a21), "|S21|"),
        (axes[1, 0], phase_deg(m21), phase_deg(a21), "Phase lag of S21 (degrees)"),
    )
    for ax, ym, yf, title in panels:
        ax.plot(g, ym, color=c_meas, lw=1.8, label="Measured")
        ax.plot(g, yf, color=c_fysa, lw=1.8, ls="--", label="FYSA")
        ax.set_title(title, loc="left")
        style_axes(ax, LIGHT)
    ax = axes[1, 1]
    ax.plot(g, abs(a11 - m11), color=LIGHT.colours[2], lw=1.8, label="S11")
    ax.plot(g, abs(a21 - m21), color=LIGHT.colours[3], lw=1.8, ls="--", label="S21")
    ax.set_title("|FYSA - measured|, complex", loc="left")
    style_axes(ax, LIGHT)
    for ax in axes[1]:
        ax.set_xlabel("Frequency (GHz)")
    for ax in (axes[0, 0], axes[1, 1]):
        leg = ax.legend(frameon=False, fontsize=8.5)
        for t in leg.get_texts():
            t.set_color(LIGHT.text)
    axes[0, 0].set_xlim(0, 14)
    fig.suptitle("20 mm x 0.880 mm microstrip between 2.941 mm lines, bare 1.6 mm FR-4: "
                 "FYSA (default settings) and measurement", color=LIGHT.text, fontsize=11,
                 x=0.02, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    fig.savefig(REFERENCE / "fysa_vs_measured.png")
    plt.close(fig)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--write", action="store_true",
                   help="also write reference/fysa_vs_measured.png and "
                        "reference/fysa_line_90ohm_step.s2p")
    p.add_argument("--closed-form", action="store_true",
                   help="also recompute the closed-form baseline with and without "
                        "dispersion (needs scikit-rf)")
    args = p.parse_args()
    print(report(args.closed_form))
    if args.write:
        write_outputs()
        print(f"\nWrote {REFERENCE / 'fysa_vs_measured.png'} and "
              f"{REFERENCE / 'fysa_line_90ohm_step.s2p'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
