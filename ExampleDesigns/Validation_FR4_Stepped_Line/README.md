# Validation: stepped FR-4 microstrip and a coplanar line, 0.01 - 5 GHz

Milled FR-4 boards measured by the scikit-rf developers on an Anritsu MS46524B
(19 Feb 2018 and 21 Mar 2017). The measurements are the example data of
https://github.com/scikit-rf/scikit-rf (`doc/source/examples/networktheory`,
BSD 3-Clause, see LICENSE; keep that file with this folder). No measured file
is copied here as it is: `reference/make_reference.py` derives the files below
from them, and `reference/reference.json` holds the commit and the checksums
of the source files.

This case adds two things to `Validation_FR4_Microstrip`: FYSA's own
S-parameter export is what is compared (there the numbers were worked out by
hand), and one line has ground copper beside it, which FYSA does not model.

## Geometry (as the scikit-rf examples state it; not cross-sectioned)

| Item | 2018 board | 2017 board |
|---|---|---|
| Plain line | 3.0 mm wide | 3.0 mm wide |
| Under test | 20 mm x 8.0 mm, then 20 mm x 1.0 mm | coplanar line 1.7 mm wide, 0.5 mm gap to top ground each side, ground vias along it |
| Dielectric height | 1.5 mm | 1.55 mm |
| Copper | 50 um | 50 um |
| Solder mask | none | none |
| How made | milled, trace walls at 45 degrees | same |

`FR4_Stepped.kicad_pcb` and `FR4_GCPW.kicad_pcb` hold these as tracks, one net
each, with a one-pad part at each end to export between
(`reference/make_board.py` writes them). They are redrawings: no CAD files
were published. The coplanar ground is drawn beside `GCPW_100MM`.

Dk and loss tangent in the boards are fitted, see below.

## Measured results (`reference/`)

The raw measurements include the SMA connectors. `make_reference.py` removes
them with scikit-rf's IEEE 370 2x-thru de-embedding, using each board's own
100 mm line as the 2x-thru. That takes a connector and 50 mm of line off each
end.

* `stepped_dut.s2p`: the two 20 mm sections alone, 50 ohm reference, port 1 at
  the 8 mm end, 0.01 - 5 GHz. It is cut at 5 GHz because above that the two
  ports stop agreeing: sent into the 1 mm end, as little as 10 % of the power
  comes back out of either port between 5 and 7 GHz, against 31 % from the
  8 mm end (below 5 GHz: 74 % and 78 %). Radiation from the 8 mm section or
  the de-embedding breaking down; which is not known, and FYSA models neither.
* `lines_measured.csv`: effective Dk, loss and characteristic impedance of the
  three uniform lines, 0.1 - 8 GHz, from 100 mm of each left after
  de-embedding (cosh(gamma l) = A, Zc = sqrt(B / C)). Each point is the median
  over +/-40 MHz: the raw values are noisy where the line is a multiple of a
  half wavelength.
* `reference.json`: source, checksums, geometry.
* `fit.json`: the fitted Dk and loss tangent. `results.json`: the numbers below.

## The fit, and what is predicted

`python reference/compare.py --fit` sets Dk so FYSA's effective Dk of the
3 mm line equals the measured mean over 0.5 - 5 GHz, and loss tangent so its
loss does. Only the 3 mm line of each board is used.

| Board | Dk at 1 GHz | Loss tangent | FYSA's copper loss, share of the measured loss |
|---|---|---|---|
| 2018 (stepped) | 4.433 | 0.0149 | 9 % |
| 2017 (coplanar) | 4.401 | 0.0142 | 9 % |

The fit was redone when FYSA gained its microstrip dispersion model. Without
that model Dk came out 2 % higher (4.524 and 4.493), because the fit had to
make up for the missing rise with frequency.

The loss tangent takes up whatever FYSA's copper loss leaves out (roughness is
not set), so it is not a material constant.

