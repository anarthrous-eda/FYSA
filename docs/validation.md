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
  (`tests/test_sim_channel.py`). The eye at a BER, jitter and the receive
  DFE have [their own section](#statistical-eye-jitter-and-dfe-fysasimstateyepy-jitterpy-dfepy).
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

## Statistical eye, jitter and DFE (`fysa/sim/stateye.py`, `jitter.py`, `dfe.py`)

A channel's PRBS eye shows the few hundred bits that were simulated. The
**statistical eye** gives the eye for random data at a bit error ratio
(BER, 1e-12 unless set) from the same pulse response, with its contour,
height and width at that BER, bathtub curves (BER against sampling time and
against threshold) and a jitter budget. A **receive DFE** can be added
after the transmit FFE and the receive CTLE. NRZ only.

**Method.** The signal at a sampling phase is the sum of the pulse
response's cursors (its samples one unit interval apart), each times a
symbol of plus or minus half the swing. Given the symbol being decided,
every other cursor adds or subtracts with probability 1/2, independently,
so the probability density of the inter-symbol interference is the
convolution of the cursors' two-point densities. Gaussian noise convolves
that with a Gaussian; a crosstalk aggressor adds its own cursors (or, with
no fixed phase to the victim, the average of its density over a unit
interval); jitter averages the BER over the phases the sampler visits. The
DFE takes each of its taps from the post-cursor it cancels, held to its
limit, and holds the feedback for the unit interval around the sample.

**Sources, and what could be opened** (27 Dec 2026, by web search):

| Source | Used for | Opened? |
|---|---|---|
| Sanders, Resso, D'Ambrosia, "Channel compliance testing utilizing novel statistical eye methodology", DesignCon 2004 | Cursors, densities by convolution, crosstalk as further cursor sets, the average over a sampling-jitter distribution, contours of equal probability, the bathtub; "a DFE cancels the post-cursors, so its coefficients are set equal to them" | Yes (the copy on ieee802.org) |
| Casper, Haycock, Mooney, "An accurate and efficient analysis method for multi-Gb/s chip-to-chip signaling schemes", Symp. VLSI Circuits 2002 | Peak distortion (the worst case the statistical eye must approach) and the statistical treatment of cursors | No (paywall). Cited for the method; no number is taken from it |
| IBIS 7.x, section 10 (AMI), statistical simulation | The same flow as the industry states it | No. MathWorks' "Understanding IBIS-AMI simulations" and "Model jitter and noise" were read instead: the statistical eye "is constructed based solely on the impulse response of the channel and the principle of superposition", jitter and noise are added in post-processing |
| Stephens, "Jitter analysis: the dual-Dirac model, RJ/DJ, and Q-scale", Agilent 5989-3206EN, 2004; INCITS MJSQ (TR-35-2004) | The dual-Dirac model and TJ = DJ + 2 Q RJ | No (Keysight shows only the abstract without a form; MJSQ is sold). The formulas are **derived in `fysa/sim/jitter.py`** and checked by numerical integration, below |
| A. Ran, "Suggested changes to COM", IEEE P802.3bj, May 2013 | That IEEE 802.3 Annex 93A's reference DFE has a limited coefficient range | Yes (slides 2 and 8). The annex itself was not opened; no number is taken from it |

**The jitter formula, derived.** An edge's time is Gaussian (RJ, standard
deviation σ) about one of two equally likely positions DJ apart (the
dual-Dirac model). A sampler a time x inside the eye from the edge's mean
position is wrong when the edge lands beyond it and the neighbouring bit
differs (probability ρ = 1/2 for random data):
BER(x) = ρ [½ Qf((x - DJ/2)/σ) + ½ Qf((x + DJ/2)/σ)], with
Qf(q) = ½ erfc(q/√2). Far down the tail the nearer position dominates:
BER ≈ (ρ/2) Qf((x - DJ/2)/σ). The budget's convention drops the ρ/2 and asks
Qf(Q) = BER, so Q = √2 erfcinv(2 BER), each edge closes the eye by
DJ/2 + Q σ, and with an edge either side **TJ = DJ + 2 Q(BER) RJ**. Keeping
the ρ/2 gives DJ + 2 Q(4 BER) RJ, which is what the model itself closes the
eye by; the convention is 2.9 % larger in its RJ term at 1e-12. The
statistical eye follows the model; the reported TJ follows the convention.

All numbers below are printed by `scripts/validate_stateye.py` and asserted
in `tests/test_stateye.py`, `tests/test_jitter.py`, `tests/test_dfe.py` and
`tests/test_channel_ber.py`.

