# FYSA validation

Every solver is checked against closed-form answers, and the numbers are kept
here (the rule FYSA keeps from FYPA). Regenerate a table with the script named
in its section, and update this file when a solver changes.

The references are exact results and published formulas. None is a
measurement or another field solver's output: FYSA has not been compared with
hardware or with a commercial or full-wave solver.

## 2D field solver (`fysa/solver2d`)

Per-unit-length C, L and G of line cross-sections by P1 finite elements on an
adaptively refined mesh; see `fysa/solver2d/fem.py` for the method.

Regenerate: `uv run python scripts/validate_solver2d.py` (timings on the
maintainer's workstation, 30 Nov 2026, default tolerance 0.1 %).

| Case | Reference | Quantity | Reference value | FYSA | Error | Nodes | Time |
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
| Stripline w/b=0.2, t/b=0.05, Dk 4 | Wheeler 1978 | Z0 | 66.137 | 66.096 | -0.06 % | 19083 | 0.27 s |
| Stripline w/b=0.5, t/b=0.05, Dk 4 | Wheeler 1978 | Z0 | 45.122 | 45.121 | -0.00 % | 23621 | 0.35 s |
| Stripline w/b=0.5, t/b=0.1, Dk 4 | Wheeler 1978 | Z0 | 41.508 | 41.517 | +0.02 % | 21636 | 0.31 s |
| Stripline w/b=1.0, t/b=0.1, Dk 4 | Wheeler 1978 | Z0 | 27.758 | 27.826 | +0.24 % | 9257 | 0.10 s |
| Stripline w/b=0.3, t/b=0.2, Dk 4 | Wheeler 1978 | Z0 | 44.327 | 44.312 | -0.03 % | 15666 | 0.21 s |
| Microstrip w/h=1.0, t/h=0.05, Dk 4.3 | Wheeler 1977 | Z0 | 69.970 | 69.747 | -0.32 % | 17275 | 0.28 s |
| Microstrip w/h=2.0, t/h=0.1, Dk 4.3 | Wheeler 1977 | Z0 | 47.721 | 47.708 | -0.03 % | 15499 | 0.19 s |
| Microstrip w/h=1.0, t/h=0.2, Dk 4.3 | Wheeler 1977 | Z0 | 66.772 | 66.354 | -0.63 % | 14768 | 0.18 s |
| Microstrip w/h=0.5, t/h=0.2, Dk 4.3 | Wheeler 1977 | Z0 | 86.762 | 85.999 | -0.88 % | 14170 | 0.17 s |
| Microstrip w/h=2.0, t/h=0.3, Dk 4.3 | Wheeler 1977 | Z0 | 46.091 | 46.031 | -0.13 % | 13990 | 0.16 s |

The last ten rows were added on 1 Dec 2026, on the same machine.

### Reading the table

- **Thin strips (exact or near-exact references): all within 0.32 %.** Cohn's
  stripline results are exact conformal maps; Hammerstad and Jensen quote
  their microstrip formulas to 0.01 % (Z0 in air) and 0.2 % (effective Dk).
- **FYSA reads slightly low on Z0** (it overestimates capacitance by
  0.05-0.3 %): a finite-element solve with fixed conductor potentials
  converges to the capacitance from above. At the default tolerance a solve
  ends about 0.1 % above the converged capacitance; tightening the
  tolerance closes that (checked on the thick-strip cases: 69.747 Ω at the
  default, 69.82 Ω at 5e-5). Truncating the open (microstrip) box at 60x the
  height changes Z0 by under 0.05 % (checked at 150x).
- **Thick strips:** in air FYSA matches Hammerstad and Jensen's thickness
  correction to 0.07 %, so the strip's geometry is handled correctly. With a
  dielectric the two differ by 1.4-3.5 % (FYSA lower).
- **A second published reference for thick strips** settles which side that
  difference is on. Wheeler's formulas carry the strip thickness in their
  own way: for stripline (Wheeler 1978, in the form Pozar's textbook
  gives, quoted to 0.5 %) and for microstrip (Wheeler 1977, the form in
  IPC-2141A and Wadell's handbook, quoted to about 2 %). Both reduce to the
  exact thin-strip results within 0.3 % (test
  `test_wheeler_formulas_reduce_to_the_exact_thin_strip_results`). FYSA is
  within 0.24 % of Wheeler on thick stripline and within 0.9 % on thick
  microstrip over a dielectric, on the same cases where Hammerstad and
  Jensen's correction is 1.4-4.9 % away. So the solver and Wheeler agree, and
  the outlier is Hammerstad and Jensen's thickness correction with a
  dielectric. These are still published closed forms, not a measurement or a
  field solver's result.

### Accuracy shown beside an impedance

The Impedance tab, the calculator and `FYSA impedance` show a typical
deviation with every Z0 (`fysa/accuracy.py`), rounded up from the table
above:

| Cross-section | Shown | From |
|---|---|---|
| Stripline, thin or thick | field solver ±0.5 % | within 0.24 % of Cohn and of Wheeler 1978 |
| Microstrip, thin strip | field solver ±0.5 % | within 0.32 % of Hammerstad-Jensen |
| Microstrip, strip thicker than 2 % of its height (every outer-layer board trace) | field solver ±1 % | within 0.9 % of Wheeler 1977 |
| Any of these with a Dk the design did not store | estimate, 5 % wider | Z0 goes as 1/sqrt(Dk); FR-4 grades span about 3.8 to 4.8 around the 4.5 default |

The figure covers the solve. It does not cover what the model leaves out
(below): reference planes taken as solid, rectangular traces, and a stackup
whose Dk is taken as exact.

### What the solver leaves out

- **Conductor loss (R).** An electrostatic solve doesn't give the current
  distribution directly, so the solver itself gives no skin or proximity
  effect (the simulations add skin effect: see Losses below). G (dielectric
  loss) is included, from each slab's loss tangent.
- **Frequency dependence** of Dk and Df, and copper roughness.
- **Non-TEM behaviour.** The quasi-static (quasi-TEM) model holds while the
  cross-section is small against a wavelength; microstrip dispersion at high
  frequency is not modelled.
- **Dielectric shape.** Dielectrics are horizontal slabs. Soldermask is
  modelled as conformal (mask Dk beside the trace, mask thickness over it);
  an inner trace sits in the resin of the ply above it. See
  `fysa/solver2d/board_xsec.py`.
- **Reference planes** for board traces are the adjacent copper layers, taken
  as solid. A trace over a split or a void is not modelled yet (Phase 1).
- Trapezoidal etch profile: traces are rectangles.

## Coupling coefficients (`fysa/solver2d/coupling_xsec.py`, `fysa/coupling.py`)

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

## Circuit simulation (`fysa/sim`)

Phases 2 to 5 share one frequency-domain engine (`fysa/sim/circuit.py`):
lumped parts, multiconductor transmission lines and N-port blocks in a nodal
matrix, solved per frequency, with waveforms from exact Fourier series of
piecewise-linear periodic sources (`fysa/sim/waveform.py`). Tests in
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

- **Losses** (`fysa/sim/loss.py`, `tests/test_loss.py`): copper skin depth
  at 1 GHz (2.09 µm) and 60 Hz (8.5 mm); DC resistance of a 0.1 mm × 35 µm
  trace (4.93 Ω/m); the Hammerstad roughness factor's limits (1 and 2); the
  Djordjevic-Sarkar model matching Dk and Df at its reference frequency and
  staying causal; dielectric attenuation against Pozar's π f √εr tanδ / c to
  0.1 %; conductor loss growing as √f and dielectric loss as f. The skin-effect
  resistance of trace and planes comes from Wheeler's incremental inductance
  rule on published impedance formulas. Against the same rule applied to
  FYSA's own field solver it is within 3 % on microstrips and centred
  striplines, and 7 % high on a stripline five times nearer one plane. Extra
  loss from the proximity of a neighbouring trace is left out.
- **Touchstone and network parameters** (`tests/test_touchstone.py`): round
  trips of 1- to 4-port files in every format to 1e-12; a series 50 Ω
  resistor reading S11 = 1/3, S21 = 2/3; mixed-mode conversion of an ideal
  uncoupled pair; passivity of a thru and of a gain block.
- **IBIS** (`tests/test_ibis.py`): a synthetic model whose pull-down and
  pull-up tables are 25 Ω and 30 Ω linearises to those within 2 %, and a
  20-80 % ramp of 0.6 ns gives a 0.8 ns 10-90 % edge.
- **Eyes** (`tests/test_eye.py`): an ideal channel's eye is the full swing
  and 1 UI wide; peak-distortion analysis bounds a simulated PRBS eye from
  below; FFE de-emphasis opens an eye closed by a long RC tail. A pair's
  eye runs to plus and minus the swing of a leg, the |VOD| of a datasheet
  (TI's SN65LVDS31 data sheet, 10.2.1.2.3: 340 mV is 680 mV peak to peak),
  and agrees within 5 % with the same pair sent to the pre-layout editor
  (`tests/test_sim_channel.py`).
- **Coupled bundles** (`tests/test_bundles.py`): two identical aggressors
  either side of a victim each add 211 mV and together give 1.99× one alone
  (they are 0.45 mm apart, so their own coupling is weak); with bundles off
  the second is lost (1.0×). With both on one side, the far one adds 31 mV
  through the near one. A non-physical set of pairwise coefficients is
  scaled to a positive-definite one.
- **Return-path cavity** (`tests/test_returns.py`): a clock that drops from
  Top (over GND) to Bottom (over 3V3) gives a layer-change issue with both
  reference planes and a line for the victim; with the via midway between
  the victim's ends the two ends see the same voltage and it cancels. A
  stitching via 3 mm away between two GND planes cuts the voltage between
  the victim's ends 3x or more below the first plane resonance (at
  resonance it still leaves a small loop that excites the cavity, Q about
  25); one 30 mm away is out of reach and changes nothing. A capacitor 8 mm
  away barely helps: its 0.6 nH mounted inductance is no lower than the
  plane at the edge's frequencies.
- **S-parameter export** (`tests/test_sim_channel.py`): exported networks
  are reciprocal and passive to 1e-6, and a short thru has |S21| > 0.95 at
  low frequency.
- **Plane-pair PDN estimate** (`fysa/sim/plane.py`, `tests/test_plane.py`):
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

- Each aggressor switches with its own driver's edge rate: set on the pin or
  the part (Simulation > Models), else the IBIS ramp, else the global edge
  rate; a scenario's edge, when set, replaces them all.
- Drivers are **linear** (an output resistance and an edge rate, from IBIS
  where given); the nonlinear I-V curve is not simulated, except by the SI
  tab's *Run Accurate*, which runs chosen nets through What-if's Accurate
  engine (`tests/test_si_accurate.py`: the same peak as *Send to What-if*
  within 10 mV, and the same waveform as the linear run where the buffer is
  linear and nothing clamps). **Receiver
  clamps** are an estimate (*Receiver clamp estimate*, on by default): each
  receiver's voltage is clipped where its clamps conduct (its IBIS clamp
  curves, else 0.7 V beyond ground and the swing) before overshoot is
  measured, and the linear figure is kept beside it. The clamps' damping of
  later ringing is not modelled, so ringing after a clamped peak stays
  pessimistic. A 15 Ω driver into an open line (`tests/test_sim_si.py`)
  rings past the rails; clamped, its overshoot is held to one diode drop
  above the swing.
- An active pin with no model is a resistance to AC ground (1 kΩ unless
  set). Amplifier outputs are not given their closed-loop output
  impedance; set it per pin (Simulation > Models) where it matters.
- Each victim is simulated with its strongest aggressors. Where several
  run beside it together they are **one coupled bundle** (Simulation >
  Settings, *Coupling between aggressors*, on by default): N lines with each
  pair's measured coupling, including aggressor to aggressor where they run
  beside each other there (0 where they do not). Pairwise coefficients that
  do not make a physical set are scaled down together, and the result says
  so. With the setting off, each aggressor is coupled to the victim on its
  own and overlapping stretches keep only the strongest (faster, and it
  misses all but one of the aggressors there).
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
- Otherwise the rail impedance is **estimated** by FYSA, and each budget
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
- **Return-path** noise. Where an aggressor changes layer and its return
  has to cross between its two reference planes (a *layer change* issue),
  the cavity between those planes is modelled as for the plane-pair PDN:
  the via injects the aggressor's signal current (swing over 50 Ω), its
  nearest stitching vias (same reference net) or capacitors (different
  nets) within 20 mm return it, and the voltage between the victim's two
  ends, in series with its signal at the source and through its filter, is
  the noise. Voids and splits change the plane's shape, which the
  rectangle cannot show, so those issues keep an order-of-magnitude detour
  estimate (about 1 nH per mm of detour times dI/dt). Return-path lines are
  warnings unless *Count return-path noise in totals* is on (off by
  default); *Return-path cavity model* off uses the detour estimate for
  every issue (faster on a board with many layer changes).
- The rectified-offset figure follows the EMIRR definition with one value
  per part; it is a screening number, not a prediction.

## What-if mode (`fysa/prelayout`)

What-if mode simulates a topology drawn on its schematic (no board) with two
engines. The interconnect is the same circuit solver as above; what is new is
the IBIS buffer handling. Each check below is a test in
`tests/test_prelayout.py`, against a synthetic IBIS file
(`tests/prelayout_ibis.py`) whose answers are known.

| Check | Expected | Result |
|---|---|---|
| 50 Ω source into a matched 150 mm line, open end (Live) | half the step at the driver, the full step one delay (1.0007 ns) later | within 10 mV; flight time within 5 % |
| Switching coefficients from two V-t tables | the linear 0.5 ns ramp the tables were generated from | Ku, Kd within 0.01 |
| Live vs Accurate, IBIS driver and receiver, 400 Mb/s pattern | the same waveform where no clamp conducts | within 20 mV everywhere |
| 10 Ω ideal driver into an IBIS receiver on an open line | Accurate clips at the power clamp (0.3 V knee, 5 Ω); Live does not, and says so | Accurate peak 2.20 V, Live 3.24 V with a warning |
| Current-mode LVDS pair (3.5 mA, 1 kΩ to 1.2 V) into 100 Ω on-die termination | 2 x 3.5 mA / (2/100 + 1/1000) = 0.333 V; ODT 110 / 90 Ω at min / max | within 1 %; levels ordered by corner |
| Ideal 50 Ω, 800 ps line as an `.s2p` vs the simple line | the same receiver waveform | within 30 mV |
| Microstrip cross-section (0.3 mm on 0.17 mm, Dk 4.2) | Hammerstad and Jensen | within 2 % |
| Coupled lines, homogeneous, Kb = 3 %, every end matched, 1 V aggressor into 50 Ω | near-end crosstalk Kb x 0.5 V = 15 mV; far-end none | within 8 %; far end under a tenth of it; Live and Accurate within 2 mV |
| A quiet IBIS driver held high | its receiver sits at Vcc in both engines | within 10 mV |
| A board signal sent to What-if (`P1V_TRACE` on the Sandbox) | the line's C per mm and length as board mode solves them | exact; 30 mm |
| IBIS-AMI flow with a stand-in library | AMI_Init gets the impulse and the parameter string; AMI_GetWave runs past Ignore_Bits; the equalised probe and row appear | as expected (`tests/test_prelayout_extras.py`) |
| A transmitter model that changes nothing | the signal the AMI chain rebuilds (stimulus through the model and the channel's impulse response) equals the Live pad waveform | within 1 % of the swing |
| An aggressor on coupled lines into an AMI receiver | AMI_Init gets two impulse rows (channel, aggressor) | 2 |
| A victim between two clock lines, sent with its aggressors | one 3-line coupled block per section, 42 mm in all, two drivers with their own patterns | as expected |

On Altera's Agilex 5 GPIO models (an LVDS `tds13_out_*` driver over a 150 mm
pair into `tds13_in_e0t100`, 1.25 Gb/s PRBS7), the two engines agree on the eye
(664 mV, 0.99 UI) and differ, as they should, on overshoot with pre-emphasis
on (Live 239 mV, Accurate 163 mV). That run is the optional test
`test_agilex_lvds_link` (set `FYSA_AGILEX_IBIS` to the file).

### What What-if mode leaves out

- **IBIS-AMI**: a receiver's algorithmic library runs after its pad (in
  FYSA's process, through ctypes) when the file has one for this platform.
  `AMI_Init` gets the channel's impulse response from a Live step run (the
  main drivers switching, the others held low) at the simulation step;
  `AMI_GetWave` gets the pad waveform, repeated past `Ignore_Bits` (Live: the
  periodic waveform; Accurate: its one pass, so adaptation starts cold). The
  equalised signal is judged about its own mid level: its units and offset
  are the model's, so margins there are half eye openings, not margins to a
  threshold. A transmitter model (FFE) runs on the stimulus, and the
  signal at the receiver is then rebuilt by superposition through the
  channel's (and each aggressor's) impulse response from a Live step run -
  so with a transmitter model the buffers are linear (Live), whichever
  engine ran. Crosstalk aggressors are passed to `AMI_Init` as impulse rows,
  up to the model's `Max_Init_Aggressors`. On Altera's Agilex 5
  `tds13_in_e0t100` (`rx_hcm_ctle_off_win64.dll`) the flow runs in both
  engines (`test_agilex_ami_dll`).