## How to run the check

    python FYSA.py impedance ExampleDesigns/Validation_FR4_Stepped_Line/FR4_Stepped.kicad_pcb
    python ExampleDesigns/Validation_FR4_Stepped_Line/reference/compare.py

`compare.py` exports S-parameters with FYSA (the `FYSA sparams` path), writes
`reference/fysa_stepped.s2p` and `fysa_lines.csv` beside the measured files and
prints `results.json`. Its `curves()` returns both sets as arrays.

### Stepped line (predicted; the test)

FYSA's low-frequency impedances are 24.4 ohm (8 mm) and 82.7 ohm (1 mm).

RMS error, complex, FYSA against measured:

| Band | S11 | S21 | S22 | \|S11\| only | \|S21\| only |
|---|---|---|---|---|---|
| 0.01 - 2 GHz | 0.028 | 0.015 | 0.023 | 0.020 | 0.011 |
| 0.01 - 5 GHz | 0.057 | 0.043 | 0.069 | 0.043 | 0.019 |

Before the dispersion model these were 0.023 / 0.011 to 2 GHz and 0.067 /
0.064 to 5 GHz (S11 / S21), each with its own fit. So the model helps to 5 GHz
and costs a little to 2 GHz. With the old Dk kept, it would give 0.022 / 0.011
and 0.050 / 0.025.

| | FYSA | Measured |
|---|---|---|
| First \|S21\| minimum | 2.04 GHz | 1.93 GHz |
| \|S21\| there | 0.535 | 0.518 |

FYSA's minimum is 6 % high in frequency and most of the 5 GHz error is phase.
The likely cause is the three width steps (3 to 8, 8 to 1, 1 to 3 mm), which
FYSA joins with no step model: the open edges of an 8 mm strip make it look
longer than 20 mm. That is not proven here; a 3D solve of the steps would
settle it.

### Plain 3 mm lines (0.5 - 5 GHz mean)

| | Effective Dk | Loss dB/cm | Impedance |
|---|---|---|---|
| 2018, FYSA | 3.372 | 0.076 | 48.2 ohm |
| 2018, measured | 3.372 | 0.076 | 48.6 ohm |
| 2017, FYSA | 3.342 | 0.072 | 49.3 ohm |
| 2017, measured | 3.342 | 0.072 | 48.8 ohm |

Effective Dk and loss agree because they were fitted. The impedance was not
fitted: FYSA is 0.9 % low on the 2018 board and 1.0 % high on the 2017 one. The
examples give the height as 1.5 mm for one board and 1.55 mm for the other,
with nothing to say which is nearer the truth for either. The two measured
impedances differ by 0.4 %; FYSA's differ by 2.3 %, most of it from
that 0.05 mm.

### Coplanar line (FYSA cannot model it)

| 0.5 - 5 GHz mean | Effective Dk | Loss dB/cm | Impedance |
|---|---|---|---|
| FYSA, as a microstrip | 3.171 | 0.072 | 67.0 ohm |
| Measured | 2.815 | 0.069 | 51.4 ohm |

FYSA reads 30 % high on impedance and 13 % high on effective Dk. This is not a
solver error: FYSA takes the reference to be the plane below and ignores the
ground copper 0.5 mm away on the same layer. Any trace with ground pour close
beside it is affected the same way, less so when the pour is further off than
the dielectric is thick.

## Limits

* Microstrip only. No stripline, differential pair, crosstalk or via.
* Dk and loss tangent are fitted on the plain line of the same board, so its
  effective Dk and loss prove nothing. The stepped line, the coplanar line and
  the plain line's impedance are the tests.
* Geometry is as stated in the examples, to 0.1 mm at best; the milled walls
  are at 45 degrees and FYSA's traces are rectangles.
* The de-embedding assumes both boards' connectors and feed lines are the same
  as the 100 mm line's. The 100 mm line de-embedded from itself is exact by
  construction, so there is no independent check of that here.
* 5 GHz is the limit of the stepped data.
* FYSA's TDR was not compared with the measured one.