| Case | Expected | Result |
|---|---|---|
| Q at BER 1e-6 / 1e-9 / 1e-12 / 1e-15 | the normal distribution's tail (scipy, an independent route) | 4.7534 / 5.9978 / 7.0345 / 7.9413 (2 Q = 14.069 at 1e-12), to 1e-9 |
| Dual-Dirac BER(x), RJ 0.015, DJ 0.2 | numerical integral of the two-Gaussian density beyond x | within 1e-6 |
| The model's eye closure, solved numerically for 1e-6 and 1e-12 | DJ + 2 Q(4 BER) RJ | within 1e-9 UI; TJ larger by 2 RJ (Q(BER) - Q(4 BER)) |
| Jitter densities (Gaussian, two Diracs, sine, all three) | variance RJ² + (DJ/2)² + SJ²/8, mass 1, bounded part within DJ + SJ | within 0.2 % |
| ISI-free channel, levels ±0.5 V, noise 70 / 80 / 100 / 150 mV: BER at the mid threshold | Qf(A/σ) = ½ erfc(A/(σ√2)): 4.5705e-13 / 2.0523e-10 / 2.8665e-07 / 4.2906e-04 | 4.5983e-13 / 2.0618e-10 / 2.8667e-07 / 4.2939e-04 (+0.61 / +0.47 / +0.01 / +0.08 %) |
| Same, BER against threshold v | ½ Qf((A - v)/σ) + ½ Qf((A + v)/σ) | within 2 % for \|v\| < 0.45 V |
| Same with 30 mV noise: eye height at 1e-6 / 1e-12 / 1e-15 | 2 (A - σ Q(2 BER)): 723.32 / 583.77 / 528.70 mV | 723.28 / 583.72 / 528.65 mV |
| Two-tap channel (main cursor 1, post-cursor 0.25): density of a one | 1/2 at 0.375 V and 1/2 at 0.625 V | 0.5 within a bin (1.25 mV) of each, to 1e-12; mean 0.5 V |
| Three cursors (0.1, 1, 0.25) | four masses of 1/4; variance 0.25 (0.25² + 0.1²) | 1/4 each to 1e-12; variance within 1 % |
| 12 random cursors within ±0.06 of a main cursor 1: eye at 1e-15 | the peak-distortion eye, 647.80 mV | 647.79 mV |
| RC channel (time constant 0.6 UI): eye at 1e-15 | the peak-distortion eye, 622.25 mV, at the same sampling phase | 620.78 mV (1.5 bins of 1.00 mV under) |
| Synchronous aggressor, flat pulse of 0.2 on an ISI-free victim | eye 0.8 V; a one at 0.4 or 0.6 V | 0.8 V within 2 bins; BER 1/4 with the threshold between them |
| Asynchronous aggressor, 0.2 for half a unit interval | masses 1/4, 1/2, 1/4 at 0.4, 0.5, 0.6 V | BER 0.125 and 0.375 at thresholds 0.45 and 0.55 V, to 1e-6 |
| ISI-free channel, RJ 0.02 UI rms and dual-Dirac DJ 0.2 UI, 128 samples a unit interval: eye closure at 1e-12 | DJ + 2 Q(4 BER) RJ = 0.4735 UI | 0.4752 UI (a sample is 0.0078 UI) |
| Same: RJ and DJ fitted to the bathtub, and TJ | 0.02 UI, 0.2 UI, TJ 0.4814 UI | 0.02012 UI, 0.2001 UI, 0.4831 UI |
| Sinusoidal jitter 0.3 UI peak to peak alone | closure 0.3 UI | 0.3125 UI |
| DFE on cursors 0.05, **1**, 0.3, -0.2, 0.1, 0.04: two taps | taps 0.3 and -0.2; cursors after: 0.05, 1, 0, 0, 0.1, 0.04; peak-distortion eye 0.31 V to 0.81 V | exact; statistical eye 0.307 V to 0.809 V |
| Same, three taps limited to 0.25 of the main cursor | taps 0.25, -0.2, 0.1; 0.05 of the first post-cursor left | exact |
| Bit-by-bit DFE fed the true bits, RC channel 0.9 UI, PRBS9 | the superposition of the equalised pulse | within 1e-9; its own decisions give the same when none is wrong |
| Bit-by-bit DFE, post-cursor 0.9, one sample forced wrong | the wrong decision is fed back and the next bits that alternate are wrong too | four errors in a row; an ideal DFE has the one |

**Against a long bit-by-bit run.** 1.2 million PRBS23 bits through an RC
channel (time constant 0.8 UI, 16 samples a unit interval) with 50 mV rms
Gaussian noise added to the samples (the eye is shut at 1e-12; the run
resolves 1e-2 to 6e-5). Errors are counted at sampling phases either side
of the centre and at thresholds off the middle:

