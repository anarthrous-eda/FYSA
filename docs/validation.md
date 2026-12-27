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
  as solid. Where a trace crosses a slot, a void or a split, the circuit
  simulation adds the opening's series impedance at the crossing
  ([Plane gaps](#plane-gaps-fysasimplanegappy)); the trace's own impedance
  over the opening is still that of a solid plane.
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
  rectangle cannot show, so for the noise a victim picks up those issues
  keep an order-of-magnitude detour estimate (about 1 nH per mm of detour
  times dI/dt). (What the opening does to the crossing trace's own signal is
  modelled: [Plane gaps](#plane-gaps-fysasimplanegappy).) Return-path lines are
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
- **Power-aware IBIS**: `[Composite Current]`, ISSO tables and supply noise
  are not modelled - the rails are ideal. `[Add Submodel]` (dynamic clamps,
  bus hold) is named in a note and left out; so are `[Driver Schedule]` and
  `[External Model]`.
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
  in it ([below](#surface-pads-fysasimnetgraphpy)), and a slot, void or split
  under the trace as its series element
  ([Plane gaps](#plane-gaps-fysasimplanegappy): named in the notes, not a
  section of the profile); via pads are not.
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

## Plane gaps (`fysa/sim/planegap.py`)

With *Model plane gaps* on (the default) and the board's copper read, a trace
that crosses an opening in its reference plane gets the opening's impedance in
series at the crossing. It reaches reflections, channels and eyes, S-parameter
export, the TDR and a signal sent to What-if (as an inductor), and the
return-path issue list shows the value ("modelled as 1.23 nH in series,
+12.5 ps"). The geometry comes from the copper polygons
(`fysa/return_path.py`, `plane_gaps`): the opening's outline, how far it runs
either side of the trace, the nets either side, whether a solid plane lies on
the next layer beyond it, and the capacitors across it.

**A closed opening (slot, void, cut-out): a series inductance.** The
low-frequency problem is magnetostatic: with the plane closed the trace's
current puts a known tangential field on it (the return-current density
I d / (pi (d^2 + y^2)) under a line current, Johnson and Graham, *High-Speed
Digital Design*, 1993, eq. 5.1); opening the plane lets flux through, and the
flux that makes the tangential field continuous across the opening, with no
net flux through it, gives the added inductance. It is an integral equation
with the kernel 1 / (2 pi R) for a half space and its image series between
two planes, solved by the method of moments with square patches and point
matching (R. F. Harrington, *Field Computation by Moment Methods*, 1968,
section 2-2, the charged plate, which has the same kernel; the aperture as a
source radiating into each side with the opening closed is Harrington and
Mautz, IEEE Trans. Antennas Propag. 24 (6), 1976, 870-873; the static
small-hole limit is Bethe, Phys. Rev. 66, 1944, 163). No constant in it is
fitted, and dielectrics do not enter. The side away from the trace is a half
space or, with a solid plane on the next layer, the space between two planes;
the trace's side is a half space (microstrip) or the space between its two
reference planes (stripline).

**A split with a solid plane beyond it: the plane pair.** No current gets
round a plane cut right across. With a continuous plane on the next layer it
goes from the cut plane's edge into the space between the two planes and out
again on the far side: each is a current fed into an endless pair of planes
at an open edge, Z = 2 (j eta h / (2 pi r0)) H0(k r0) / H1(k r0) (the radial
transmission line, Ramo, Whinnery and Van Duzer, *Fields and Waves in
Communication Electronics*, 3rd ed., section 9.3; the open edge as a magnetic
wall, as in the cavity model above), twice for the two sides. Its real part
is w mu h at low frequency: power that leaves between the planes. r0 is the
geometric mean distance of the return current's spread from itself (Grover,
*Inductance Calculations*, 1946, chapter 3), 0.43 mm for the test trace.
**Capacitors across the split** (between its two nets, within 20 mm, the four
nearest) are parallel branches: C, ESR and ESL from the settings, plus the
inductance of the stretch of gap between the trace and the capacitor.

Of these references, the Bethe paper's abstract and the 4 a^3 / 3
polarisability, and the titles and years of Harrington and Mautz and of
Booker (below), were confirmed online; the books and the page numbers are
cited from memory and were not opened.

### Checked against closed forms (`tests/test_plane_gap.py`)

- A small round hole under a distant line current: Bethe's magnetic
  polarisability 4 a^3 / 3 gives L = mu0 (4 a^3 / 3) / (pi d)^2. The solver
  is within 5 % with 80 patches and within 1.5 % with 1264, from below
  (`test_circular_hole_matches_bethe`).
- The image series between two planes and its mode (Bessel K0) form agree
  where the code changes from one to the other; a plane 200 mm beyond
  changes a slot's inductance by under 2 %; halving the patch size of the
  1 mm x 8 mm slot twice converges, the middle size within 1.5 % of the
  finest.
- The plane pair's resistance at an open edge is w mu h / 2 at low
  frequency, within 2 %.

### Checked against openEMS (3D FDTD)

`uv run python scripts/validate_plane_gap.py` prints these, and
`tests/test_plane_gap.py` holds FYSA to them. The board is the cross-check's
(`scripts/crosscheck_3d_structures.py`): a 0.4 mm trace on L1 (49.4 ohm),
0.2 mm over the L2 plane with the opening, a solid L3 plane 1.0 mm below,
Dk 4.2, lossless, planes ending in absorbing boundaries; S-parameters are
normalised to each tool's own trace impedance, 6 mm either side of the
opening. The 1 mm x 8 mm slot and the split are the stored runs of the 3D
cross-check at three meshes (67, 50 and 33 um cells), which agree with each
other to 0.01 nH, 0.05 ps and 0.02 dB at 10 GHz. The 1 mm x 4 mm and
0.5 mm x 12 mm slots were solved afterwards (`scripts/plane_gap_openems.py`,
medium mesh only) to see that the model is not right for one case only.
Nothing in the model was fitted to any of the four; the one change made
after the first extra result was in was a finer patch grid across the
opening, which is a matter of convergence (the 4 mm slot read 0.79 nH before
it, as noted at the time, not reproduced by a script now).

"Series L" is the mean of the inductance read from S11 and from the phase of
S21 up to 2 GHz. The two differ because the trace also loses a little
capacitance over the opening, which adds to one and subtracts from the other
(openEMS, 1 mm x 8 mm slot: 1.34 nH from S11, 1.15 nH from S21); FYSA's own
figure is read the same way, which makes it 0.03 nH lower than the
inductance it put in.

| Slot | Series L openEMS (nH) | Series L FYSA (nH) | Added delay openEMS (ps) | Added delay FYSA (ps) | FYSA's inductance (nH) | Half wave at or above (GHz) |
|---|---|---|---|---|---|---|
| 1 mm x 8 mm | 1.25 | 1.20 (-4 %) | 12.24 | 11.86 (-3 %) | 1.23 | 9.1 |
| 1 mm x 4 mm | 0.80 | 0.80 (0 %) | 7.41 | 7.97 (+8 %) | 0.81 | 18.3 |
| 0.5 mm x 12 mm | 1.30 | 1.20 (-8 %) | 13.63 | 11.85 (-13 %) | 1.23 | 6.1 |

S21 in dB, openEMS then FYSA:

| f (GHz) | 1 x 8 slot | 1 x 4 slot | 0.5 x 12 slot | Split |
|---|---|---|---|---|
| 1 | -0.05 / -0.03 | -0.02 / -0.01 | -0.05 / -0.03 | -0.70 / -0.83 |
| 2 | -0.17 / -0.11 | -0.07 / -0.05 | -0.21 / -0.11 | -1.31 / -1.65 |
| 3 | -0.43 / -0.23 | -0.16 / -0.10 | -0.60 / -0.23 | -1.83 / -2.40 |
| 5 | -1.50 / -0.62 | -0.47 / -0.28 | -2.62 / -0.62 | -2.65 / -3.66 |
| 10 | -5.53 / -2.08 | -2.16 / -1.01 | -4.22 / -2.08 | -4.00 / -5.82 |

How to read it:

- **Slots, low frequency.** The inductance and the delay it adds are right
  to a few percent (8 % and 13 % on the longest slot, which is already
  resonating inside the range they are read over), and S21 is within
  0.1 dB to 2 GHz.
- **Slots, higher up.** A slot resonates where it is half a wavelength long
  (Booker, J. IEE 93 part IIIA, 1946), and well before that it starts to
  send power into the board between the planes: openEMS has 11 % of the
  power reaching neither port at 5 GHz and 40 % at 10 GHz on the
  1 mm x 8 mm slot. FYSA has the reflection but none of that, so it shows
  too little loss, never too much: at a third of the half-wave frequency it
  has about half the loss in dB (-0.23 against -0.43 dB at 3 GHz, -0.40
  against -0.73 dB at 6.1 GHz, -0.11 against -0.21 dB at 2 GHz), and at
  10 GHz on the 8 mm slot -2.1 dB against -5.5 dB. The issue text names
  the half-wave frequency ("holds well below 9.1 GHz"); it is worked out
  with the highest Dk beside the plane, so it is the lowest the resonance
  can be (in the openEMS result the 8 mm slot's S21 is lowest at
  12.3 GHz).
- **Split.** The resistance is right at low frequency (7.9 ohm at 1 GHz
  against 7.4 ohm in the 3D result) and S21 is within 0.12 dB at
  1 GHz, but FYSA shows too much loss above: 0.6 dB too much at 3 GHz,
  1.0 dB at 5 GHz, 1.8 dB at 10 GHz. Its reactance is about half as large
  again as the 3D result's at 1 GHz (20.6 against 13.4 to 14.6 ohm), so the
  delay it adds reads 10.1 ps against 4.4 ps. The 3D result has what the
  model leaves out: the wave along the gap, which carries current past the
  crossing, and the field in the gap itself. Read a split's figures as the
  right size and on the pessimistic side, not as a prediction.

Why it is on by default: before it, every one of these read 0 dB and 0 ps.
With it the slots' low-frequency figures are right to a few percent and
their loss is understated above; the split's loss is overstated by the
amounts above.

FYSA only, with no 3D result to hold them to: the 1 mm x 8 mm slot with no
plane beyond reads 1.56 nH; crossed 2 mm off its middle, 1.05 nH; a 0.2 mm
split between two nets with no plane beyond and a 100 nF capacitor 3 mm
along it reads j12.1 ohm at 1 GHz (1.93 nH, 0.60 nH of it the capacitor's
ESL), and with the plane 1 mm beyond as well 0.94 + j7.5 ohm.

### What it leaves out

- **Radiation and resonance of a slot.** The inductance is the
  low-frequency value at every frequency. See above for how far off that is.
- **The capacitance the trace loses over the opening** (about 0.04 pF on
  the 1 mm slot, from the 3D result's S11 and S21), and the trace's own
  impedance there, which stays that of a solid plane.
- **Finite planes at a split.** The plane pair is endless, as in the 3D
  runs: the resonances of the real planes either side, the capacitance of a
  small copper island at low frequency, and the wave along the gap are not
  in it. Not checked on a finite board.
- **A split with no solid plane on the next layer and no capacitor across
  it** has no modelled return path: it is flagged, with the reason, and the
  line is solved as before. So is a split under a stripline, an opening
  where the plane beyond covers it only partly (between 10 % and 90 %), and
  an opening in both of a stripline's planes at once.
- **Capacitors across a split** are not checked against 3D: the branch is
  the capacitor in series with one side of a slot as long as the distance to
  it. Stitching vias beside a slot (joining the plane to the one beyond) are
  not in it.
- **Traces that share an opening.** A crossing inside a coupled stretch (a
  differential pair, or a neighbour running beside the trace there) is not
  modelled, with a note that counts them: the two currents share the
  opening, and for a pair largely cancel. Crosstalk through a shared slot is
  not modelled either.
- The trace is taken as straight over the opening, its current as uniform
  across its width, the planes as thin and lossless. Openings shorter than
  0.3 mm along the trace with the same net either side, antipads of the
  net's own vias, and an opening the trace ends over are skipped. An
  opening more than 25 mm from the crossing in any direction is taken as a
  split.
- The stripline case (the opening in one of two planes) and the case with no
  plane beyond are solved by the same code but were not run in 3D.
- A split sent to What-if is its resistance and reactance at 1 GHz, fixed.
- The noise a victim picks up from an aggressor crossing a void or split
  still uses the detour estimate of the circuit simulation section.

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
