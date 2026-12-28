# Open measured data for checking FYSA

What openly licensed PCB measurements exist that FYSA can be compared with,
which ones are used, and what is still missing. Searched 27 Dec 2026.

A dataset is useful here only if it has all three of: a licence that allows
redistribution, the geometry and stackup (CAD files or stated dimensions), and
measured S-parameters or TDR. Most public S-parameter files fail the second.

## Summary

| Structure | Open measured data found | In FYSA's tests |
|---|---|---|
| Microstrip, uniform and stepped | yes, three independent sources | yes |
| Microstrip with stubs | yes (S11 only, connectors in) | yes |
| Coplanar line with ground (GCPW) | yes | yes, as a known gap: FYSA cannot model it |
| **Stripline** | **none found** | no |
| **Differential or coupled pair** | **none found** (one coupled-resonator filter with Gerber geometry, not used) | no |
| **Via / layer change** | **none found** (Antmicro's board has the structure, no measurement published) | no |
| **Crosstalk (NEXT / FEXT)** | **none found** | no |

All four structure types the existing case left uncovered are still uncovered.
The search found no open dataset with geometry for any of them. What the new
data adds is a second and third independent check of microstrip, a check of
FYSA's S-parameter export on a board file it did not write, and a measured
size for one thing FYSA leaves out (ground copper beside a trace).

So for stripline, pairs, vias and crosstalk the choice is the one that was
there before: build or buy a test board, or compare with another solver. A
board is not hard to specify from what the datasets below do well: several
lengths of each line so the launches calibrate out (multiline TRL, or a
2x-thru for IEEE 370 de-embedding), a plain line on every layer to fit Dk and
loss on, and a cross-section of the finished board.

## Datasets used

| Dataset | Licence (read from the file) | Structures | Range | Geometry | Data quality | Used in |
|---|---|---|---|---|---|---|
| [ZiadHatab/SMA-PCB-mTRL-kit](https://github.com/ZiadHatab/SMA-PCB-mTRL-kit), commit `031c6947` | MIT (`LICENSE`) | 1.6 mm FR-4 microstrip: five 50 ohm lines, one stepped 90 ohm line | 0.1 - 14 GHz | Altium files; heights nominal | Raw two-port data plus switch terms; launches removed by multiline TRL; reference impedance is the line's own | `ExampleDesigns/Validation_FR4_Microstrip` (was there already) |
| [scikit-rf](https://github.com/scikit-rf/scikit-rf) example data, `doc/source/examples/networktheory`, commit `2f22cb27` | BSD 3-Clause (`LICENSE.txt`; the examples folder's own `LICENSE.txt` is the same licence) | 1.5 mm FR-4, milled: 3 mm microstrip 100 and 200 mm, stepped line (8 mm and 1 mm sections), GCPW 100 and 200 mm, open / short / load | 1 MHz - 10 GHz, 10 000 points | Stated in the notebooks (widths, gap, height, copper); no CAD, no cross-section; height given as 1.5 and 1.55 mm | Two-port, connectors in; a 100 mm line of each kind allows 2x-thru de-embedding; de-embedded stepped line usable to 5 GHz | `ExampleDesigns/Validation_FR4_Stepped_Line` |
| [antmicro/signal-integrity-test-board](https://github.com/antmicro/signal-integrity-test-board) (board, commit `de0b5922`) with [antmicro/gerber2ems](https://github.com/antmicro/gerber2ems) `examples/*/vna.csv` (measurements, commit `61136c92`) | Apache-2.0 (`LICENSE` in both) | 4-layer board, 0.185 mm microstrip on 0.12 mm: through line with a short and a long open stub; two open-ended meanders | 0.2 - 6 GHz, 1000 points | Complete KiCad project; Dk 4.18 and loss tangent 0.02 nominal; no mask Dk | **S11 only**, one port, connector and launch in, no calibration details, which port not stated; meander data goes to \|S11\| = 1.10 | `ExampleDesigns/Validation_Thin_Microstrip_Stubs` (stubs scored; meanders reported, not scored) |

## Datasets assessed and not used

| Dataset | Licence | What it has | Why not used |
|---|---|---|---|
| Antmicro Signal Integrity Test Board: differential pair, two layer-change lines (two vias each), through line | Apache-2.0 | Geometry in the same KiCad file as above | **No measurement published** for these nets; only the stubs and meanders have `vna.csv`. These are the pair and via structures FYSA needs, so measuring this board (it can be ordered from the published files) is the cheapest way to get them, though S11 through an SMA launch would not be enough: it needs two-port or four-port data and a way to remove the launches |
| antmicro/gerber2ems `examples/filter` | Apache-2.0 | Measured S11 and S21, 0.1 - 6 GHz (pass band at 3.4 GHz, peak \|S21\| 0.78), of a filter made of five parallel resonators 1.6 - 2.2 mm wide with 1.6 and 2.6 mm gaps; Gerber files and stackup | The nearest thing found to measured coupled lines. Not used: geometry is Gerber only (FYSA does not read Gerber, so it would be a redrawing); the resonators are wide against the 0.12 mm to the first inner layer, so that layer is probably cut away under them, which FYSA cannot model (reference planes are taken as solid; not verified in the Gerbers); connectors are in the data. A filter's response is also a harsh and indirect test of a coupling coefficient |
| [ZiadHatab/srm-calibration](https://github.com/ZiadHatab/srm-calibration), commit `0141813e` | BSD 3-Clause | PCB microstrip calibration kit and a stepped line; also coaxial and on-wafer sets | Microstrip again, same kind of structure as the kit already used |
| [ZiadHatab/thru-free-multiline-calibration](https://github.com/ZiadHatab/thru-free-multiline-calibration), commit `a622ea32` | BSD 3-Clause | Microstrip multiline kit, repeated sweeps (zipped) | Microstrip again; no CAD files in the repository |
| [ZiadHatab/trl-calibration](https://github.com/ZiadHatab/trl-calibration), commit `2202d0e6` | MIT | Microstrip thru, 15 mm line, opens, 0.1 - 14 GHz | Microstrip again; no geometry beyond the line length |
| [ZiadHatab/multiline-trl-calibration](https://github.com/ZiadHatab/multiline-trl-calibration), commit `fb73c1c5` | BSD 3-Clause | On-wafer coplanar lines (calibration substrates) | Not a PCB |
| [ZiadHatab/line-length-multiline-trl-calibration](https://github.com/ZiadHatab/line-length-multiline-trl-calibration), commit `9db39a48` | BSD 3-Clause | Code and line models | No measurements |
| IEEE P370 open-source repository, [gitlab.com/IEEE-SA/ElecChar/P370](https://gitlab.com/IEEE-SA/ElecChar/P370), commit `31551d2b` | BSD 3-Clause (`NOTICE.md`) | De-embedding and quality-check code; a DXF of a single-ended fixture layout | No measured files. The "Plug and Play Round Robin Testing" folder is empty. The successor at opensource.ieee.org could not be reached from here and is said to need an IEEE account |
| scikit-rf `ieeep370deembedding` example files | BSD 3-Clause | Single-ended and differential 2x-thru and fixture-DUT-fixture Touchstone files | **Simulated** (the notebook makes them with scikit-rf's microstrip model and with Qucs), not measured |
| [Nubis-Communications/SignalIntegrity](https://github.com/Nubis-Communications/SignalIntegrity) (Teledyne LeCroy's SignalIntegrity) | GPL-3.0-or-later (`LICENSE.txt`) | Many Touchstone files: cables, a demo board, test fixtures | No geometry for any of them; GPL would also have to be weighed before copying files into FYSA |
| TUHH SI/PI database, https://www.tet.tuhh.de/?p=4983 | None stated; download by request form | Via arrays, links through via fields, power planes, thousands of variations with full geometry | **Simulated**, not measured. Could serve as a second solver for vias, which is a different kind of evidence. Not downloaded |
| Penn State Harrisburg signal-integrity test PCB pages | - | Slides on a test board with via and crosstalk cases | No files published on the pages |

## Looked for and not found

Web searches (not exhaustive) for measured stripline, differential-pair, via
and crosstalk data with geometry on GitHub, Zenodo, IEEE DataPort and Mendeley
Data found none; the hits were on-wafer calibration sets and simulated data.
Nothing public was found from Signal Edge Solutions, Missouri S&T's EMC
laboratory, or openEMS tutorials with a measurement beside the simulation.
Only GitHub and GitLab can be downloaded from on the machine this was done
on, so a dataset on Zenodo or IEEE DataPort could have been missed, and Ziad
Hatab's GitHub account could not be listed: the six repositories above were
found by name.

Known, not open, not assessed: commercial validation boards with measured
data (for example Wild River Technology's CMP series) and the channel
S-parameters contributed to IEEE 802.3 task forces. The first are sold, not
licensed for redistribution; the second have no geometry.

## What the comparisons showed

Every number is reproduced by the `reference/compare.py` of its example and
pinned in `tests/test_validation_open_data.py`. The examples' READMEs have the
detail and the limits.

| Check | Result |
|---|---|
| Stepped microstrip (8 mm and 1 mm sections), predicted from a fit on the plain line, connectors de-embedded | Complex RMS error 0.028 (S11) and 0.015 (S21) to 2 GHz; 0.057 and 0.043 to 5 GHz. First \|S21\| minimum 6 % high in frequency |
| Impedance of a 3 mm line (not fitted) | 0.9 % low on one board, 1.0 % high on the other |
| GCPW, 1.7 mm with 0.5 mm gaps | FYSA solves it as a microstrip: impedance 30 % high (67.0 against 51.4 ohm), effective Dk 13 % high |
| Open stubs on 0.12 mm microstrip, nothing fitted, connectors in | Resonances 3.5 % and 5.8 % low; \|S11\| RMS error 0.07 to 6 GHz |
| The same board as Antmicro drew it | FYSA does not read the design's "DNP" field on the two 0 ohm links and takes the open stubs as shorted (\|S11\| 0.96 where 0.06 was measured) |
| Meanders | FYSA gives a tight and a loose meander the same delay; the data is too poor to say how wrong that is |

Things FYSA leaves out that these comparisons ran into, in order of size:
ground copper beside a trace; width steps and open ends; coupling between the
turns of one net; connectors and launches.