| Sampling point | Statistical BER | Errors expected | Errors counted | Difference (standard deviations) |
|---|---|---|---|---|
| phase -0.2500 UI, threshold 0 | 1.948e-03 | 2337 | 2374 | +0.8 |
| phase -0.1250 UI, threshold 0 | 5.723e-05 | 69 | 70 | +0.2 |
| phase +0.1250 UI, threshold 0 | 1.156e-03 | 1387 | 1380 | -0.2 |
| phase +0.1875 UI, threshold 0 | 1.002e-02 | 12023 | 12277 | +2.3 |
| centre, threshold -120 mV | 2.444e-03 | 2933 | 2827 | -2.0 |
| centre, threshold +100 mV | 8.634e-04 | 1036 | 1045 | +0.3 |
| centre, threshold +140 mV | 6.056e-03 | 7267 | 7329 | +0.7 |

The run samples once a unit interval (the cursors convolved with the bits);
the test checks that against the full waveform on the first 4000 bits. It
has noise but no jitter: the statistical eye's jitter is checked only
against the closed forms above. BER below about 5e-5 is beyond the run and
rests on the method.

**On a board** (a 200 mm pair on the four-layer test stackup at 10 Gb/s,
30 ps edge, 6.1 dB at Nyquist; `tests/test_channel_ber.py`):

| Receiver | PRBS7 eye (508 bits) | Peak distortion | Eye at BER 1e-12 | Width at 1e-12 | TJ at 1e-12 |
|---|---|---|---|---|---|
| no equaliser | 798 mV | 721 mV | 718 mV | 0.83 UI | 0.17 UI |
| 2-tap DFE | 1024 mV | 964 mV | 964 mV | 0.93 UI | 0.07 UI |
| 2-tap DFE, RJ 0.01 UI, DJ 0.1 UI, 3 mV noise | 1024 mV | 964 mV | 881 mV | 0.69 UI | 0.32 UI |

With no jitter or noise set, the eye at 1e-12 is within a few millivolts
of the worst case here (the cursors that matter are few, so their worst
pattern is not rare), and the PRBS eye, with its few hundred bits, is the
optimistic one. The eye at BER is tested to lie between the two.

### What it leaves out

- **Linear, time-invariant channel**: one pulse response stands for every
  bit. A driver whose rising and falling edges differ is given the mean of
  the two.
- **Random, independent symbols**: no coding or scrambler statistics.
- **No clock recovery**: the sampling phase is the middle of the eye at the
  target BER, not where a loop would settle; no jitter is tracked.
- **Jitter is jitter of the sampling instant**, independent of the data:
  exact for the receiver's clock, an approximation for the transmitter's,
  whose effect through a band-limited channel it gives only to first order.
- **RJ, DJ, SJ and noise are numbers the user gives** (Simulation > Settings,
  *Channel equalisation and BER*; all 0 by default, so the eye then holds
  inter-symbol interference only and is optimistic). Nothing is read from an
  IBIS-AMI model; What-if mode's AMI support is separate and unchanged.
- **Crosstalk is in the method, not in the channel run**: `statistical_eye`
  takes aggressor pulse responses, but a board's channel is simulated alone,
  so its BER eye has none.
- **DFE**: taps are set from the pulse response, not adapted on data; the
  feedback is ideal (instant, a full unit interval). The statistical eye and
  peak distortion take every earlier decision as right, so **error
  propagation is not in them**. The bit-by-bit eye uses the DFE's own
  decisions and would propagate an error, but a few hundred bits rarely show
  one. Its width is read on a waveform that steps where the feedback
  changes; the BER eye's width is the one to use with a DFE.
- **The dual-Dirac fit** is to the bathtub's tails on a Q scale that takes
  the model literally (ρ/2 = 1/4); that scale is FYSA's choice. It needs a
  Gaussian tail: with RJ at 0 nothing is fitted and DJ is the eye's closure.
  Data-dependent jitter is not two Diracs, so the fitted DJ is the value
  that matches the tails, as on an oscilloscope, not the peak-to-peak.
- **The dual-Dirac TJ convention** is the conservative one (2.9 % more RJ
  term at 1e-12 than the model gives).
- **PAM4 is not done.** FYSA's eye code is NRZ throughout (there was no
  working PAM4 code to extend), so the statistical eye is NRZ only.
- **The grid**: 1024 voltage bins; a cursor moves the density by whole
  bins with the rounding carried on, so the worst case is right to a bin
  and other patterns within half a bin a cursor. Gaussians are cut off at
  10 σ: a BER under about 1e-22 means nothing. The pulse response is 64
  unit intervals long; later reflections are not in it.
- **Not compared with another tool** (PyBERT, an oscilloscope's jitter
  package, a vendor's statistical simulator). An export to PyBERT was
  planned and is not built.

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
| IBIS driver held low through a short lossless line, via or inductor into 50 Ω (Accurate) | 0 V at both ends | within 0.02 mV; the edges within 3 mV of a run with 8 times the samples |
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
- **Judging an equalised eye.** A profile can carry the standard's
  reference receive equaliser and the eye it must leave (`rx_eq`: CTLE DC
  gains and its two poles, DFE taps and tap limits, target BER, minimum eye
  height and width, and a `basis`). The channel is then run with that
  equaliser in place of the settings' CTLE and DFE (each CTLE gain is tried
  and the one with the tallest peak-distortion eye is kept, which is FYSA's
  own rule), and the statistical eye at the BER is judged against the
  limits like any other check. **No built-in profile has one**: see below.
  Until one does, an equalised interface's eye at BER is listed and not
  judged, with or without a CTLE and DFE of the user's own.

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

