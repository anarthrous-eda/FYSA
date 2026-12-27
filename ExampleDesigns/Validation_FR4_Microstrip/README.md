# Validation: FR-4 microstrip lines, 0.1 - 14 GHz

Two boards of bare 1.6 mm FR-4 microstrip made by JLCPCB, measured by Ziad
Hatab (Graz University of Technology) on a R&S ZVA67 in June 2023. Board files
and raw measurements: https://github.com/ZiadHatab/SMA-PCB-mTRL-kit (MIT, see
LICENSE; keep that file with this folder).

## Geometry (from the CAD files; not cross-sectioned)

| Item | Value |
|---|---|
| 50 ohm line width | 2.941 mm |
| 90 ohm line width | 0.880 mm |
| 90 ohm section length | 20.0 mm |
| Dielectric height | 1.55 mm (Altium stackup) |
| Copper | 35 um |
| Solder mask over the lines | none |

`FR4_Microstrip.kicad_pcb` holds these lines as tracks, one net each
(`reference/make_board.py` writes it): `L50_*` are the five 50 ohm lines, 50 to
100 mm long, and `L90_STEP` is the 20 mm narrow section between two 25 mm wide
ones. It is a redrawing, not the author's file: his boards draw the lines as
copper shapes on one net, which FYSA does not read as traces. The connectors,
launches and ground beside them are left out, as the calibration removes them.

The board's Dk (4.849) and loss tangent (0.0213) are fitted, see below. The
author's Altium files give a nominal 4.8 on one board and 4.4 on the other.

`FR4_Microstrip.example.fysa` sets a 50 ohm target, so the Impedance tab judges
the lines: the 50 ohm ones pass and the narrow section fails, as designed. The
board has no parts, so the other analyses have nothing to work on.

## Measured results (`reference/`)

* `line_50ohm_eeff_loss.csv`: effective Dk and loss of the 50 ohm line.
  The spread columns are the largest change when one line is left out of the
  calibration or the other algorithm is used. They are not a full uncertainty.
* `line_90ohm_step.s2p`: the 20 mm narrow section, launches removed.
* `reference.json`: geometry, source, baseline scores.
* `make_reference.py`: rebuilds these files from the kit; `overview.png` plots them.
* `fysa_line_90ohm_step.s2p`, `fysa_vs_measured.png`: FYSA's model of the
  narrow section, referenced to FYSA's own 2.941 mm line, and its plot against
  the measurement (`scripts/validate_measured_microstrip.py --write`).

**Reference impedance.** The S-parameters are referenced to the 2.941 mm line
itself, about 47.6 ohm by closed form, not to 50 ohm. The `R 50` in the file is
a placeholder. Reference FYSA's 0.880 mm result to FYSA's own impedance for the
2.941 mm line before comparing.

## How to run the check

    python FYSA.py impedance ExampleDesigns/Validation_FR4_Microstrip/FR4_Microstrip.kicad_pcb

| | FYSA | Measured |
|---|---|---|
| 50 ohm line, effective Dk | 3.603 | 3.62 at 1 - 2 GHz |
| 90 ohm line, first S11 null | 4.135 GHz | 4.147 GHz |
| 90 ohm line, first S11 peak | 0.525 | 0.523 |

FYSA's null and peak are worked out by hand from its two impedances (47.61 and
85.32 ohm) and the narrow line's effective Dk (3.285), without loss or the width
steps. FYSA's effective Dk is one value; the measured one rises to 3.95 at
14 GHz, so compare at low frequency. The first row is not independent, because
Dk was fitted to that line. The other two are the test.

## The full curve

    uv run python scripts/validate_measured_microstrip.py

makes FYSA produce the narrow section's S-parameters from 0.1 to 14 GHz with
its own models at the default settings (field-solved lines, skin effect with
1 um roughness, wideband dielectric), references them to FYSA's own complex
impedance of the 2.941 mm line, and compares the complex curves with
`line_90ohm_step.s2p`. Nothing is fitted to the narrow section.
`docs/validation.md` ("Measured microstrip") has the method and the analysis;
`tests/test_measured_microstrip.py` pins the numbers.

![FYSA and the measurement](reference/fysa_vs_measured.png)

RMS error (complex), same definition as the baseline below:

| Band | S11, FYSA | S11, baseline | S21, FYSA | S21, baseline |
|---|---|---|---|---|
| 0.1 - 5 GHz | 0.025 | 0.022 | 0.077 | 0.058 |
| 0.1 - 10 GHz | 0.088 | 0.056 | 0.207 | 0.114 |
| 0.1 - 14 GHz | 0.139 | 0.067 | 0.337 | 0.147 |

**FYSA does not beat the baseline.** Its error is phase: the magnitudes agree
(RMS difference of |S21| 0.005 to 5 GHz, 0.023 to 14 GHz), but FYSA's section
is 2.6 % short in phase at 1 GHz and 6.8 % at 14 GHz. FYSA's field solver is
quasi-static, so it has no microstrip dispersion; the baseline has. The
baseline's model with its dispersion switched off scores as FYSA does (S21
0.079 / 0.207 / 0.336), so that is the whole gap. The 2.6 % at 1 GHz is in
neither model: see below.

Similarity score (S-parameters similarity of Y. Shlepnev, arXiv:2105.10057;
`fysa/validation/similarity.py`; f_norm 1 GHz; 90 and above passes, 80 to 90
is inconclusive):

| Band | S11 | S21 | Whole 2 x 2 matrix | Verdict |
|---|---|---|---|---|
| 0.1 - 5 GHz | 97.8 | 94.5 | 94.4 | pass (acceptable) |
| 0.1 - 10 GHz | 93.3 | 85.8 | 85.8 | inconclusive |
| 0.1 - 14 GHz | 89.2 | 76.9 | 76.8 | fail (bad) |

The whole-matrix column is what this prints (add `--fmax-ghz 5` or `10`):

    python -m fysa.validation.similarity reference/fysa_line_90ohm_step.s2p reference/line_90ohm_step.s2p

## Baseline to beat

Closed forms (Hammerstad-Jensen with Kirschning-Jansen dispersion) fitted on
the 50 ohm line only gave Dk 4.85 and loss tangent 0.021 at 1 GHz. RMS error
(complex) in the predicted 90 ohm line:

| Band | S11 | S21 | S21 with Dk 4.4, not fitted |
|---|---|---|---|
| 0.1 - 5 GHz | 0.022 | 0.058 | 0.150 |
| 0.1 - 10 GHz | 0.056 | 0.114 | 0.285 |
| 0.1 - 14 GHz | 0.067 | 0.147 | 0.383 |

Most of the S21 error is phase (13 degrees in 457 at 10 GHz). The baseline
leaves out the two width steps, and the 90 ohm line is on a different board
from the lines used for the fit. Either could be the cause; neither is proven.

## Limits

* Dk is fitted, so agreement on the 50 ohm line alone proves little. The 90 ohm
  line is the test.
* Microstrip only: no stripline, differential pairs, crosstalk or vias.
* Above 14 GHz the data's author calls it unreliable, so it is left out.
* FYSA models neither microstrip dispersion nor the two width steps, so its
  agreement is good to about 5 GHz on this board and not beyond.
