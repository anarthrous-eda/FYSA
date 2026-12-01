# TYSA validation

Every solver is checked against closed-form answers, and the numbers are kept
here (the rule TYSA keeps from FYPA). Regenerate a table with the script named
in its section, and update this file when a solver changes.

## 2D field solver (`tysa/solver2d`)

Per-unit-length C, L and G of line cross-sections by P1 finite elements on an
adaptively refined mesh; see `tysa/solver2d/fem.py` for the method.

Regenerate: `uv run python scripts/validate_solver2d.py` (timings on the
maintainer's workstation, 30 Nov 2026, default tolerance 0.1 %).

| Case | Reference | Quantity | Reference value | TYSA | Error | Nodes | Time |
|---|---|---|---|---|---|---|---|
| Stripline w/b=0.2, Dk 4 | Cohn (exact) | Z0 | 76.515 | 76.472 | -0.06 % | 25918 | 0.50 s |
| Stripline w/b=0.5, Dk 4 | Cohn (exact) | Z0 | 50.216 | 50.186 | -0.06 % | 23461 | 0.52 s |
| Stripline w/b=1.0, Dk 4 | Cohn (exact) | Z0 | 32.677 | 32.657 | -0.06 % | 19350 | 0.33 s |
| Stripline w/b=2.0, Dk 4 | Cohn (exact) | Z0 | 19.290 | 19.272 | -0.09 % | 10240 | 0.16 s |
| Coupled stripline w=0.4 s=0.1 b=1, Dk 3.5 | Cohn (exact) | Z even | 75.581 | 75.533 | -0.06 % | 22910 | 0.40 s |
| Coupled stripline w=0.4 s=0.1 b=1, Dk 3.5 | Cohn (exact) | Z odd | 40.646 | 40.606 | -0.10 % | 22910 | 0.45 s |
| Coupled stripline w=0.4 s=0.3 b=1, Dk 3.5 | Cohn (exact) | Z even | 68.591 | 68.559 | -0.05 % | 41423 | 0.89 s |
| Coupled stripline w=0.4 s=0.3 b=1, Dk 3.5 | Cohn (exact) | Z odd | 51.077 | 51.044 | -0.06 % | 41423 | 0.96 s |
| Coupled stripline w=0.2 s=0.6 b=1, Dk 3.5 | Cohn (exact) | Z even | 87.221 | 87.179 | -0.05 % | 50402 | 1.10 s |
| Coupled stripline w=0.2 s=0.6 b=1, Dk 3.5 | Cohn (exact) | Z odd | 76.281 | 76.240 | -0.05 % | 50402 | 1.22 s |
| Microstrip w/h=0.5, Dk 1.0 | Hammerstad-Jensen | Z0 | 166.700 | 166.601 | -0.06 % | 41718 | 0.94 s |
| Microstrip w/h=0.5, Dk 4.3 | Hammerstad-Jensen | Z0 | 96.404 | 96.300 | -0.11 % | 43948 | 0.95 s |
| Microstrip w/h=0.5, Dk 4.3 | Hammerstad-Jensen | eps_eff | 2.990 | 2.991 | +0.04 % | 43948 | 0.92 s |
| Microstrip w/h=0.5, Dk 10.0 | Hammerstad-Jensen | Z0 | 65.914 | 65.832 | -0.12 % | 19870 | 0.34 s |
| Microstrip w/h=0.5, Dk 10.0 | Hammerstad-Jensen | eps_eff | 6.396 | 6.386 | -0.15 % | 19870 | 0.46 s |
| Microstrip w/h=1.0, Dk 1.0 | Hammerstad-Jensen | Z0 | 126.424 | 126.343 | -0.06 % | 42110 | 0.87 s |
| Microstrip w/h=1.0, Dk 4.3 | Hammerstad-Jensen | Z0 | 71.751 | 71.654 | -0.14 % | 19788 | 0.37 s |
| Microstrip w/h=1.0, Dk 4.3 | Hammerstad-Jensen | eps_eff | 3.105 | 3.104 | -0.02 % | 19788 | 0.37 s |
| Microstrip w/h=1.0, Dk 10.0 | Hammerstad-Jensen | Z0 | 48.823 | 48.778 | -0.09 % | 20052 | 0.34 s |
| Microstrip w/h=1.0, Dk 10.0 | Hammerstad-Jensen | eps_eff | 6.705 | 6.692 | -0.19 % | 20052 | 0.32 s |
| Microstrip w/h=2.0, Dk 1.0 | Hammerstad-Jensen | Z0 | 89.029 | 88.960 | -0.08 % | 39327 | 0.87 s |
| Microstrip w/h=2.0, Dk 4.3 | Hammerstad-Jensen | Z0 | 49.192 | 49.083 | -0.22 % | 8364 | 0.12 s |
| Microstrip w/h=2.0, Dk 4.3 | Hammerstad-Jensen | eps_eff | 3.275 | 3.273 | -0.09 % | 8364 | 0.11 s |
| Microstrip w/h=2.0, Dk 10.0 | Hammerstad-Jensen | Z0 | 33.248 | 33.200 | -0.15 % | 9063 | 0.12 s |
| Microstrip w/h=2.0, Dk 10.0 | Hammerstad-Jensen | eps_eff | 7.170 | 7.155 | -0.22 % | 9063 | 0.11 s |
| Microstrip w/h=5.0, Dk 1.0 | Hammerstad-Jensen | Z0 | 49.368 | 49.294 | -0.15 % | 11734 | 0.13 s |
| Microstrip w/h=5.0, Dk 4.3 | Hammerstad-Jensen | Z0 | 26.167 | 26.092 | -0.29 % | 5278 | 0.05 s |
| Microstrip w/h=5.0, Dk 4.3 | Hammerstad-Jensen | eps_eff | 3.559 | 3.561 | +0.05 % | 5278 | 0.05 s |
| Microstrip w/h=5.0, Dk 10.0 | Hammerstad-Jensen | Z0 | 17.511 | 17.454 | -0.32 % | 5281 | 0.05 s |
| Microstrip w/h=5.0, Dk 10.0 | Hammerstad-Jensen | eps_eff | 7.948 | 7.948 | -0.01 % | 5281 | 0.05 s |
| Microstrip w/h=1.0, t/h=0.05, air | H-J with thickness | Z0 | 121.800 | 121.715 | -0.07 % | 16536 | 0.31 s |
| Microstrip w/h=1.0, t/h=0.2, air | H-J with thickness | Z0 | 113.752 | 113.718 | -0.03 % | 14262 | 0.25 s |
| Microstrip w/h=1.0, t/h=0.05, Dk 4.3 | H-J with thickness | Z0 | 70.747 | 69.747 | -1.41 % | 17275 | 0.28 s |
| Microstrip w/h=2.0, t/h=0.1, Dk 4.3 | H-J with thickness | Z0 | 48.431 | 47.708 | -1.49 % | 15499 | 0.24 s |
| Microstrip w/h=1.0, t/h=0.2, Dk 4.3 | H-J with thickness | Z0 | 68.781 | 66.354 | -3.53 % | 14768 | 0.23 s |

### Reading the table

- **Thin strips (exact or near-exact references): all within 0.32 %.** Cohn's
  stripline results are exact conformal maps; Hammerstad and Jensen quote
  their microstrip formulas to 0.01 % (Z0 in air) and 0.2 % (effective Dk).
- **TYSA reads slightly low on Z0** (it overestimates capacitance by
  0.05-0.3 %): a finite-element solve with fixed conductor potentials
  converges to the capacitance from above. At the default tolerance a solve
  ends about 0.1 % above the converged capacitance; tightening the
  tolerance closes that (checked on the thick-strip cases: 69.747 Ω at the
  default, 69.82 Ω at 5e-5). Truncating the open (microstrip) box at 60x the
  height changes Z0 by under 0.05 % (checked at 150x).
- **Thick strips:** in air TYSA matches Hammerstad and Jensen's thickness
  correction to 0.07 %, so the strip's geometry is handled correctly. With a
  dielectric the two differ by 1.4-3.5 % (TYSA lower). The difference
  appears only with a dielectric present, which points at H-J's empirical
  correction of the effective Dk for a thick strip rather than at the
  solver. That is an inference, not checked against a third reference yet;
  a measured or published thick-microstrip result would settle it.

### What the solver leaves out

- **Conductor loss (R).** An electrostatic solve doesn't give the current
  distribution, so skin and proximity effect are not modelled. G (dielectric
  loss) is included, from each slab's loss tangent.
- **Frequency dependence** of Dk and Df, and copper roughness.
- **Non-TEM behaviour.** The quasi-static (quasi-TEM) model holds while the
  cross-section is small against a wavelength; microstrip dispersion at high
  frequency is not modelled.
- **Dielectric shape.** Dielectrics are horizontal slabs. Soldermask is
  modelled as conformal (mask Dk beside the trace, mask thickness over it);
  an inner trace sits in the resin of the ply above it. See
  `tysa/solver2d/board_xsec.py`.
- **Reference planes** for board traces are the adjacent copper layers, taken
  as solid. A trace over a split or a void is not modelled yet (Phase 1).
- Trapezoidal etch profile: traces are rectangles.

## Coupling coefficients (`tysa/solver2d/coupling_xsec.py`, `tysa/coupling.py`)

The coupling scan reads kL and kC off curves solved per (layer, width) and
interpolated in log(k) against gap or offset.

- **Against an exact result:** edge-coupled stripline even / odd impedances
  are within 0.1 % of Cohn's exact values (table above), and kL = kC within
  0.5 % in a homogeneous dielectric, as it must be (test
  `test_coupled_stripline_matches_cohn`).
- **Coarse tolerance:** the curves are solved at 0.4 % tolerance; on
  a production board's top and an inner layer, kL and kC agree with the 0.1 % solve to 0.1 %
  (0.1 mm wide pair at 0.1, 0.3 and 1.0 mm gaps).
- **Interpolation:** on that board's inner layer at a 0.1 mm gap the curve gives
  kC 0.1279 against 0.1276 solved directly.
- **Broadside open box:** an open (outer-layer) broadside section truncated
  at 25 heights instead of 60 changes kL and kC by at most 0.3 %.

### What the crosstalk estimate leaves out

The near- and far-end estimates use the weak-coupling formulas with matched
terminations and add every coupled stretch (an upper bound). Phase 2 replaces
them with a simulation of the victim's real source and load (below); the
scan still ranks pairs. Coupling between crossing (non-parallel) traces and
between non-adjacent layers is not counted.

## Circuit simulation (`tysa/sim`)

Phases 2 to 5 share one frequency-domain engine (`tysa/sim/circuit.py`):
lumped parts, multiconductor transmission lines and N-port blocks in a nodal
matrix, solved per frequency, with waveforms from exact Fourier series of
piecewise-linear periodic sources (`tysa/sim/waveform.py`). Tests in
`tests/test_sim_circuit.py` check it against closed forms:

| Case | Expected | Result |
|---|---|---|
| RC low-pass transfer | 1 / (1 + jωRC) | within 1e-6 |
| Matched 50 Ω line, 1 ns | 0.5 e^(-jωτ) | within 1e-9 |
| 25 Ω source, 50 Ω open line, step | 4/3 after one delay, 1 when settled | within 0.02 |
| MTL with one conductor | Y11 = 1/(Z0 tanh γl), Y12 = -1/(Z0 sinh γl) | exact |
| Weakly coupled matched pair (k = 0.1, homogeneous) | backward crosstalk saturates at (kL + kC)/4; no forward crosstalk | within 5 %; forward < 1 % |
| Square-wave PWL coefficients | c0 = 0.5, \|c1\| = 1/π, even harmonics 0 | within 1e-4 |

The other modules are checked the same way:

- **Losses** (`tysa/sim/loss.py`, `tests/test_loss.py`): copper skin depth
  at 1 GHz (2.09 µm) and 60 Hz (8.5 mm); DC resistance of a 0.1 mm × 35 µm
  trace (4.93 Ω/m); the Hammerstad roughness factor's limits (1 and 2); the
  Djordjevic-Sarkar model matching Dk and Df at its reference frequency and
  staying causal; dielectric attenuation against Pozar's π f √εr tanδ / c to
  0.1 %; conductor loss growing as √f and dielectric loss as f.
- **Touchstone and network parameters** (`tests/test_touchstone.py`): round
  trips of 1- to 4-port files in every format to 1e-12; a series 50 Ω
  resistor reading S11 = 1/3, S21 = 2/3; mixed-mode conversion of an ideal
  uncoupled pair; passivity of a thru and of a gain block.
- **IBIS** (`tests/test_ibis.py`): a synthetic model whose pull-down and
  pull-up tables are 25 Ω and 30 Ω linearises to those within 2 %, and a
  20-80 % ramp of 0.6 ns gives a 0.8 ns 10-90 % edge.
- **Eyes** (`tests/test_eye.py`): an ideal channel's eye is the full swing
  and 1 UI wide; peak-distortion analysis bounds a simulated PRBS eye from
  below; FFE de-emphasis opens an eye closed by a long RC tail.
- **S-parameter export** (`tests/test_sim_channel.py`): exported networks
  are reciprocal and passive to 1e-6, and a short thru has |S21| > 0.95 at
  low frequency.
- **Plane-pair PDN estimate** (`tysa/sim/plane.py`, `tests/test_plane.py`):
  the cavity model of a rail's plane pair, against closed forms and FYPA.

  | Case | Expected | Result |
  |---|---|---|
  | Loop inductance between two ports 5, 20 and 50 mm apart, 0.25 mm port radius, centre of a 1 m plane | μ0 h / π · ln(d / r) | within 0.2 % |
  | Same on a 200 mm plane | (edges add inductance) | +0.1 to +2 % |
  | One port at 1 kHz | the plane capacitance ε A / h | within 0.1 % |
  | First resonance of a 200 mm square, Dk 4 | c / (2a √εr) = 375 MHz | within 1 % |
  | Transfer impedance between two loads on FYPA's synthetic AC board (40 × 30 mm, 0.3 mm, Dk 4.5), bare plane | FYPA's plane level | within 0.3 % to 300 MHz, 1.7 % at 1 GHz |
  | Spreading inductance between those loads (transfer impedance less its capacitive part) | FYPA: 15.6 pH | 17.0 pH (+9 %) |

  On a board, a capacitor next to the switching part lowers the impedance it
  sees more than the same capacitor across the plane, the low-frequency
  impedance is the regulator's, and a plane is only found where the rail's
  copper faces ground copper on an adjacent layer.

### What the simulation leaves out

- Drivers are **linear** (an output resistance and an edge rate, from IBIS
  where given). Clamp diodes and the nonlinear I-V curve are not
  simulated, so overshoot on an unterminated line is pessimistic where a
  receiver's clamps would conduct.
- An active pin with no model is a resistance to AC ground (1 kΩ unless
  set). Amplifier outputs are not given their closed-loop output
  impedance; set it per pin (Simulation > Models) where it matters.
- Aggressors are simulated **one victim at a time**, each with its
  strongest aggressors; coupling between aggressors is not included, and
  stretches that overlap on a victim's track keep only the strongest.
- The **supply path** uses FYPA's PDN export for a rail when one is given
  (`FYPA.py export-z`, one Touchstone file per rail, added in Simulation >
  Models or with `noise --pdn FILE`): the transfer impedance from a port on
  one of the switching drivers to a port on the victim part, or on the
  regulator or filter feeding it. The `.ports.json` FYPA writes beside each
  file maps its ports to parts, so there is nothing to set up; a port can be
  re-mapped by hand. When only one end has a port, the self impedance there
  is used for both ends, and the budget line says so. FYPA's ports are its
  probes, which default to the rail's loads: add a probe on the switching
  part in FYPA for a true transfer impedance. Above the file's highest
  frequency the last value is held.
- Otherwise the rail impedance is **estimated** by TYSA, and each budget
  line says which was used and why. Where the rail's copper faces ground
  copper on an adjacent layer, the plane pair is a cavity (see the table
  above): the regulator (R + L) at a part that feeds the rail, every
  decoupling capacitor (mounted ESR and ESL) at its pins, and the drivers
  and victim end at theirs, so spreading inductance, the capacitors'
  positions and the plane resonances are included. The pair is one
  rectangle with the overlap's area and proportions (cut-outs, splits and
  other layers' copper are not modelled; the Noise tab's notes say when
  the shape is irregular); parts off the overlap are moved to its edge; the plane's
  own DC resistance is not included. A rail with no plane pair is one point
  (regulator, capacitors and plane capacitance in parallel). Device PSRR is
  a single-pole model unless set per part.
- **Return-path** noise is an order-of-magnitude estimate (about 1 nH per
  mm of detour times the edge's dI/dt) and is reported as a warning, not
  added into a victim's totals.
- The rectified-offset figure follows the EMIRR definition with one value
  per part; it is a screening number, not a prediction.