**Reference equalisers** (searched 27 Dec 2026 for USB 3.2, PCIe 3.0 to 5.0
and HDMI 2.0). A reference equaliser is only useful with all of its numbers:
the CTLE's poles and gains, the DFE's taps and limits, the BER, and the eye
height and width the standard asks for after it. None of the standards is
public, and no source that could be opened gave a full set:

| Interface | What was found | Source | Missing |
|---|---|---|---|
| USB 3.2 Gen 2 | The reference receiver is a CTLE with an AC gain parameter and a 1-tap DFE; Gen 1's is a passive pole-zero model | Tektronix (R. White), "Overcoming USB 3.1 compliance testing challenges", EPT, June 2015 | Poles, zero, gains, tap limit, eye limits |
| USB 3.2 Gen 2 | A USB-IF change notice adds 3 dB to the Gen 2 reference CTLE | USB-IF, "USB 3.1 CTLE" ECN (the transfer function is a figure, not reproduced) | The transfer function itself |
| PCIe 3.0 (8 GT/s) | The long calibration channel uses CTLE and DFE; the DFE is one tap of at most 30 mV; the stressed eye's height is set to the specification's VRX-SV-8G, and the receiver must then reach a BER under 1e-12 | Granite River Labs, "PCIe3-BASE and PCIe4-BASE (8 GT/s) Rx MOI", rev 1.2, 2019 | The CTLE's poles and gains, and the eye height and width, which the document names (VRX-SV-8G) but does not state |
| PCIe 3.0 | "A specific RX equalization algorithm/method is not required"; a reference algorithm is applied at the die pad | D. Froelich (Intel), "PCI Express 3.0 PHY Electrical Layer Requirements", PCI-SIG 2008 | Every number |
| PCIe 4.0, 5.0; HDMI 2.0 | Nothing usable | - | Everything |

So the mechanism is there and tested (with made-up values that are marked
as such, `tests/test_channel_ber.py`), and the built-in profiles are
unchanged: USB 3, PCIe 2 and up and HDMI 2.0 stay "listed, not judged". A
user with the standard in hand can add its `rx_eq` in
`~/.fysa/profiles.json`. Even then the verdict is a guide: the standard's
eye is at the end of a whole channel with its own jitter and crosstalk
budget, FYSA's is this board's inter-symbol interference with the jitter
and noise the user sets.

Two things the check did not settle: the transmitter edge and swing of USB 3
and PCIe (they set how the eye looks, not the verdict, because those eyes are
not judged), and every return-loss figure, none of which is a standard's.
- **Verdicts**: `test_judge_marks_margins_and_failures` checks each rule
  (fail beyond a limit, warning within 10 % of it or with the impedance
  outside its window, and with no profile a failure only on a closed eye).

## Eye masks (`fysa/sim/eye_mask.py`)

- **The shape test** treats a bit as the straight lines between its points
  (at least 128 a UI, on the curve the eye is drawn with). The size at which
  the shape touches a line is worked out exactly, so a line that clips a corner
  between two points counts. `test_segment_minimum_matches_a_dense_search`
  compares it, and the distances in volts and UI, with a search over 40,000
  points a line; `test_margin_against_an_edge_by_hand` has a margin worked out
  on paper.
- **Every bit is tested**, not the traces drawn. A Live What-if waveform is one
  period of a repeating pattern, so it is carried on to use each bit once.
- **Placement** is midway between the crossings. *Best position* moves the mask
  up to a quarter of a UI and reports the move, because it can hide a timing error.
- **The jitter allowance** widens the shape by half the peak-to-peak figure on
  each side. It is a stand-in for simulated jitter: FYSA's own, not a standard's.
- **A mask that is not for this eye is not judged**: another bit rate or test
  point, a single line against a pair's mask, or an IBIS-AMI model's output.
- **At a bit error ratio** (USB 3, HDMI 2.0): the shape is held to the boundary
  of the channel's statistical eye, middle on middle, not to simulated bits. USB
  3 is read at 1e-12; no source gave HDMI's figure, so the run's own target is
  used and shown. `test_contour_margin_by_hand` has margins worked out on paper.
  It is judged only behind a receive equaliser (the settings' CTLE or DFE, or a
  profile's `rx_eq`). FYSA has no traced figures for a standard's reference
  equaliser, so the result names the one used. The outer limit is not judged there:
  FYSA keeps only the signal after the equaliser, and a DFE's steps are not at a pin. The statistical eye has only the
  jitter that was typed in, so with no random jitter (or *Transmitter jitter*)
  set, entering the mask is a failure and clearing it is **not judged**.
- **About the strobe** (LPDDR4, and any memory whose TdIVW and VdIVW are typed
  in, DDR4 included): writes, at the memory, in the DDR timing check. The mask's
  middle sits where the strobe does after the training that is set, and midway
  between the bit's own levels. Half of the lane's worst-case crosstalk is added
  to its voltage each side, and the time it takes off the eye to its width: a
  worst case at the eye's middle and crossings, used over the whole mask (FYSA's
  own estimate). The controller's data-to-strobe skew widens it on each side.
  Where that is not set, clearing the mask is **not judged**.

