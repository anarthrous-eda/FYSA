# Validation: stubs on thin microstrip, a real KiCad board, 0.2 - 6 GHz

Antmicro's open hardware Signal Integrity Test Board
(https://github.com/antmicro/signal-integrity-test-board, Apache-2.0) and the
VNA measurements Antmicro publishes with its gerber2ems examples
(https://github.com/antmicro/gerber2ems, `examples/*/vna.csv`, Apache-2.0).
See LICENSE; keep that file with this folder. Copyright (c) Antmicro.

Here FYSA reads someone else's board file as it would any design, and nothing
is fitted.

## What is in this folder

* `SI_Test_Board.kicad_pcb`: Antmicro's board (commit `de0b5922`), changed in
  two ways by `reference/make_board.py`: the drawings inside footprints are
  dropped (6.5 MB of 6.8 MB, no copper), and R3 and R4 are marked "do not
  populate" in the way FYSA reads. See "The 0 ohm links" below.
* `reference/stub_short_vna.csv`, `stub_long_vna.csv`, `meander_loose_vna.csv`,
  `meander_tight_vna.csv`: Antmicro's files, unchanged (gerber2ems commit
  `61136c92`). One-port S11, 0.2 - 6 GHz, 1000 points.
* `reference/compare.py`, `results.json`.

## Geometry (from the board file; not cross-sectioned)

| Item | Value |
|---|---|
| Trace width | 0.185 mm, outer layer |
| Dielectric to the plane below | 0.12 mm, Dk 4.18, loss tangent 0.02 (the board's stackup) |
| Copper | 35 um |
| Solder mask | 10 um; no Dk given, FYSA uses its default 3.5 |
| Through line | 45.4 mm between two SMA connectors |
| Short stub | 8.35 mm, 13.6 mm from J9 |
| Long stub | 21.0 mm, 13.5 mm from J7 |
| Meanders | 40.0 mm each, open at the far end; 0.15 mm and 0.615 mm between turns |

FYSA gives the line 52.2 ohm and an effective Dk of 3.13, with a mask that
follows the copper.

## What the measurements are, and are not

* S11 only, at the SMA connector. The connector (Adam Tech RF2-143-T-17-50-G)
  and its launch are in the data and FYSA has no model of either. A connector
  is roughly a delay, so it turns the phase of S11 and barely changes its
  size. Sizes and resonance frequencies are therefore compared; the complex
  error is listed but means little.
* FYSA's *Model surface pads* setting is off in the tables here. The plane is
  cut away under the connectors' signal pads, so with it on FYSA leaves those
  pads at the trace's width, and the low-frequency reflection is unchanged.
  It does widen the 0201 pads at the stubs' ends, which lowers the resonances
  (see "Surface pads" under the open-data section of docs/validation.md).
* Antmicro does not say which connector was measured or what was on the other
  one. The curves are flat and small at low frequency, so the far end was
  terminated. The port is taken to be the one Antmicro's own simulation
  excites (J9 and J7); the other end is listed too.
* No calibration details, no uncertainty. The meander data reaches
  \|S11\| = 1.10, which a passive line cannot do, so the measurement error
  is at least 0.1 there.

## The 0 ohm links

Each stub ends in a 0 ohm resistor to ground (R3, R4). The design marks them
with a field named "DNP". FYSA reads KiCad's own do-not-populate mark and not
that field, so from Antmicro's file as it is FYSA takes the stubs as shorted
and predicts near-total reflection at low frequency, where the measurement
shows almost none:

| \|S11\| below 0.5 GHz | Measured | FYSA, links not fitted | FYSA, links fitted |
|---|---|---|---|
| Short stub | 0.059 | 0.029 | 0.956 |
| Long stub | 0.130 | 0.110 | 0.841 |

The board here carries KiCad's mark so the comparison is of the hardware that
was measured.

## How to run the check

    python FYSA.py impedance ExampleDesigns/Validation_Thin_Microstrip_Stubs/SI_Test_Board.kicad_pcb
    python ExampleDesigns/Validation_Thin_Microstrip_Stubs/reference/compare.py

`compare.py` exports S-parameters with FYSA (the `FYSA sparams` path), writes
`reference/fysa_*.s2p` / `.s1p` and prints `results.json`. Its `curves()`
returns the measured and FYSA curves as arrays.

### Stubs

| | Measured | FYSA | Error |
|---|---|---|---|
| Long stub, first resonance (\|S11\| peak) | 1.994 GHz | 1.994 GHz | 0.0 % |
| \|S11\| there | 0.870 | 0.917 | |
| Short stub, first resonance | 5.147 GHz | 4.967 GHz | -3.5 % |
| \|S11\| there | 0.882 | 0.878 | |

RMS error of \|S11\| (size only):

| Band | Long stub | Short stub |
|---|---|---|
| 0.2 - 3 GHz | 0.083 | 0.078 |
| 0.2 - 6 GHz | 0.087 | 0.068 |

Complex RMS error with the connector left in the measurement: 0.51 (long) and
0.74 (short) over 0.2 - 6 GHz. That is the connector's delay and the shifted
resonance, not a usable score.

From the other connector (J8, J10) FYSA's resonances are 1.965 and 4.833 GHz
(-1.5 % and -6.1 %). With *Model surface pads* on, the default, the four are 3 to
12 % low.

FYSA's short stub resonates low: it makes it electrically 4 % too long. Dk 4.18
is the design's nominal value, not a measured one, the mask's Dk is FYSA's
default, and the tee has no model. The data cannot separate those, so no cause is
claimed, and the long stub's match is partly luck for the same reason.

### Meanders (not scored)

| | Measured, connector included | FYSA |
|---|---|---|
| Loose meander, delay to the open end | 247 ps | 236 ps |
| Tight meander | 242 ps | 236 ps |
| Smallest \|S11\|, 0.2 - 6 GHz | 0.21 and 0.32 | 0.77 |

FYSA gives both meanders the same delay: it has no coupling between the turns
of one net. The measurement has the tight one 2 % faster, the direction that
coupling between turns gives, but the delays come from a phase slope through
deep notches, include a connector of unknown delay, and differ by less than
the data's own error. The notches (down to 0.21) are absent from FYSA's
result. This data does not test anything cleanly and is kept only so the
attempt is on record.

## Limits

* Microstrip only. The board also has a differential pair, a line that
  changes layer through two vias, and a filter, but Antmicro has published no
  measurement of them.
* Nothing is de-embedded and nothing is fitted. Agreement in \|S11\| to 0.07
  RMS is about the size of the measurement's own error.
* One board, one measurement, no uncertainty.