- **Vias** are the barrel model below ([Via barrels](#via-barrels-fysasimnetgraphpy)),
  with everything that model leaves out, and lossless. A pair is two barrels
  with no coupling between them. The block is checked against the same barrel
  and stubs drawn as lines, and a board's via sent to What-if against board
  mode's own barrel (`tests/test_whatif_via.py`).
- **Coupled lines** are uniform along their length; a *simple* block is
  homogeneous (no far-end crosstalk) - use a cross-section or matrices for
  microstrip, whose far-end coupling the field solver gives.
- **Power-aware IBIS** is modelled only by the Accurate engine and only for
  IBIS drivers that name a *Supply rail* block; what that model is, how it
  was checked and what it leaves out is in
  [Power-aware IBIS and supply noise](#power-aware-ibis-and-supply-noise-fysaprelayoutsupplypy)
  below. Without a rail block, and in the Live engine always, the rails
  are ideal. `[Add Submodel]` (dynamic clamps, bus hold) is named in a note
  and left out; so are `[Driver Schedule]` and `[External Model]`.
- **Switching**: from two V-t tables per edge where given (fixture R, V and
  C included; fixture and DUT inductance not), else one (with Kd = 1 - Ku),
  else the ramp. An edge cut short by the next bit restarts the next
  table from its start, as most IBIS simulators do; pre-emphasis that depends
  on the data is only what one edge's table shows.
- **Live** keeps one output resistance per driver (the mean of the two
  states'), so the DC levels are exact but a resistance that changes through
  the edge is not; a receiver is the chord through its clamp curve. It warns
  when a waveform reaches where a clamp would conduct (above 2 mA).
- **Accurate** starts at the DC point of the last bit's state (no power-up)
  and runs the pattern once; its interconnect response is band-limited at the
  time step's Nyquist frequency and is computed over twice the run, so very
  slow tails (an AC-coupling capacitor's time constant much longer than the
  run) are approximate.
- **Corners** are the IBIS min / typ / max columns; temperature is part of
  them. Line losses do not change with the corner. Touchstone data is held at
  its last point above its highest frequency (a note says when a run goes
  past it).

### Power-aware IBIS and supply noise (`fysa/prelayout/supply.py`)

A *Supply rail* block is an ideal supply behind a series R and L to a power
node `vdd`, a series R and L from a ground node `vss` to ground, a
decoupling capacitor (with ESR and ESL) between the two, and optionally a
Touchstone PDN (FYPA's `export-z`, or any `.sNp`) whose self impedance at one
port is put in series with the power path. Both nodes are pins, so further
capacitors or S-parameter blocks can be wired to them, and both are probes.
An IBIS driver whose *Supply rail* property names the block takes its
pull-up and pull-down references from those nodes; several drivers can share
one. A topology with no rail block, or drivers that name none, is solved
exactly as before.

In the Accurate engine such a buffer is a three-terminal device (currents
into the buffer; `Vu`, `Vd` the node voltages):

    I_pad = Ku Ksso_pu Ipu(Vu - V) + Kd Ksso_pd Ipd(V - Vd) + Ipc(Vu - V) + Igc(V - Vd)
    I_vdd = -Ku Ksso_pu Ipu - Ipc + Ix(t)
    I_vss = -Kd Ksso_pd Ipd - Igc - Ix(t)

**What the IBIS documents say, and how they were read.** `ibis.org` is not
reachable from the machine this was written on by direct download. The
texts were read through a web-fetch tool that returns answers and short
quotations about a page, not the raw page; the rules below were each asked
for and quoted back from these documents, but the full specification text
was not read line by line, and the IBIS 5.0 / 7.2 specification files
themselves came back cut off before the relevant keywords. Treat the
section references as "the BIRD that the specification incorporates".

| Rule used | Document it was checked against |
|---|---|
| `[Composite Current]` is an I-t table under a `[Rising Waveform]` / `[Falling Waveform]`, "time-correlated with the V-T data above it", for the same fixture; it "includes all of the current through the [Pullup Reference] terminal" (and the power clamp's when that shares the terminal) | BIRD95.6, "Power Integrity Analysis using IBIS" (Huq, Arumugham, Yang, Ross; accepted by the IBIS Open Forum 7 October 2005), keyword text |
| The table holds pre-driver, crowbar, on-die bypass and termination current besides the output stage's | BIRD95.6 revision history and its "Internal Current Paths" figure (IBIS 7.2 Figure 20) |
| How a simulator uses the table is not specified ("documents what is in the model, not how the information is processed") | BIRD95.6 |
| `Ksso_pd(Vt) = Isso_pd(Vt) / Isso_pd(0)`, `Ksso_pu(Vt) = Isso_pu(Vt) / Isso_pu(0)`; currents `Kpd(t) Ipd Ksso_pd`, `Kpu(t) Ipu Ksso_pu`; `Vt_pu` = nominal rail minus the instantaneous one (5.0 V at 4.7 V gives 0.3), `Vt_pd` = the ground node's rise; updated every time step; tables from -Vcc to +Vcc | BIRD98.3, "Gate Modulation Effect (table format)" (Muranyi, Girardi, Bernardi, Izzi, Ross; accepted 2 November 2007) |
| "The algorithm itself is not officially standardized" | BIRD98.3 |
| `[Pin Mapping]` columns `pulldown_ref pullup_ref gnd_clamp_ref power_clamp_ref ext_ref`; equal bus labels are shorted | IBIS 7.2, section 5 (the part of the file that was returned) |
| Simulators have only the pull-up reference current, so "can only assume" the pull-down reference current | "IBIS PDN Feature Studies", L. Wang / R. Wolff, IBIS Summit at DAC, 7 June 2011 (a presentation: secondary) |

One thing could not be settled: the fetch tool reported BIRD98.3 as tying the
pad to Vcc for both ISSO tables, which is inconsistent with its own
`Isso_pu(0) = Ipu(Vcc)` (that needs the pad at ground). FYSA only uses the
ratio `Isso(Vt) / Isso(0)`, so this does not change what it computes.

**FYSA's own choices** (none of these is from the specification):

- The I-V tables are looked up at the voltage between the pad and the rail
  *node*, then multiplied by `Ksso`. BIRD98.3's reference algorithm writes
  the table argument with the nominal rail.
- The extra current of an edge is
  `Ix(t) = Icc(t) - [-Ku Ipu(V) - Ipc(V) - Cup dV/dt]` in the table's own
  fixture (`Cup` = `C_comp_pullup + C_comp_power_clamp`), the mean over the
  two waveforms used for `Ku`, `Kd`. It is replayed at each edge as
  recorded: not scaled with rail voltage or load. For the fixture's own
  load the supply current FYSA draws is therefore the table's.
- `Ix` flows from the power node to the ground node (the table gives no
  ground-terminal current).
- The table's sign is taken as positive from the rail into the buffer
  (BIRD95.6 draws the arrow so and gives no rule in words). A file with the
  opposite sign would give a negative `Ix`.
- `C_comp` is a capacitor from the die to the ground node, except the
  `C_comp_pullup + C_comp_power_clamp` share, which goes to the power node.
- Clamps sit on the rail nodes when their reference voltages equal the
  pull-up's / pull-down's and `[Pin Mapping]`, if present, puts them on the
  same buses; otherwise on ideal rails, with a note.
- Beyond an ISSO table's ends its end value is held.
- Numerics: the rail nodes are solved with the pads at every time step.
  For the rail nodes and the pads whose `C_comp` ends on one, the
  resistance and inductance of their impedance at the Nyquist frequency
  are taken out of the transform and put back in discrete form (the
  resistance exactly, the inductance as backward Euler, which is
  first-order accurate in the time step), and the kernels' DC sums are
  made exact. A pad with a ground rail node has its reference conductance
  to that node, and a capacitive rail node or pair of rail nodes (a
  block's decoupling capacitor) gets one of `C / (100 dt)`; all are taken
  back out of the device currents, so the circuit solved is unchanged
  (`rail_kernels`, `exact_dc`, `SupplyTables.set_reference` in
  `fysa/prelayout/supply.py`).
- Live engine: rails stay ideal, and the run says so. Rail noise needs
  Accurate.

Results: the rail nodes as probes, and per rail block a row with supply
droop and ground bounce (worst excursion of each node from its supply
value), a pass / fail against the block's *Rail noise limit*, the
peak-to-peak noise on each quiet output that shares the rail, and how much
later the switching outputs cross mid-swing than in a second run with ideal
rails (`whatif run` prints the row and exits 1 on a failed limit; the PDF /
HTML report has a *Supply rails* table and plot).

Each check is a test in `tests/test_prelayout_supply.py` on the synthetic
models `drv_cc` (composite current: a 4 mA `sin^2` crowbar pulse of 1 pC per
edge) and `drv_pa` (also ISSO tables, `Ksso = 1 - 0.5 Vt / 1.8`) of
`tests/prelayout_ibis.py`. Regenerate the numbers with
`uv run python scripts/validate_whatif_supply.py`.

| Check | Expected | Result |
|---|---|---|
| Extra current recovered from the `[Composite Current]` tables | the 4 mA crowbar pulse built in, charge 1 pC | within 0.15 mA; charge 1.000 pC |
| Supply droop, N = 1, 2, 4 drivers through 0.02 nH, each into the fixture's 50 Ω | N L dIcc/dt of the table: 1.95, 3.89, 7.78 mV | 1.94, 3.89, 7.76 mV; volt-seconds / (N L ΔI) = 1.0000 each |
| The same through 0.1 nH | 9.73, 19.46, 38.92 mV | 9.69, 19.30, 38.27 mV; volt-seconds / (N L ΔI) = 1.0000 each |
| High level into 50 Ω with the supply 0.3 V low, `[ISSO PU]` present | Ksso = 0.91667: 0.80097 V | 0.80098 V |
| The same, model without ISSO tables | 0.83333 V | 0.83334 V |
| Low level sinking through a 5 Ω ground path, `[ISSO PD]` present | the solution of I = Ksso(I R) (V - I R) / R_on | within 0.05 mV |
| Charge from the supply over a rising edge | load 28.431 + C_comp 1.002 + pull-down 1.806 + crowbar 1.000 = 32.239 pC | 32.285 pC; less the same run with a model without the table: 1.000 pC |
| Rail block with no impedance, ground node wired to ground | the ideal-rail waveforms | within 1 µV |
| 4 switching + 1 quiet low driver, 1 nH in each rail path, loads to ground, against an implicit-Euler time-stepper | droop 300.8 mV, bounce 210.7 mV, quiet output 293.7 mV p-p | 300.5, 210.4, 293.3 mV; RMS error 0.23 % of a waveform's swing at worst, largest sample 4.1 %; edges 28.9 ps later than with ideal rails |
| The same with loads to 1.8 V | droop 197.2 mV, bounce 376.2 mV, quiet output 614.6 mV p-p | 192.8, 374.7, 613.0 mV; RMS 0.38 %, largest sample 3.7 %; edges 26.7 ps later |
| A Touchstone PDN whose port is 20 mΩ + 0.5 nH | the same droop waveform as that R and L typed in | within 2 % of the droop |
| 3 switching + 1 quiet driver with packages, lossy lines and receivers, a current-mode pair and a disabled driver on one rail (1 nH paths, 0.2 nF decoupling), typ and max corners | droop and bounce between 50 and 200 mV, the same for a 20 ns and a 60 ns step window | within 5 % of each other (a stability check, not an accuracy figure) |

The N L dI/dt rows hold while the droop is small beside the supply; at 0.1 nH
and N = 4 the rail's own effect on the current is already 1.7 %. The
time-stepper in the last rows is independent of FYSA's engine (its own
circuit equations for the synthetic driver) but takes the buffer's switching
coefficients and extra current from FYSA's extraction, so it checks the
engine, not the extraction; the extraction is checked by the first row.
There is no measurement or SPICE comparison, and no real power-aware model
has been run: no openly redistributable one was found (vendor models
carry their own licence terms and none was downloaded). The optional test
`test_vendor_power_aware_model` runs one when `FYSA_POWER_AWARE_IBIS` is set
to `FILE.ibs:MODEL`; it only checks that the model parses, gives a finite
extra current and more noise from four drivers than from one.

One more number from the tests, about the ideal-rail path rather than this
one: with a rail's ground node as its own node (no impedance), the settled
levels are the DC values within 0.02 mV, while the ideal-rail run of the
same driver straight into a resistor settles up to 3 mV off
(`test_zero_impedance_ground_node_settles_at_the_dc_level`). That offset is
in the existing engine, not introduced here.

What the power-aware model leaves out:

- **Real-model validation**: synthetic models only (above).
- **The ground terminal's current**: IBIS records the pull-up reference's
  current only; sending all the extra current to the ground node is an
  assumption. Current that in the real buffer returns through another
  supply (a core supply for the pre-driver, say) is put on this rail.
- **Scaling of the composite current** with rail voltage, load or
  temperature: none. A collapsing rail does not reduce the pre-driver or
  crowbar current. With a load unlike the fixtures the pad's share changes
  (through the I-V tables) but the extra current does not.
- **On-die decoupling inside the model**: the table's `I_byp` share is
  replayed as a current, not modelled as the capacitor it is; the rail
  block's own decoupling C is a separate, user-entered value. Entering the
  die's capacitance there as well counts it twice in part.
- **`C_comp` split**: `C_comp_pullup` / `C_comp_power_clamp` go to the
  power node and the rest to the ground node; a plain `C_comp` goes wholly
  to the ground node (a choice; IBIS does not say). `C_comp` of a buffer
  not on a rail block stays to ideal ground.
- **Slowly decaying rail networks**: the engine needs the linear network's
  response to die away within the simulated time. A lightly damped
  decoupling resonance is helped by the reference conductance above;
  loss-free lines on the drivers are not, and the run then carries a note
  that the rail waveforms are less exact; by how much is not measured by
  any test. Give lines their loss, or lengthen the run.
- **Accuracy with decoupling**: the independent time-stepper has no
  decoupling capacitor, lines or packages; with those only stability and
  independence of the window are tested.
- **Separate clamp and pre-driver rails**: one power and one ground node
  per driver. `[Pin Mapping]` is used only to tell whether the clamps share
  the pull-up / pull-down buses; bus labels are not turned into rail
  blocks, and `ext_ref` is ignored.
- **Package model coupling**: no mutual inductance between signal pins and
  supply pins, or between supply pins; the rail path is one R and L (plus
  the PDN's self impedance at one port, other ports open). `[Define Package
  Model]` / EBD / interconnect models are not read.
- **Receivers and ideal drivers** cannot sit on a rail block; receiver
  clamps keep ideal rails, and rail noise does not move a receiver's
  thresholds.
- **Simultaneous switching of different models** on one rail runs (each
  with its own tables), but only identical drivers were validated.
  Differential drivers on a rail run as two legs; `[Composite Current]` of
  a `[Diff Pin]` pair is an approximation per BIRD95 and was not checked.
- **`[External Model]`, `[External Circuit]`, `[Driver Schedule]`,
  `[Add Submodel]`**: not modelled, as elsewhere.
- **Gate modulation lag**: `Ksso` follows the rail instantly; BIRD98.3
  itself notes the real effect lags through the pre-driver.
- **Edges cut short**: the extra current of an edge is cut off when the
  next edge starts, like `Ku` and `Kd`; `[Composite Current]` tables need
  dead time to be meaningful at high bit rates.
- **Time step**: rail voltages are first-order accurate in the step; the
  sharpest feature (a transistor shutting off into a bare rail inductance)
  is where the 4 % sample error above sits.

## Targets, profiles and verdicts (`fysa/targets.py`, `fysa/profiles.py`)

- **Targets from class names** are parsed by pattern; the cases that must and
  must not match are in `test_impedance_in_a_class_name` (`50Z`, `90Z_Diff`,
  `Z50`, `DIFF100`, `100_OHM_DIFF` match; `USB3_SS`, `DDR4_1600`, `50MHZ`,
  `P3V3`, `100BASE` do not). A target taken from an interface keyword in a
  class name is an assumption, and the Checklist lists it until it is
  confirmed.
- **A net's impedance check** compares each (layer, width) row with the
  target. For a differential target it compares Zdiff of the pair's coupled
  stretches on that layer, from the field solver at each stretch's measured
  gap (length-weighted), or twice Z0 where the legs run apart. A net is off
  target when more than 5 % of its routed length is outside the tolerance, so
  a short neck at a pad does not fail it.
- **Profile limits are guide values** for a first look at one board. They are
  not any standard's compliance limits. A standard budgets a whole channel
  and often an equalising receiver; FYSA's check is the board alone, with a
  linear transmitter and receiver. Where the interface's receiver equalises,
  the eye is listed and not judged. Edit `fysa/data/profiles.json`, or add
  `~/.fysa/profiles.json`.

### What the profile numbers were checked against

Checked on 1 Dec 2026 by web search. Most of the standards are not public,
so the sources are mostly vendor application notes, datasheets and test
specifications that quote them; one is a primary document (the USB-IF loss
budget paper, read in full). Each profile's `basis` in the file says the
same in more detail.

| Profile | Confirmed | Changed by the check | FYSA's own (no standard figure found or used) |
|---|---|---|---|
| USB 2.0 | 90 Ω ±15 %; 500 ps minimum edge (the compliance test uses 300 ps); about 100 ps skew | - | Loss, return loss, eye; the standard sets no board loss budget |
| USB 3.2 Gen 1 | 20 dB total at 2.5 GHz; 6.5 dB for a Type-C host or device, package and vias included (USB-IF paper) | Skew 15 to 10 ps | Edge, swing, return loss, skew (vendor guides ask for 5 mil, about 1 ps) |
| USB 3.2 Gen 2 | 23 dB total at 5 GHz; 8.5 dB host or device, 6 dB cable (USB-IF paper) | Skew 10 to 5 ps | Edge, swing, return loss, skew |
| PCIe 3.0 / 4.0 / 5.0 | 22 / 28 / 36 dB whole channel at 4 / 8 / 16 GHz (Astera Labs' table of the PCI-SIG budgets); 85 Ω | - | Edge, swing, return loss, skew |
| PCIe 1.x | 13.2 dB whole channel at 1.25 GHz; 100 Ω in most sources | Loss 10 to 13.2 dB; impedance 85 to 100 Ω | Edge, swing, return loss, skew, eye |
| PCIe 2.0 | 13.2 dB at 2.5 GHz in one source (others give 12 and 16.5 dB); sources split between 85 and 100 Ω | Loss 12 to 13.2 dB | Edge, swing, return loss, skew |
| HDMI 2.0 | 100 Ω ±15 % at the source; skew 0.15 of a bit (25 ps); 42.5 ps minimum edge | Edge 42 to 42.5 ps | Swing, loss, return loss |
| MIPI D-PHY | Swing 140 / 200 / 270 mV; edge at least 100 ps and at most 0.3 UI (0.35 UI above 1 Gb/s) | Skew 15 to 5 ps (AMD asks for ±2 ps) | Loss, return loss, eye; impedance is 95 Ω ±10 % to 100 Ω ±20 % between vendors |
| LVDS | 260 ps minimum edge and at most 0.3 UI; 247 to 454 mV into 100 Ω; 655 Mb/s was the original standard's recommended maximum | Rate 1 Gb/s to 655 Mb/s | Loss, return loss, skew, eye |
| RGMII | 0.75 ns maximum edge (20-80 %); clock-to-data skew ±500 ps at the transmitter | - | Impedance, data-to-data skew, loss, eye |
| SGMII | Edge 100 to 200 ps | - | Swing (sources disagree), loss, return loss, skew, eye |
| DDR3 / DDR4 | 50 Ω single-ended and 100 Ω strobes (TI's guidance; JEDEC sets no trace impedance) | - | Skew (vendor rules run from about 2 ps to ±100 ps), loss, return loss, eye |
| Ethernet MDI | 100 Ω to match the cable | - | Return loss (IEEE 802.3 40.8.3.1 could not be read online), loss, skew |

Two things the check did not settle: the transmitter edge and swing of USB 3
and PCIe (they set how the eye looks, not the verdict, because those eyes are
not judged), and every return-loss figure, none of which is a standard's.
- **Verdicts**: `test_judge_marks_margins_and_failures` checks each rule
  (fail beyond a limit, warning within 10 % of it or with the impedance
  outside its window, and with no profile a failure only on a closed eye).

## Impedance along the path and TDR (`fysa/sim/tdr.py`)

- **Profile.** Each section on the shortest-delay path from transmitter to
  receiver carries the field-solved Z0 of its layer and width; a pair's
  coupled stretch carries twice its odd-mode impedance,
  Z0 sqrt((1 - kL) / (1 + kC)).
- **TDR against the profile.** On a synthetic net of 50 mm at 0.15 mm then
  30 mm at 0.4 mm (four-layer test stackup), with losses off the TDR reads
  the first section within 0.5 % of its field-solved Z0
  (`test_tdr_without_losses_reads_the_field_solved_impedance`). With losses
  on it reads 54.4 Ω against 53.8 Ω and 31.5 Ω against 29.9 Ω: series loss
  lifts a TDR trace along the line, as it does on an instrument. On an 80 mm
  pair it reads 96.3 Ω against a 94.4 Ω coupled section.
- **Distance.** Time maps to distance through the path's own delays, half an
  edge late; a width step at 50 mm appears at 50 mm.

### What it leaves out

- It is FYSA's line, pad and via models, not a 3D solution. Surface pads are
  in it ([below](#surface-pads-fysasimnetgraphpy)); via pads and plane cut-outs
  under a trace are not.
- As on an instrument, everything behind a large discontinuity reads through
  it, and features shorter than half the edge (about 3 mm at 35 ps) blur.
- Frequencies are capped at 40 GHz whatever the edge.

## Surface pads (`fysa/sim/netgraph.py`)

With *Model surface pads* on (the default), the trace inside a surface pad is
a line as wide as the pad, and the pad copper past the trace's end is an open
line of that width. The two have the pad's area.

- **Checked** on synthetic boards (`tests/test_pads.py`): the area is kept
  whichever way the pad is turned and the trace leaves it; the net's
  capacitance at low frequency is the trace's plus the pads'; and a 0.6 mm pad
  half way along a line reflects what a shunt capacitor of its size does,
  C Z0 / 2T, within 15 %.
- **Not checked against a 3D solver or a measurement.**
- The fringing field at the pad's two ends is left out, so its capacitance
  reads low, by up to about 20 % for an 0603 pad 0.12 mm over its plane.
- A pad with less than half of its area over ground or supply copper on the
  next layer (a cut-out made to raise its impedance) is left at the trace's
  width, with a note.
- Where a trace is coupled to another net inside the pad, the coupled section
  keeps its width and the pad's extra area hangs at the pad.
- Through-hole pads, the part's body and its solder are not modelled. Nor are
  pads in a signal sent to What-if.
- The impedance table and the targets judge the trace alone, not its pads.

## Via barrels (`fysa/sim/netgraph.py`)

A via is a coaxial line, 60 / sqrt(Dk) ln(D / d), with d the drilled hole.
With *Via antipads from the copper* on (the default) D is measured from the
board: on every copper layer the barrel passes, twice the distance to the
nearest ground or supply copper within 2 mm, combined as the mean of ln D.
With no such copper, D is twice the distance to the nearest ground or supply
via (to 5 mm). With neither, D is the via's pad plus 0.3 mm each side, which
was the only model before.

- **Checked** on synthetic boards only: a via through two planes with a
  1.2 mm slot reads D = 1.2 mm and the coaxial Z0 for it; a via with no
  planes and a ground via 3 mm away reads D = 6 mm; with nothing nearby the
  assumed antipad is used (`test_via_antipad_is_measured_from_the_planes`,
  `test_via_falls_back_to_the_return_via_then_to_the_assumed_antipad`).
- **Not checked against a 3D solver or a measurement.** The coaxial form is
  a reduced model. The antipad it uses is now the board's own rather than a
  guess, which is the improvement; the model itself is unchanged, and a
  via's impedance should be read as an estimate (the same order as the
  ±25 % a coaxial fallback shows against 3D results in published
  comparisons, not a figure FYSA has measured).

### What it leaves out

- The capacitance of the via's pads and of non-functional pads, the
  barrel's fringing at each plane, and coupling to neighbouring signal vias.
- The return current's actual path between planes (that is the return-path
  cavity model's job, for an aggressor's layer change).
- Back-drilling: a stub is the barrel past the last layer the net uses.
- A non-round antipad is read as the nearest edge on each layer.

## Scenarios (`fysa/whatif.py`)

A scenario runs the same analyses as the other tabs on a copy of the board
with another stackup and other trace widths, so there is no new physics to
check: only that the copy is the board one would have drawn.
`tests/test_whatif.py` draws that board and compares. A two-net design with
supplies, its traces changed from 0.15 mm to 0.2 mm and its outer dielectric
from 0.1 mm to 0.15 mm, gives the same coupling estimate, noise total and
overshoot either way, to 1 part in 10⁶.

### What it leaves out

- **Copper is not redrawn.** The supply and return-path parts of the noise
  budget read the copper as drawn. (The comparison above gives both boards
  the same copper.)
- **Traces keep their centre-lines.** A wider trace takes half of its change
  from the gap on each side. Pairs that would touch are named and not valued.
- **Pads, vias and pours** keep their size.

## Checklist (`fysa/readiness.py`)

The Checklist reports defaults in force; it computes nothing. Its tests
(`test_gaps_on_an_untouched_board`,
`test_gaps_close_as_the_setup_is_filled_in`) check that each item appears
when its default is in use and goes when the value is set. It does not know
whether a value that was typed in is right.