### Where the built-in masks are from

Read in December 2026. *Standard*: read in the document that sets the figure.
*Quoted*: read in another document that quotes it, with the standard itself not
opened. Check a quoted figure against the standard before relying on it.

| Mask | Inner shape | Outer | Test point | Source |
|---|---|---|---|---|
| USB 2.0 receive, 480 Mb/s | 0 V at 0.15 UI; ±150 mV from 0.35 | ±575 mV | Receiving connector (TP2 hub, TP3 device) | Quoted: SMSC USB3280 datasheet, figure 6.5 (USB 2.0 Template 4) |
| USB 2.0 transmit, 480 Mb/s | 0 V at 0.075 UI; ±300 mV from 0.375 | ±475 mV; ±525 mV in a bit after a transition | Transmitting connector | Quoted: the same, figure 6.4 (Template 1) |
| PCIe 1.x receiver, 2.5 Gb/s | 175 mV p-p, 0.4 UI wide | 1200 mV p-p | Receiver pins | Quoted: PCI Express System Architecture, table 12-2; diamond is FYSA's reading |
| QSGMII receiver, 5 Gb/s | 0 V at 0.30 UI; ±50 mV at 0.5 | ±450 mV | Receiver pins | Standard: Cisco EDCS-540123 rev 1.3, table 8; diamond is FYSA's reading |
| HDMI 1.3 sink, to 1.65 Gb/s | 0 V at 0.25 UI; ±75 mV from 0.30 | ±780 mV | Sink connector (TP2) | Standard: HDMI 1.3a, figure 4-20; which time goes with which voltage is FYSA's reading |

These are judged only where FYSA simulates what they are defined with, and drawn
on any other eye:

| Mask | Shape | Judged | Source |
|---|---|---|---|
| USB 3 Gen 1 | 100 to 1200 mV p-p, 132 ps total jitter | On a channel's eye at 1e-12, equalised | Quoted: TI TIDUBB8 |
| USB 3 Gen 2 | 70 to 1200 mV p-p, 0.671 UI total jitter | The same | Standard: USB 3.1 jitter budget change notice |
| HDMI 2.0, 6 Gb/s | 150 mV p-p, 0.4 UI wide | On a channel's eye at the target BER, equalised; the link must include the cable | Quoted: ST AN5121, whose table prints 0.6 UI; its own formula gives 0.40 UI at 5.94 Gb/s, so 0.6 is read as the jitter |
| LPDDR4 write, 3200 and 4266 | 0.25 UI by 140 and 120 mV | About the strobe (`ddr`) | Quoted: TI SPRACN9F, table 3-3 |

DDR4 has no built-in mask: no source that could be opened gave its size at each
speed. Type it in from the memory maker's datasheet: `ddr --param TdIVW_ui=... --param
VdIVW_v=...` judges it about the strobe.

### What the eye masks leave out

- Random jitter, noise and any bit error ratio, except as above. Clearing a mask
  is not a compliance result.
- The test fixture, reference cable and reference equaliser of a compliance test.
- A memory's read mask, and one reference voltage shared by a whole lane.

## DDR memory interface timing (`fysa/sim/ddr.py`, `fysa/ddr_roles.py`)

`FYSA.py ddr` groups a memory interface's nets into roles, times each group
from the board, simulates the data eyes and says where each lane's strobe
sits against them. It is a **first version and a guide, not a compliance
tool**: it has no model of the controller or the memory beyond IBIS, and it
does not simulate training.

**What is computed, and from what**

- **Roles** (`fysa/ddr_roles.py`): clock pair, address / command / control,
  and per byte lane the data, mask and strobe pair, from net names and net
  classes, between a controller and its memories. The names that must and
  must not match are in `tests/test_ddr.py` (53 DDR3 and DDR4 names in
  Xilinx, NXP, TI, Intel, ST and JEDEC ball-name styles; 24 other names such
  as `SD_D0`, `HDMI_D0_P`, `DQS_EN`, `CLKOUT`). A bare name (`A3`, `CK#`,
  `WE`) counts only when the net joins the controller to a memory that the
  strobes identified. Everything recognised is listed on the Checklist as an
  assumption until it is confirmed; `--role`, `--controller`, `--memory`
  correct it.
  The Checklist shows a DDR tile only while some DDR item (open or
  dismissed) is listed; a board with no memory interface has none.
- **Flight times** are the shortest path from the controller's pin to each
  memory's pin, with the field-solved delay of each section and the via
  barrels: the same `path_delays` the SI tab's bus skew uses. On the
  synthetic board (`tests/ddr_board.py`, straight traces of known length)
  every skew equals the constructed length difference times the solved delay
  to 0.1 % (`test_skews_are_the_length_differences_times_the_solved_delay`).
- **Fly-by or tree.** On a net to several memories, each memory's branch off
  the route to the farthest one is (d(c, m) + d(m, far) - d(c, far)) / 2, the
  identity for distances in a tree. The net is called fly-by when each branch
  is shorter than half the distance along the route to the next memory's
  branch, a tree otherwise. That threshold is **FYSA's own**. The test board's
  0.8 mm stub is found to 0.01 mm, and a tee with two equal 10 mm branches
  is a tree (`test_a_tee_is_a_tree_not_fly_by`).
- **Package delay** is added per pin when the project has a pin delay table
  (`--pin-delays U1=file.csv`: pin, picoseconds; the mean where a minimum and
  a maximum are given, as AMD's UG863 asks), or the part's IBIS file gives
  the pin its own `L_pin` and `C_pin`: sqrt(L C), the delay of a lossless
  line with that total inductance and capacitance (Pozar, *Microwave
  Engineering*, 4th ed., section 2.1, v = 1 / sqrt(LC)). 2 nH and 0.5 pF
  give 31.6 ps (`test_package_delay_from_an_ibis_pin`). The file's
  `[Package]` default is the same for every pin and is not used. Why it
  matters: Intel, AMD and TI all write their skew rules from the die and ask
  for the package delay to be included (sources below), and TI's SPRAD66
  tabulates DQ package delays of about 25 to 46 ps for its SoCs, several
  times Intel's ±3.5 ps byte rule. Without package delays every skew here is
  pad to pad, and the Checklist says so.
- **Eyes** reuse the simulation engine: each data net from its driver (IBIS
  where the part has a file, else the default output resistance with FYSA's
  guide edge) to its receiver, with on-die termination as a resistance at the
  receiving pin when one is set, and the lane's other nets coupled to it as
  the noise simulation couples aggressors. A PRBS7 at the data rate gives the
  eye's height and width. Crosstalk is the peak distortion of the other
  nets' bits (the sum of the magnitudes of their cursors, Casper et al. as in
  `fysa/sim/eye.py`) at the sampling instant, and at the crossing, where it
  is turned into time through the data edge's own slope (a first-order
  conversion, **FYSA's own estimate**).
- **The strobe's position** is the strobe pair's crossing, each leg through
  its own net with a clock pattern, half a unit interval on, less the centre
  of the data eye (midway between its crossings, as the eye drawing centres
  it). Positive: the strobe is late. It assumes ideal launches: on a write
  the controller puts the strobe's edge in the middle of the bit; on a read
  the memory launches strobe and data together and the controller delays the
  strobe by half a unit interval. Checked against known answers: on a lane of
  equal nets with driver and termination equal to the line's impedance the
  strobe is within 0.3 ps of the eye's centre, the eye is half the swing high
  within 3 % and more than 0.995 UI wide, and with the lane's other nets
  beside it the strobe stays within 1 ps
  (`test_a_matched_lane_puts_the_strobe_in_the_middle_of_the_eye`). A data
  net 2 mm longer than its neighbours (11.4 ps of flight) moves the strobe
  12.9 ps against its eye on the unterminated board, within the 3 ps the
  test allows (`test_eyes_and_strobe_position`). On that unterminated board
  the strobe sits 10.8 ps late on a lane of equal lengths, because a clock
  pattern's reflections repeat every bit and a data pattern's do not; with
  50 Ω termination it is 2.3 ps
  (`test_odt_terminates_and_closer_traces_couple_more`, which also has the
  crosstalk grow from 13 mV at 1 mm pitch to 227 mV at 0.35 mm).

**Margins**

For each lane and direction FYSA finds the range of strobe positions in which
every data net is valid (`composite_window`): bit *i* is valid while the
strobe is at least a setup requirement after its eye opens and a hold
requirement before it closes. The margin is then given three ways, because
what the controller's training does differs:

| Figure | Meaning | Training it assumes |
|---|---|---|
| Setup, hold *as routed* | With the strobe where the board puts it | None |
| *Centred* | Each side, with the strobe moved to the middle of the range | The controller centres the strobe on the lane (write or read centring) |
| *Per bit* | Each side, were every bit centred on its own | The controller deskews each bit |

A lane-wide error (strobe early or late against all its data) is in the
first figure only. **The spread between the data nets of one lane stays in
the second**: moving the strobe cannot take it out. A check fails when the
centred figure is negative (the per-bit one, if the project says the
controller deskews), and warns when only the as-routed figure is.

Strobe to clock at each memory is compared with tDQSS. Outside it the check
warns that write levelling is needed (it fails if the project says the
controller does not level).

What training removes is the controller's business, and no document read
here specifies it for a given controller, so it is an input
(`--training write_levelling=yes` ...), never assumed. What the sources do
say: write levelling exists for the fly-by clock and has a limited range
(TI SPRABI1D 6.3.1.9: outside its window "the DDR3 interface may fail the
write leveling process"; Micron TN-41-13: with four devices the clock is 150
to 200 ps later at each); a PHY with per-bit deskew allows looser length
matching (TI SPRAD66, of its own PHY); and in DDR4 "training/calibration has gone from
being a luxury in DDR to being an absolute necessity", with VrefDQ calibrated
too (Micron TN-40-40). FYSA simulates none of it.

The hand-worked case (`test_margins_without_simulation_by_hand`), DDR3-1600
with eyes taken as fully open (625 ps) and no skew: write setup
312.5 - 160 = 152.5 ps, hold 312.5 - 145 = 167.5 ps; read setup
312.5 - 100 = 212.5 ps, hold 312.5 - (625 - 475) = 162.5 ps; address setup
and hold 625 - 220 = 405 ps. With the test board's skews each moves by the
constructed length times the solved delay.

**Where each number comes from: three tiers**

The numbers are in [`fysa/data/ddr_timing.json`](../fysa/data/ddr_timing.json),
each with its `basis`, as the profiles are. Checked on 27 Dec 2026 by web
search. The JEDEC standards (JESD79-3, JESD79-4, JESD209-4, JESD79-5) need a
registration and were not read; the datasheets below reproduce their tables.

*Tier 1: quoted from a datasheet table that was read.* DDR3 only.

| Parameter | DDR3-800 | 1066 | 1333 | 1600 | Source |
|---|---|---|---|---|---|
| tDQSQ, max | 200 ps | 150 | 125 | 100 | Samsung M378B1G73AH0 UDIMM datasheet Rev. 1.01 (Dec. 2010), Table 19 |
| tQH, min | 0.38 tCK | 0.38 | 0.38 | 0.38 | same |
| tDS(base) AC175 / AC150 | 75 / 125 ps | 25 / 75 | - / 30 | - / 10 | same |
| tDH(base) DC100 | 150 ps | 100 | 65 | 45 | same |
| tDQSS | ±0.25 tCK | ±0.25 | ±0.25 | ±0.27 | same |
| tIS(base) AC175 | 200 ps | 125 | 65 | 45 | same; and Micron 2Gb DDR3 datasheet Rev. G, Table 57 |
| tIH(base) DC100 | 275 ps | 200 | 140 | 120 | same; and Micron Table 57 |
| tCK | 2.5 ns | 1.875 | 1.5 | 1.25 | Micron 1Gb DDR3 datasheet Rev. L, Table 9 |

(The file also holds tDSS, tDSH, tDQSCK, tWLS, tWLH, tDIPW and tIPW from
the same table; this version does not use them.)

The base setup and hold times are defined at AC and DC levels (175 or 150 mV
and 100 mV from Vref) for a 1 V/ns input, with derating tables for other
slew rates. The derating tables were **not read**. FYSA instead refers each
base value to the Vref crossing, where it measures the eye: base + level /
(1 V/ns), so tDS 10 + 150 = 160 ps, tDH 45 + 100 = 145 ps, tIS 45 + 175 =
220 ps and tIH 120 + 100 = 220 ps at DDR3-1600. This is **FYSA's own
reading of the definition**, exact for a straight edge at the reference slew
and an approximation otherwise. It is consistent with the one worked example
read: Micron TN-41-13's Table 6 adds 88 ps and 50 ps of derating to the 45 ps
and 120 ps base values, which is 175 mV × (1 - 1/2) and 100 mV × (1 - 1/2)
(the 2 V/ns column, if that is the one it used). `--param tDS_vref_ps=...`
and its three siblings replace it with your own figure.

For **DDR4, LPDDR4 and DDR5 nothing is built in** but DDR4's clock periods
(Micron 8Gb DDR4 datasheet Rev. L). The receiver mask (TdIVW, VdIVW), tDQSQ,
tQH, tDQSS and the address setup and hold could not be read in a primary
source: the Micron and Samsung datasheets that hold them are longer than the
reader used could open, and SK hynix's datasheets refer to JEDEC. They are
**required inputs** (`--param TdIVW_ui=... VdIVW_v=... tDQSQ_ui=...
tQH_ui=... tDQSS_tck=... tIS_vref_ps=... tIH_vref_ps=...`), a high-priority
Checklist item until set, and without them FYSA reports skews, eyes and
strobe positions and no margin (`test_ddr4_has_no_built_in_device_timing`).

*Tier 2: vendor layout rules.* Each was written for that vendor's
controller, so they are listed beside the skews for information; `--rule-set`
makes one of them a warning limit.

| Rule set | DQ - DQS in a byte | CK - DQS | CK - address | Pairs | Source |
|---|---|---|---|---|---|
| Intel Agilex 7 M, DDR4 discrete | ±3.5 ps | -85 to 935 ps | ±20 ps (20 ps among each other) | under 1 ps | EMIF IP User Guide 772538, 6.3.5.4 |
| AMD Versal, DDR4 | ±100 ps | -149 to 1796 ps | - | - | UG863 rev. 1.12, item 11 |
| TI AM62x, LPDDR4 | -49 to 150 ps | 0 to 3 tCK | - | DQS 1.5 ps | SPRAD06C Table 3-7 |
| TI KeyStone I, DDR3 | - | 325 to 2175 ps at 1600, 365 to 2135 ps at 1333 | - | - | SPRABI1D 6.3.1.9 (write levelling range) |
| Micron point-to-point notes | 10 ps range (1.5 mm) | - | - | - | TN-41-13, TN-40-40, "Propagation Delay" |

The spread from ±3.5 ps to ±100 ps for the same quantity is the existing
profiles' point: there is no one skew limit, and JEDEC sets none for the
board.

*Tier 3: FYSA's own guide values.* The 15 ps (DDR3) and 10 ps (DDR4) data to
strobe guide and the 5 ps pair guide are the ones the `ddr3_dq`, `ddr4_dq`
and `ddr_clk` profiles already carry; the 120 ps and 80 ps default edges are
those profiles' too; the fly-by threshold is above. None is from a standard.

*Inputs.* Anything typed with `--param` is reported with the tier "user
input". The controller's own timing has no built-in value at all:
`ctrl_tx_skew_ps` (its data to strobe output skew, taken off both sides of
a write), `ctrl_rx_setup_ps` and `ctrl_rx_hold_ps` (its receiver), and
`ctrl_ca_offset_ps`, `ca_eye_closure_ps`, `ca_bit_tck` for the address
group. Until they are set a write margin is for an ideal controller and a
read figure is the window left for the controller, marked as such and not
judged.

### What it leaves out

- **Training is not simulated.** No write levelling, no read or write
  centring, no Vref training, no per-bit deskew: only the three margin
  figures above, and the user's word on which the controller reaches.
- **No timing model of the controller or the memory** beyond the IBIS
  buffer: no clock jitter, no duty-cycle error, no tDQSCK, no DLL or PLL
  error, no controller output skew unless typed in. The read window uses the
  memory's tDQSQ and tQH and nothing of the controller's.
- **Setup and hold are referred to the Vref crossing** by FYSA's own rule
  above; the JEDEC slew-rate derating tables and the AC-level ringback rules
  are not applied, and Vref noise is not included.
- **DDR3 only has built-in device timing**, for DDR3-800 to 1600 at 1.5 V.
  DDR3L levels, DDR3-1866 and 2133, DDR4, LPDDR4 and DDR5 need their numbers
  typed in. DDR5's receiver equalises, which the eye here does not model.
- **Net names for LPDDR4 and DDR5** (CA buses, per-channel suffixes) are not
  recognised; set their roles by hand. One clock pair per interface; x4
  nibbles, multi-rank chip selects and DIMM topologies are not treated.
- **ODT and drive strength are not chosen or optimised**: the termination is
  what the project says (none by default, which rings more than a real
  interface), as a resistance to AC ground, so the eye's height is right and
  its DC level is not (centre-tap or pseudo-open-drain).
- **The address, command and control eyes are not simulated**: their margin
  is the clock period less the skew and the setup and hold, with the eye
  taken as fully open (or less `ca_eye_closure_ps`), for a controller that
  puts the clock edge mid-bit. Fly-by loading, VTT termination and the stubs'
  reflections are in no figure; the stub lengths are only listed.
- **No power-aware simulation**: no simultaneous switching noise, no supply
  or Vref ripple in the eye.
- **Crosstalk is from the lane's own nets only** (the strongest eight), with
  the strobe's legs each simulated alone: no coupling onto the strobe, none
  between its legs (a pair's odd-mode delay differs a little from a single
  line's), none from other lanes or the address bus. The data eye is a
  PRBS7's, with the rising edge's rate both ways.
- **Flight times are of single lines**: coupling between neighbours does not
  change them, and pad and via models are the SI tab's.
- **Package delay only where supplied.** An IBIS pin's L is also in the
  simulated circuit as a lumped inductor, so its package delay is added to
  the flight times but not to the simulated strobe position (a pin delay
  table's is added to both).
- **The mask team's eye masks** are not here: `StrobePosition` is what this
  module gives them.
- **No results tab in the viewer**: the command line and the report
  (`report --ddr`) only.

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
  1 mm slot reads D = 1 mm and the coaxial Z0 for it; a via with no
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
