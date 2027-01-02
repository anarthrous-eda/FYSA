# FYSA validation

Every solver is checked against closed-form answers, and the numbers are kept
here (the rule FYSA keeps from FYPA). Regenerate a table with the script named
in its section, and update this file when a solver changes.

The references are exact results and published formulas, and measurements
of three boards published by other people: a microstrip on FR-4 measured to
14 GHz (see *Measured microstrip* below, where FYSA is within the stated
bands to 14 GHz), and a stepped line and a board of
open stubs (see *Comparison with measured hardware (open data)* below).
Those are the only comparisons with hardware, and all are single-ended
microstrip. FYSA has not been compared with a commercial solver.

Where two sets of S-parameters are compared, the result is stated as one
number with a pass band: see *S-parameter comparisons* below.

FYSA has been compared with three free solvers by other authors (js-2d-fields
and MMTL in 2D, openEMS in 3D); the numbers, how far each reference is itself
settled, and every gap found are in
[FYSA against independent field solvers](validation-crosscheck.md), with the
effort the 3D solver took in [openEMS trial](3d-solver-trial.md). In short
(regenerate with `scripts/crosscheck_2d.py` and `scripts/crosscheck_3d.py`):

| What | FYSA against the reference | Reference settled to |
|---|---|---|
| Z0 of microstrip, stripline and pairs, soldermask included | within 0.5 % of js-2d-fields, 0.6 % of MMTL | 0.1 to 0.7 % |
| Effective Dk | -0.6 to +0.7 % | 1.7 % between the references |
| Resistance, 1 to 10 GHz, a pair's odd and even modes included | within 2.4 % | up to 6 % between the reference's two solvers |
| Dielectric conductance G as the simulations use it | within 0.2 % | 0.1 % |
| Through via, effective impedance | 53.2 against 56.5 ohm; 62.2 against 65.0 ohm with no ground via | 3 % (three meshes) |
| Via stub null | 19.1 against 20.2 to 20.8 GHz (FYSA 5 to 8 % low) | 3 % (three meshes) |
| Trace over a 1 mm x 8 mm slot in its plane | S21 the same at 5 GHz (-1.50 dB), -5.71 against -5.53 dB at 10 GHz | 0.02 dB (three meshes) |
| Trace over a 1 mm split in its plane | S21 -2.64 against -2.65 dB at 5 GHz, -4.05 against -4.00 dB at 10 GHz | 0.02 dB (three meshes) |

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
  effect. The simulations get R from a second solve with the copper's surface
  drawn in by a hair (Wheeler's rule: see Losses below). G (dielectric loss) is
  included, from each slab's loss tangent and the field in it.
- **Frequency dependence** of Dk and Df, and copper roughness.
- **Non-TEM behaviour.** The quasi-static (quasi-TEM) model holds while the
  cross-section is small against a wavelength, so the solver gives a
  microstrip's low-frequency values. The simulations add the rise with
  frequency for a single trace: see [Microstrip
  dispersion](#microstrip-dispersion-fysasimdispersionpy).
- **Dielectric shape.** Dielectrics are horizontal slabs, but for soldermask,
  which follows the copper (its thickness on the board, over the trace and on
  the trace's sides);
  an inner trace sits in the resin of the ply above it. See
  `fysa/solver2d/board_xsec.py`.
- **Reference planes** for board traces are the adjacent copper layers, taken
  as solid. Where a trace crosses a slot, a void or a split, the circuit
  simulation adds the opening's series impedance at the crossing
  ([Plane gaps](#plane-gaps-fysasimplanegappy)); the trace's own impedance
  over the opening is still that of a solid plane. Ground copper beside a single
  trace is counted too: see [Ground copper beside a
  trace](#ground-copper-beside-a-trace-fysasimnetgraphpy).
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
terminations and add every coupled stretch as if all arrived together. That is
an upper bound only while both ends of every line are matched. Reflections at
the ends of an unmatched victim can take the crosstalk above the estimate: on
the coupled pair of `scripts/crosscheck_ngspice.py`, with a 15 ohm driver and an
open receiver on the quiet line, ngspice gives 271 mV at the receiver and the
Accurate engine 274 mV, against estimates of 113 mV (near end) and 97 mV (far
end). Phase 2 replaces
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
  rule on the field-solved section, and a coupled pair gets its full resistance
  matrix, so the odd and even modes differ. Dielectric loss counts only the
  field that is in each dielectric. Against another solver: resistance within
  2.4 % from 1 GHz, G within 0.2 %
  ([cross-check](validation-crosscheck.md#resistance-and-loss)). Three or more
  traces coupled at once get no resistance between them.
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
  the part (Simulation > Parts and power), else the IBIS ramp, else the global edge
  rate; a scenario's edge, when set, replaces them all.
- Drivers are **linear** (an output resistance and an edge rate, from IBIS
  where given); the nonlinear I-V curve is not simulated, except by the
  Signal Integrity tab's *Run Accurate*, which runs chosen nets through SI Lab's Accurate
  engine (`tests/test_si_accurate.py`: the same peak as *Open in SI Lab*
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
  impedance; set it per pin (Simulation > Drivers and
  receivers) where it matters.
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
  With the v2 port map the budget identifies both reference planes and
  the elements included at each port. FYSA interpolates the complex
  receiving-row, driving-column entry before taking its magnitude.
  A legacy multiport export with a die capacitor uses a different loading
  for self and transfer terms. FYSA reports this and keeps the file
  readable. Re-export from FYPA to include that shunt in all paths.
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

## S-parameter comparisons (`fysa/validation/similarity.py`)

Every comparison of FYSA's S-parameters with a reference is stated two ways,
both on the complex values:

- **RMS complex error**, `sqrt(mean(|a - b|^2))` over the points of a band
  (`rms_complex_error`). Strict: an error in delay is charged in full.
- **S-parameters similarity (SPS)**, 0 to 100 % (`similarity`), from Y.
  Shlepnev, "Evaluation of S-Parameters Similarity with Modified Hausdorff
  Distance", arXiv:2105.10057 (2021), also his IBIS summit talk of Aug 2021.
  Each sample is a point (Re S, Im S, f / f_norm); the distance from a point
  to the other curve is the distance to its nearest point; the modified
  Hausdorff distance (Dubuisson and Jain, ICPR 1994) is the mean of those;
  SPS = 100 max(1 - distance, 0); a matrix scores its worst element. f_norm
  is the paper's 1 GHz.

**Pass band.** The paper suggests, for broadband interconnects: 99 to 100
good, 90 to 99 acceptable, 80 to 90 inconclusive, below 80 bad. FYSA calls a
comparison a **pass at 90 or above**, inconclusive from 80 to 90 and a fail
below 80. The tiers are the paper's; calling "acceptable" a pass is FYSA's
choice.

    python -m fysa.validation.similarity model.s2p reference.s2p --fmax-ghz 10

prints both numbers per element and the score. The two files must have the
same ports and reference impedance.

`tests/test_similarity.py` checks it on cases worked by hand: identical
curves score 100; a constant offset d on a flat curve scores 100 (1 - d);
two points 0.1 and 0.3 away score 80; a curve sampled 20 MHz off scores
97.94 (f_norm 1 GHz) and 99.79 (10 GHz); an N-port scores its worst element.

### What is FYSA's reading, and what it leaves out

- The paper gives a one-directional distance (model against measurement)
  and a symmetric one (the larger of the two directions) and does not say
  which its examples use. FYSA uses the symmetric one unless asked.
- The paper was read as text, its equations through a text extraction; the
  formulas above agree with the IBIS slides. Simberian's own implementation
  was not available to check a score against, so **FYSA's scores have not
  been compared with Simbeor's on the same data.**
- The score depends on how finely the sweeps are sampled, because nothing is
  interpolated: a 1 % delay error on a 1 ns line to 10 GHz scores 83 at
  100 MHz steps and 94 at 10 MHz steps. State the step with a score.
- Feature Selective Validation (IEEE Std 1597.1) is not implemented: the
  standard could not be read while this was written.
- No check of passivity, causality or reciprocity of either set.

## Measured microstrip, 0.1 - 14 GHz (`ExampleDesigns/Validation_FR4_Microstrip`)

The one comparison with hardware. A 20 mm long, 0.880 mm wide microstrip
between two 2.941 mm lines on bare 1.6 mm FR-4, measured by Ziad Hatab (Graz
University of Technology) on a R&S ZVA67 with a multiline TRL calibration
(https://github.com/ZiadHatab/SMA-PCB-mTRL-kit, MIT; 279 points, 50 MHz
steps). The example's README has the geometry and the files.

Regenerate: `uv run python scripts/validate_measured_microstrip.py`
(`--write` also writes the plot and FYSA's `.s2p` into the example's
`reference/` folder). Pinned by `tests/test_measured_microstrip.py`.

**What FYSA computes.** The board is loaded and the net is turned into
FYSA's own simulation circuit at the default settings: field-solved Z0 and
effective Dk for each width, skin-effect loss with 1 µm rms Hammerstad
roughness (FYSA's default; the foil was not measured, and smooth copper
changes no figure below by more than 0.001), and the wideband dielectric.
Each end of the narrow section has FYSA's width step
([below](#width-steps-and-open-ends-fysasimdiscontinuitypy)).
The section's two-port is referenced to FYSA's own complex
characteristic impedance of the 2.941 mm line, which is what a TRL
calibration references a measurement to (Marks, IEEE Trans. MTT 39(7),
1991). **Nothing is fitted to the measured section**: Dk 4.849 and Df 0.0213
were fitted on the separate 50 Ω lines with a closed-form model, and are
used as they stand.

**The baseline** is that closed-form model (Hammerstad-Jensen with
Kirschning-Jansen dispersion, scikit-rf) predicting the same section.

RMS complex error against the measurement (S11 is the mean of S11 and S22,
S21 the mean of S21 and S12, as the baseline takes them):

| Model | S11, 0.1 - 5 GHz | S21, 0.1 - 5 GHz | S11, 0.1 - 10 GHz | S21, 0.1 - 10 GHz | S11, 0.1 - 14 GHz | S21, 0.1 - 14 GHz |
|---|---|---|---|---|---|---|
| Closed-form baseline (with dispersion) | 0.022 | 0.058 | 0.056 | 0.114 | 0.067 | 0.147 |
| **FYSA, default settings** | 0.015 | 0.006 | 0.030 | 0.013 | 0.034 | 0.018 |
| FYSA, no width steps | 0.022 | 0.054 | 0.054 | 0.108 | 0.065 | 0.137 |
| FYSA, smooth copper | 0.014 | 0.006 | 0.030 | 0.014 | 0.034 | 0.019 |
| FYSA, dispersion off | 0.011 | 0.021 | 0.051 | 0.102 | 0.094 | 0.196 |
| FYSA, lossless | 0.026 | 0.028 | 0.051 | 0.061 | 0.071 | 0.102 |
| FYSA, real reference impedance | 0.018 | 0.006 | 0.039 | 0.015 | 0.056 | 0.026 |

**With the width steps in, FYSA is well ahead of the baseline**, which has none:
the S21 error is a tenth to an eighth of it. Without them the two score the same.
Both have Kirschning and Jansen's dispersion. The step formula is a published one
and nothing in it was adjusted to this board.

Similarity of the same curves (f_norm 1 GHz, 50 MHz steps, both directions),
and of the whole 2 × 2 matrix (worst element), which is what the command
line gives for `fysa_line_90ohm_step.s2p` against `line_90ohm_step.s2p`:

| Band | S11 | S21 | Whole matrix | Verdict |
|---|---|---|---|---|
| 0.1 - 5 GHz | 99.0 | 99.5 | 98.0 | pass (acceptable) |
| 0.1 - 10 GHz | 97.9 | 98.9 | 96.4 | pass (acceptable) |
| 0.1 - 14 GHz | 97.4 | 98.5 | 94.9 | pass (acceptable) |

![FYSA and the measurement](../ExampleDesigns/Validation_FR4_Microstrip/reference/fysa_vs_measured.png)

### Where the rest of the error is

What is left is mostly in S11: the RMS difference of the magnitudes alone is
0.014 (S11) and 0.004 (S21) to 5 GHz, 0.026 and 0.010 to 10 GHz, 0.029 and
0.010 to 14 GHz. The phase of S21 now follows the measurement:

| Frequency | Phase lag of S21, measured | FYSA | FYSA, no width steps |
|---|---|---|---|
| 1 GHz | 49.4° | 49.3° | 2.5 % short |
| 2 GHz | 90.3° | 89.8° | 3 % short |
| 5 GHz | 229.0° | 228.7° | 3 % short |
| 10 GHz | 457.5° | 456.7° | 2.7 % short |
| 14 GHz | 645.9° | 648.0° | 2.2 % short |

1. **The width steps were the missing delay.** Without them FYSA and the
   closed-form baseline are both 2 to 3 % short at every frequency from 1 GHz up.
   The step's capacitance on the wide side and its inductance make that up
   within 0.6 %.
2. **Dispersion.** On the 2.941 mm line itself the measured effective Dk rises
   with frequency, and FYSA's does too:

   | Frequency | Effective Dk, measured | FYSA | Loss dB/cm, measured | FYSA |
   |---|---|---|---|---|
   | 1 GHz | 3.623 | 3.630 | 0.032 | 0.037 |
   | 2 GHz | 3.625 | 3.626 | 0.064 | 0.073 |
   | 5 GHz | 3.689 | 3.690 | 0.174 | 0.182 |
   | 10 GHz | 3.840 | 3.853 | 0.370 | 0.367 |
   | 14 GHz | 3.946 | 3.978 | 0.571 | 0.519 |

   With dispersion off it falls (3.478 at 14 GHz), because the wideband
   dielectric lowers Dk. The baseline's model recomputed (`--closed-form`, needs
   scikit-rf: `uv run --with scikit-rf python
   scripts/validate_measured_microstrip.py --closed-form`) reproduces the
   baseline's errors within 0.001, which confirms the error definition is the
   same.
3. **Loss** on the 2.941 mm line is 16 % high at 1 GHz (0.005 dB/cm), right at
   10 GHz and 9 % low at 14 GHz. The Df was fitted with another model. Roughness
   adds little (0.036 dB/cm at 1 GHz with smooth copper, 0.037 with it).

### What it leaves out

- One board, one geometry, one laminate: single-ended bare microstrip.
  No stripline, pair, soldermask, via or connector has been compared with
  a measurement.
- Dk and Df are fitted (on other lines, with another model), so absolute
  delay and loss are not predicted from a datasheet here. The fit model has
  the same dispersion formula, so FYSA's match on the 2.941 mm line above is
  partly circular. The narrow section is the test, and Dk was not refitted.
- Geometry is from the CAD files; the boards were not cross-sectioned.
- The measurement's own uncertainty is not established. The spread between
  calibration variants (`reference.json`) is up to 0.033 in S to 5 GHz and
  0.085 to 14 GHz (largest values, not RMS), so differences of a few
  hundredths are not resolved by this data.
- Above 14 GHz the data's author calls the data unreliable.

## Microstrip dispersion (`fysa/sim/dispersion.py`)

A microstrip's field is partly in the board and partly in air. As frequency
rises more of it moves into the board, so the line slows down and its
impedance changes. The field solver gives the low-frequency values; the
simulations put Kirschning and Jansen's ratios on them (effective Dk:
Electronics Letters 18(6), 1982; power-current impedance: Jansen and
Kirschning, AEÜ 37, 1983). The papers are not free to read. The coefficients
and ranges are from the [Qucs technical
papers](https://qucs.sourceforge.net/tech/node75.html) and agree term by term
with the sources of Qucs and scikit-rf.

On by default (Simulation > Settings, *Microstrip dispersion*). It starts at
DC and grows smoothly; there is no switch-over frequency. The effective Dk at
10 GHz rises by about 10 % for 2.9 mm over 1.55 mm, and by under 0.5 % for
0.15 mm over 0.1 mm.

| Check (`tests/test_dispersion.py`) | Reference | FYSA |
|---|---|---|
| L and C at 10 GHz, 1.5 mm on 0.8 mm, Dk 4.4, js-2d-fields full-wave | 311.5 nH/m, 119.06 pF/m | 310.1 and 119.08 (without dispersion 3.4 % and 1.0 % low) |
| Rise in effective Dk from 2 GHz, 0.4 mm on 0.2 mm, openEMS finest mesh | +0.48 % at 10 GHz, +1.57 % at 20, +2.98 % at 30 | +0.55 %, +1.49 %, +2.56 % |
| Measured microstrip to 14 GHz | above | S21 error down in every band, S11 above 5 GHz |

- **Not counted twice.** The wideband dielectric makes the material's Dk
  fall with frequency. That is a different effect: it scales the board's Dk
  and the line's effective Dk alike, and the ratio here multiplies it. On the
  measured 2.941 mm line the two together follow the measured effective Dk
  within 0.5 % from 1 to 14 GHz.
- **Causality.** The formula is not exactly causal. For a step into 100 mm of
  line (20 to 500 ps edges, 0.1 and 1.55 mm boards), what arrives before
  light in air could is at most 0.15 % of the step.
- **Range.** Published for w/h 0.1 to 100, Dk 1 to 20 and a height up to 0.13
  of the wavelength in air (25 GHz on a 1.55 mm board; 390 GHz on 0.1 mm). The
  impedance formula covers w/h to 10, Dk to 18 and 0.1 of a wavelength. Beyond,
  w/h and Dk are held at the limit, the impedance ratio is held, and the
  effective Dk runs on towards the board's Dk. The result's notes say so where
  it matters.

**What it leaves out**

- **Coupled traces**, pairs included, are solved without it. A result's notes
  say so where a single trace there would change by more than 1 % at the
  signal's fastest edge.
- **Ground copper beside a trace.** The line is solved with it, but gets a
  plain microstrip's dispersion, which is likely too much.
- **Soldermask** counts only through the low-frequency effective Dk, and
  several plies through their combined Dk. The stored full-wave masked trace is
  too thin to show dispersion, so the masked case is unchecked where it matters.
- **Stripline** gets none. Between unlike plies it has a little.
- The Impedance tab and the 2D solver show low-frequency values.

## Width steps and open ends (`fysa/sim/discontinuity.py`)

Where a trace on an outer layer changes width, a pad included, or ends open, the
simulation adds the capacitance and inductance of the field there. Step: Gupta,
Garg, Bahl and Bhartia, *Microstrip Lines and Slotlines*, 2nd ed., 1996. Open
end: Kirschning, Jansen and Koster, Electronics Letters 17(3), 1981. Neither was
opened; both are as printed in the [Qucs technical
papers](https://qucs.sourceforge.net/tech/node75.html). On by default
(Simulation > Settings, *Width steps and open ends*).

Against FYSA's own 3D solves of a 0.2 mm board (`scripts/validate_steps.py`, runs
stored in `tests/data/crosscheck/steps_3d.json`):

| Widths (mm) | C, 3D (fF) | C, FYSA | L, 3D (pH) | L, FYSA |
|---|---|---|---|---|
| 0.4 to 0.2 | 2.1 | 1.8 | 0.3 | 3.6 |
| 0.8 to 0.4 | 5.2 | 3.5 | 3.5 | 3.6 |
| 0.8 to 0.2 | 8.9 | 9.4 | 12.4 | 15.6 |
| 1.6 to 0.4 | 21.2 | 18.8 | 22.3 | 15.6 |
| 1.2 to 0.15 | 18.6 | 24.2 | 25.5 | 22.6 |
| 0.4, open end | 10.5 | 9.9 | | |
| 1.6, open end | 38.4 | 36.4 | | |

- **Measured boards.** The 90 ohm section [above](#measured-microstrip-01---14-ghz-exampledesignsvalidation_fr4_microstrip):
  S21 error to 14 GHz 0.137 to 0.018. The stepped line: the first transmission
  minimum 2.04 to 2.00 GHz (1.93 measured). Open stubs: 2.9 to 3.5 % low on one,
  0 % on the other.
- **Published ranges.** Steps of 1.5 to 3.5 in width, Dk to 10 (C, 10 %); to 5
  (L, 5 %). Below 1.5 C goes to 0 at equal widths; above 5 L is held.

**What it leaves out**: coupled traces, junctions of three traces, inner layers,
a trace's end at a via, traces with ground copper beside them, bends, and SI Lab.

## Ground copper beside a trace (`fysa/sim/netgraph.py`)

With *Ground copper beside traces* on (the default) and the board's copper read,
ground or supply copper poured close beside a single trace is measured from the
board (up to 2.5 times the height over the plane away) and the trace is solved
with it, taken to be at the plane's potential.

- **Checked** against one measured coplanar line, 1.7 mm wide with 0.5 mm gaps
  on 1.55 mm FR-4: 52.9 ohm against 51.4 measured, effective Dk 2.77 against
  2.82. As a microstrip it read 67.0 ohm and 3.17.
- **Where it counts**: the simulations, the board's trace panel, the Impedance
  tab's table and colours, Board check, scenarios, reports and `FYSA impedance`
  (`fysa/side_copper.py`). Where the copper beside a trace changes along it, Z0
  is the mean over the length and a target is checked on each part.
- **Clearance view** (*Clearance…* in the trace panel): the same solve with
  every distance raised to the clearance tried, up to 5 heights over the plane.
  On the thin dielectrics tried (0.07 mm, a 0.12 mm trace) copper on both sides
  at 2.5 heights still takes off 1.9 to 2.9 %, which the rest of the tool leaves
  out; at 5 heights 0.25 to 0.4 %.
- **Left out**: coupled traces and every differential impedance, the
  calculator, and copper that is not tied to the plane by vias nearby (it is
  taken as tied).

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
  IBIS-AMI model; SI Lab's AMI support is separate and unchanged.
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

## SI Lab (`fysa/prelayout`)

SI Lab simulates a topology drawn on its schematic (no board) with two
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
| A board signal sent to SI Lab (`P1V_TRACE` on the Sandbox) | the line's C per mm and length as board mode solves them | exact; 30 mm |
| IBIS-AMI flow with a stand-in library | AMI_Init gets the impulse and the parameter string; AMI_GetWave runs past Ignore_Bits; the equalised probe and row appear | as expected (`tests/test_prelayout_extras.py`) |
| A transmitter model that changes nothing | the signal the AMI chain rebuilds (stimulus through the model and the channel's impulse response) equals the Live pad waveform | within 1 % of the swing |
| An aggressor on coupled lines into an AMI receiver | AMI_Init gets two impulse rows (channel, aggressor) | 2 |
| A victim between two clock lines, sent with its aggressors | one 3-line coupled block per section, 42 mm in all, two drivers with their own patterns | as expected |

On Altera's Agilex 5 GPIO models (an LVDS `tds13_out_*` driver over a 150 mm
pair into `tds13_in_e0t100`, 1.25 Gb/s PRBS7), the two engines agree on the eye
(664 mV, 0.99 UI) and differ, as they should, on overshoot with pre-emphasis
on (Live 239 mV, Accurate 163 mV). That run is the optional test
`test_agilex_lvds_link` (set `FYSA_AGILEX_IBIS` to the file).

### What SI Lab leaves out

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
  and stubs drawn as lines, and a board's via sent to SI Lab against board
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

### Shared multiport supplies

Each *Multiport PDN* represents one physical supply with a common board
return. Each bound *Supply rail* selects one port. An IBIS driver's supply
pins connect to that rail's local VDD and VSS. Several drivers can use the
same rail. A quiet monitor uses a rail without a switching driver. The
*Accurate* and *Transient Simulator > Circuit* engines use the same model.
The *Live* preview holds the drivers on ideal rails.

For a positive current drawn at port j, the drop at port i is
`sum_j Z[i,j] I[j]`. The solver retains complex phase and the actual
receiving-row, driving-column direction. Each physical port has a current
unknown. The added circuit equations are

```text
I drawn by local circuit = I from PDN
VDD + (Z + diag(Rextra + jw Lextra)) I = Vnom
```

This formulation accepts singular board matrices, including coincident
ports in a lumped FYPA model. Each group gets its own unknowns, even when
two groups load the same file. The local decoupler spans VDD and VSS.
The Touchstone matrix specifies voltage relative to the common return.
Separate VSS bounce comes from explicit local return paths. A rail-to-return
file alone cannot determine independent power and ground conductor voltages.

The unbound ports default to open circuit. With a set of resistive or
shorted terminations b around the nominal bias, the impedance retained
at the bound ports a is `Zaa - Zab (Zbb + Rb)^-1 Zba`. This is evaluated
at the input frequencies by solving for the terminating currents. A
redundant short must satisfy the same equations. A termination represents
an AC shunt to nominal, so it draws no current at the unloaded bias.

The real and imaginary impedance samples are interpolated separately.
The first and last samples bound the usable band. The DC operating point
uses the real part at the solver's 1 Hz floor. A sweep starting above DC
generates an advisory. If the simulation exceeds the upper band, it uses
the last sample and records a warning. The time step and run duration
must resolve the fastest transition and longest significant resonance.

Two numerical screens generate advisory notes. The sampled Hermitian
part of Z is checked for negative eigenvalues beyond rounding tolerance.
A tapered inverse transform flags more than 5% of impulse energy in the
negative-time half outside a four-sample guard. This is a finite-band
causality check. A long, slowly decaying response can also trigger it.
Neither screen certifies a continuous-frequency model or repairs the file.

**Results > PDN** shows the imported matrix at the assigned ports after
unused-port termination. Source attribution multiplies each port's
recorded current spectrum by its complex transfer path. The record is
treated as periodic, so endpoints of a single step can wrap. The sum
retains phase and excludes local path and return drops. Use the solved
VDD minus VSS trace for timing and peak measurements. A positive port
current supplies the load. The ideal-eye comparison keeps the configured
nominal bias and removes the shared impedance and local supply parasitics.

[test_multiport_solver.py](../tests/test_multiport_solver.py) checks
asymmetric complex transfer terms, coincident ports, DC bias, local
components, terminated ports, opposing phasors and a resistive quiet
victim against independent circuit equations. The
[packaged examples](../ExampleDesigns/Multiport_PDN/README.md) exercise
synthetic IBIS drivers and a three-port R-L network. The test suite
reconstructs the shipped data folder and runs the copied designs in both
engines. The limits in the examples are teaching values.

### Power-aware IBIS and supply noise (`fysa/prelayout/supply.py`)

A *Supply rail* block is an ideal supply behind a series R and L to a power
node `vdd`, a series R and L from a ground node `vss` to ground, a
decoupling capacitor (with ESR and ESL) between the two, and optionally a
Touchstone PDN (FYPA's `export-z`, or any `.sNp`) whose self impedance at one
port is put in series with the power path. Both nodes are pins, so further
capacitors or S-parameter blocks can be wired to them, and both are probes.
The v2 FYPA port map identifies the model already embedded at that port.
Selecting a plane or pad on a joint model still leaves downstream die
capacitors attached. Use a board-only model to remove those branches.
SI Lab checks power R, power L (including the via and package sum) and
decoupling C against the included values to a relative tolerance of one
part per million. A match is advisory. Intentional extra components remain
active. Different values and separate wired components require manual
review. A standalone rail uses one self impedance. Assign rails to a
[shared PDN](#shared-multiport-supplies) to exchange noise via all their
transfer impedances.
The transient simulator includes these model details and warnings in
the run notes under *Measurements & model*.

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
rails (`silab run` prints the row and exits 1 on a failed limit; the PDF /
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
- **Every bit is tested**, not the traces drawn. A Live SI Lab waveform is one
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
  barrels: the same `path_delays` the Signal Integrity tab's bus skew uses. On the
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
  change them, and pad and via models are the Signal Integrity tab's.
- **Package delay only where supplied.** An IBIS pin's L is also in the
  simulated circuit as a lumped inductor, so its package delay is added to
  the flight times but not to the simulated strobe position (a pin delay
  table's is added to both).
- **The mask team's eye masks** are not here: `StrobePosition` is what this
  module gives them.
- **On screen** it is the DDR page of the *Interfaces* tab: the same results as
  the command, with the setup and the timing parameters to type in.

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
- **Nets with no routed pin.** The path runs between the two open ends of the
  copper that are furthest apart by delay, from the left one (the top one
  where they lie more above each other), and the first note says which. A
  closed loop runs between its two points furthest apart. The width step
  above gives the same trace impedances and TDR without its two parts
  (`test_path_of_a_net_without_pins_starts_at_the_left_end`).

### What it leaves out

- It is FYSA's line, pad and via models, not a 3D solution. Surface pads are
  in it ([below](#surface-pads-fysasimnetgraphpy)), and a slot, void or split
  under the trace as its series element
  ([Plane gaps](#plane-gaps-fysasimplanegappy): named in the notes, not a
  section of the profile), and a via with its pads
  ([Vias from their fields](#vias-from-their-fields-fysasimviafieldspy)).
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
- The fringing field at the pad's two ends comes from *Width steps and open
  ends*. With that off, the pad's capacitance reads low, by up to about 20 % for
  an 0603 pad 0.12 mm over its plane.
- A pad with less than half of its area over ground or supply copper on the
  next layer (a cut-out made to raise its impedance) is left at the trace's
  width, with a note.
- Where a trace is coupled to another net inside the pad, the coupled section
  keeps its width and the pad's extra area hangs at the pad.
- Through-hole pads, the part's body and its solder are not modelled.
- The impedance table and the targets judge the trace alone, not its pads.

## Board mode against SI Lab (`tests/test_board_vs_silab.py`)

The same signals through both modes: run by board mode's own analyses, and
opened in SI Lab and run there. This checks that the export carries the circuit
over and that the two simulators agree. They share the field solver and the line
equations, so it does not check either against hardware.

**The export.** On the demo board every net's track length is the board file's
within 1 %, and every pin, part value and via arrives. The voltage at each
receiver per volt of the driver is within 1.5 % of the driver's voltage from
100 kHz to 1 GHz, on five example boards and with series and shunt R, L, C and
ferrite beads. `SPI_CS` is within 5.5 %: its two vias have no return via nearby.

**The waveforms**, demo board, with *Model surface pads* on in both and the
receiver clamp estimate off. The difference is at the worst moment and as an
rms, as a share of the swing:

| Signal | Stimulus | Worst | rms | Eye height, board / SI Lab |
|---|---|---|---|---|
| `SPI_SCK` | 400 Mb/s | 0.6 % | 0.2 % | 3.291 / 3.289 V |
| `SPI_MOSI` | 400 Mb/s | 0.2 % | 0.1 % | 3.298 / 3.298 V |
| `SPI_MISO` | 400 Mb/s | 0.3 % | 0.1 % | 3.298 / 3.298 V |
| `SPI_CS` (two vias) | 400 Mb/s | 2.2 % | 0.7 % | 3.299 / 3.298 V |
| `STEPPED` | 400 Mb/s | 0.3 % | 0.1 % | 3.298 / 3.297 V |
| `LINK_P` / `LINK_N` | 1 Gb/s | 2.3 % | 0.4 % | 1.583 / 1.576 V |
| `LINK_P` / `LINK_N` | 5 Gb/s | 2.4 % | 0.8 % | 1.497 / 1.486 V |

| Noise at the receiver | Peak, board / SI Lab |
|---|---|
| `SPI_SCK` into `AIN` | 15.2 / 14.3 mV |
| All four SPI lines into `AIN` | 15.2 / 13.9 mV |
| `SPI_SCK` and `SPI_MISO` into `SPI_MOSI` | 4.61 / 4.61 mV |

### Why the two can differ

- **Surface pads** are on in board mode unless switched off, and off in *Open in
  SI Lab* unless ticked there. With the pads left out the pair above is 12 % off
  at the worst moment, and the single signals 2 to 4 %.
- **Pins on a victim.** Noise takes an unmodelled pin of a victim as 1 kΩ
  (*Unmodelled pin impedance*). SI Lab gets its driver and its receivers' input
  capacitance. With nothing set on `AIN`'s pins the peaks are 10.4 and 14.3 mV.
  Set the pins' R and C and both use them, as in the table.
- **Receiver clamps** are estimated in Signal Integrity and not in SI Lab's Live
  engine, which shows more overshoot on a line that rings.
- **Neighbours.** Signal Integrity runs each net alone. Signals opened together
  in SI Lab couple.
- **Width steps and open ends** are not sent. Without them on the board either,
  `SPI_SCK` into `AIN` agrees within 2 % at every moment.
- **A via** goes as a lossless line with its inductance at 1 GHz.
- **A net slower than about 8 bits**, such as the filtered `AIN` at 50 Mb/s: the
  board's eye keeps 40 bits of the net's memory, so its levels are off. At
  2 Mb/s the two agree.

## I2C buses (`fysa/sim/i2c.py`, `fysa/i2c_bus.py`)

The *Interfaces* tab's I2C page and `FYSA.py i2c` hold each I2C bus to NXP's UM10204 Rev. 7.0
(Tables 10 and 11) at 100 kHz, 400 kHz and 1 MHz. It is **guidance, not
compliance**.

**What is computed, and from what**

- **Copper**: each trace's capacitance from the 2D field solver, with the
  ground copper beside it on a 10 % grid of distances. A via is its barrel as
  a coaxial line, times 2 for its pads (80 vias of one board: 0.20 pF each by
  their field solution, 0.10 pF for the barrel alone).
- **Devices**: leakage, capacitance and sink current typed in by you, else
  from the part's datasheet (`fysa/data/i2c_devices.json`, with the source of
  each), else for the capacitance its IBIS or pin model, else the I2C limit
  (10 µA, 10 pF, 3 mA at 0.4 V). The last is marked *assumed*. Where a
  datasheet gives only a typical capacitance, that is used and marked *typ*.
- **The edges**: the line is solved exactly as resistors and capacitors.
  Every device is tried as the driver, and the slowest edge at any device
  counts, 0.3 to 0.7 VDD. All leakage is at its largest and pulls down.
- **Pull-up range**: the largest is where the rise time meets its limit or
  the leakage takes the HIGH noise margin (0.2 VDD); the smallest is where a
  device sinks more than it is rated for or the LOW noise margin (0.1 VDD)
  goes. The suggested value is an E24 one inside it, with 10 % to spare where
  there is room.
- **Highest clock**: 1 / (tLOW + tHIGH + tr + tf) (section 7.2.1), no higher
  than the fastest mode whose limits are all met or the slowest device's
  rating. Devices whose rating is not known are listed.
  When a faster mode only fails on a limit such as the rise time, the clock its
  edges alone would allow is given beside it, as outside the standard.

**Checked against closed forms** (`tests/test_i2c.py`): the rise time against
0.8473 RC (equation 1) and the fall time against its own logarithm, to 0.01 %;
both with leakage; a line with a series resistor against small time steps, to
0.1 %; and the smallest pull-up against (VDD - VOL) / IOL (equation 2), to 1 %.

**Left out**: trace resistance, inductance and delay, which an I2C edge is far
too slow to see on a board; how fast a device's pull-down switches, so a real
falling edge is no faster than the device's own; tolerance of the pull-up and
the supply; clock stretching; and whatever is past a connector, unless you
type its capacitance in. A bus switch's channels are separate buses: a note
says what joining them adds.

## PCI Express links (`fysa/sim/pcie.py`, `fysa/pcie_links.py`)

The *Interfaces* tab's PCIe page and `FYSA.py pcie` judge each link at 2.5, 5, 8,
16 and 32 GT/s. It is **guidance, not compliance**.

**What is a lane.** A differential pair whose net or net class name says PCIe and
whose net name has a direction, or a connector's lane name (`PETp0`). It is
followed through its AC coupling capacitors, so both sides are one pair. A pair
that reaches only one part is left out and listed. Any of it can be corrected.

**How it is solved.** Each pair once, from the pads of one end to those of the
other, 50 MHz to 20 GHz, with 100 Ω differential ports: coupled traces with loss,
vias, planes crossed and the capacitors. The pins' own capacitance is left out.
Loss (Sdd21) and return loss (Sdd11 or Sdd22, the worse) are read at each
generation's Nyquist frequency.

| Check | Limit | From |
|---|---|---|
| Loss, both ends on the board | 13.2 / 13.2 / 22 / 28 / 36 dB, less 3.5 / 5 / 9 dB from Gen 3 for the root's package | The profiles above; package: TI SNLA426 (June 2023), table 2-1 |
| Loss, system board | 13 / 13.5 / 16 dB, Gen 3 to 5 | SNLA426 for Gen 3 and 5 (it gives 14 dB for Gen 4); Astera Labs, "PCI Express 5.0 Architecture Channel Insertion Loss Budget", for Gen 4 |
| Loss, add-in card | 6.5 / 8 / 9.5 dB, Gen 3 to 5 | The same (SNLA426 gives 8.5 dB for Gen 4) |
| Return loss | 8 dB | FYSA's own guide |
| Skew in the pair | 25 / 15 / 10 / 5 / 3 ps | FYSA's own guide |
| Impedance | 85 or 100 Ω ±15 % to Gen 2, then 85 Ω ±15 %; your own class target first | The profiles above. Outside is a warning |
| AC coupling | 75 to 265 nF for Gen 1 and 2; 176 to 265 nF from Gen 3 | Second-hand: answers on the TI E2E and NXP community forums. No source was found for Gen 4 and 5, which use Gen 3's range. Outside is a warning |

SNLA426 also gives 23.5 dB for the whole Gen 3 channel, against the 22 dB used.
No split of the budget was found for Gen 1 and 2, so a link that ends at a
connector has its loss *unchecked* there until you type in this board's share.

**Capacitors.** With both ends on the board, a pair without one in each leg fails.
With a connector at one end, one direction of each lane should have them here:
none or both is a warning, since a module can carry its own.

**Highest generation**: the last one, from Gen 1 up, at which nothing fails.

**Checked by** `tests/test_pcie.py`: names that are and are not lanes; a link of
known length; loss that doubles with length; the skew of 2 mm of added trace;
capacitors missing, of the wrong value and in one direction only.

**Left out**: crosstalk between lanes, the eye, jitter, transmitter and receiver
equalisation, the far board and its connector, and the device's package beyond
the root's allowance. From Gen 3 equalisation decides much of the result.
Skew between lanes and the reference clock are listed, not judged.

## USB, LVDS and MIPI links (`fysa/sim/pair_link.py`, `fysa/pair_links.py`)

The *Interfaces* tab's pages of those names and `FYSA.py usb`, `lvds` and `mipi`.
They are **guidance, not compliance**.

**What is a link.** Pairs whose net or net class name says USB, LVDS, or MIPI
(also CSI, DSI, CAM), grouped by the rest of the name. A pair is followed through
capacitors, common-mode chokes and protection parts that it passes through. The
copper on each side of a choke is counted; what is inside the choke is not.

**How it is solved.** As a PCIe pair, 1 MHz to 20 GHz. The capacitance of a
protection part is added where it is known. A termination resistor across the
pair is left out of the loss, as the port at that end stands for it. The eye is
of a PRBS7 pattern at the interface's own swing and edge, with matched ends.

| Check | Limit | From |
|---|---|---|
| USB 3 loss | 6.5 / 8.5 dB for a Type-C host or device, 20 / 23 dB for the whole channel | USB-IF, "USB 3.1 Channel Loss Budgets", rev 1.0 |
| USB 3 AC coupling | 75 to 265 nF where the board sends; 297 to 363 nF at a receiver | TI TUSB1002A datasheet |
| Protection part | 4 pF per line for USB 2.0; 0.5 / 0.3 pF for Gen 1 / Gen 2 | TI SLVA793A and its part table. onsemi AND8319 passes 0.5 pF and fails 6 pF at USB 2.0 |
| USB 2.0 eye | The USB 2.0 mask when one end is a connector, else half the swing and 0.6 UI | Mask: *Eye masks* above. The other two are FYSA's own guides |
| MIPI clock to data | 0.075 UI | AMD UG863. TI SPRACP4A asks for 0.1 UI between lanes |
| LVDS clock to data | 0.1 UI until the receiver's own figure is typed in; outside is a warning | FYSA's own guide: no published budget was found |
| LVDS termination | One resistor of 90 to 110 Ω, under 10 mm from the receiver and 12 mm at most | 100 Ω: TI SLAA840. Range: a vendor white paper. Distance: TI DS90LV048A datasheet |
| Loss for USB 2.0, LVDS and MIPI; return loss; skew in the pair; impedance; eye | The interface profile's | FYSA's own guides, except where the profile's `basis` says otherwise |

No published loss limit for a MIPI D-PHY board was found.

**Checked by** `tests/test_pair_links.py`: names that are and are not links; the
delay between a data and a clock pair of known lengths; a link through a choke and
through a protection part; its capacitance; capacitors and termination missing, of
the wrong value or too far away.

**Left out**: crosstalk, the cable and the far board, the packages, jitter and
equalisation, and the single-ended low-power and full-speed modes.

## SPI, SD and eMMC buses (`fysa/sim/clocked_bus.py`, `fysa/clocked_bus.py`)

The *Interfaces* tab's SPI and SD/eMMC pages and `FYSA.py spi` and `sd`. They are
**guidance, not compliance**.

**What is a bus.** Nets named as a clock, MOSI, MISO, IO0 to IO7, CMD, DAT0 to DAT7
or DS, grouped by the rest of the name. The host is the largest IC on the clock
unless you name another.

**How it is solved.** Each line is run as on the *Signal Integrity* tab, from each part that
drives it, and its flight time is to half of the settled level. Then, with T the
clock period and every time from the board or a datasheet:

- write setup: T/2 - (host delay + data flight - clock flight) - device setup;
- write hold: T/2 + (data flight - clock flight) - device hold;
- read setup: the wait before the host reads - (clock flight + data flight back) -
  device clock to output - host setup. The wait is T/2 for SPI, or T when the host
  reads half a clock later.

Data on both edges has T/4 to write and T/2 to read, on the data lines only. The
method for read data is the one of Analog Devices AN-1248 and Freescale AN4375. A
figure that is not known counts as zero and the check is *unchecked*, unless it
fails even so.

**Device timing**, setup / hold / clock to output in ns:

| Mode | Clock | Data | From |
|---|---|---|---|
| SD default speed | 25 MHz | 5 / 5 / 14 | A card vendor's SD 6.x datasheet (Integral PS8210), section 5.2, for all SD modes |
| SD high speed | 50 MHz | 6 / 2 / 14 | |
| DDR50 | 50 MHz | 3 / 0.8 / 7.0 (CMD 13.7) | |
| SDR50 | 100 MHz | 3 / 0.8 / 7.5 | |
| SDR104 | 208 MHz | 1.4 / 0.8 / tuned | |
| eMMC high speed SDR | 52 MHz | 3 / 3 / 13.7 | An eMMC 5.1 vendor datasheet (Intelligent Memory), tables 21 to 29, for all eMMC modes |
| eMMC high speed DDR | 52 MHz | 2.5 / 2.5 / 7.0 (CMD 3 / 3 / 13.7) | |
| HS200 | 200 MHz | 1.4 / 0.8 / tuned | |
| HS400 | 200 MHz | 0.4 / 0.4 / strobe (CMD as HS200) | Samsung KLMBG2JETD agrees |

The standards themselves were not opened. In the high-speed modes and SDR50 the host
is taken to read a whole clock after the edge the device answers.

**Tuned modes.** The host finds its own read point, so the round trip is not
judged; how far apart the data lines arrive is, against 0.1 UI. That is what
eMMC 5.1 lets the valid window lose between the device (0.575 UI) and the host
(0.475 UI) in HS200. For SDR104 it is FYSA's own guide. No readable figure was found
for the skew of HS400's read data to its strobe, so that is listed and not judged.

**Pull-ups** on CMD and data: 4.7 to 100 kΩ, the widest of the SD (10 to 100 kΩ)
and eMMC (from 4.7 kΩ on CMD) ranges. None is information only, as many hosts have
their own. A pull-up whose value cannot be read is left out, with a warning.

**Checked by** `tests/test_clocked_buses.py`: names that are and are not buses; the
highest SPI clock against 0.5 / (there + back + the parts' figures), to 0.1 %; hold
time lost to a longer clock; a resistor that cures ringing; and SD and eMMC modes
that fail with length.

**Left out**: crosstalk, clock jitter and duty cycle, chip select, the host's
shortest delay (write hold counts it as zero), and what is past a connector.

## Vias from their fields (`fysa/sim/viafields.py`)

With *Vias from their fields* on (the default), the board's copper read and a
plane round the via, a via is:

- **between two planes**, the impedance of the plane pair seen from the barrel,
  (omega mu0 h / 4) H0(2)(k d), with the vias that join the two planes shorted.
  So its inductance follows the return current, signal vias near each other
  couple, and power leaves between the planes. This is the parallel-plate part of
  the "physics-based" via models (Rimolo-Donadio, Gu, Kwark et al., IEEE Trans.
  MTT 57(8), 2009; the text was not opened);
- **outside the planes**, a short post (Goldfarb and Pucel, IEEE Microwave and
  Guided Wave Letters 1(6), 1991, as printed in the Qucs technical papers);
- **its capacitance**, a field solution of the barrel, its pads and every plane
  with its measured hole.

Against FYSA's own 3D solves at Fine of six shapes and two pairs, lossless, RMS
error to 20 GHz (`scripts/validate_via_fields.py`, runs stored in
`tests/data/crosscheck/via_shapes`):

| Via | Coaxial line, S11 | S21 | From its fields, S11 | S21 |
|---|---|---|---|---|
| base, through | 0.180 | 0.032 | 0.044 | 0.016 |
| base, stub | 0.228 | 0.123 | 0.107 | 0.126 |
| small, through | 0.166 | 0.093 | 0.013 | 0.021 |
| small, stub | 0.230 | 0.181 | 0.052 | 0.071 |
| wide antipad, through | 0.224 | 0.044 | 0.091 | 0.069 |
| wide antipad, stub | 0.180 | 0.091 | 0.052 | 0.046 |
| far returns, through | 0.166 | 0.171 | 0.035 | 0.051 |
| far returns, stub | 0.330 | 0.203 | 0.122 | 0.108 |
| thin core, through | 0.107 | 0.021 | 0.032 | 0.037 |
| thin core, stub | 0.137 | 0.073 | 0.145 | 0.067 |
| thick core, through | 0.276 | 0.095 | 0.013 | 0.033 |
| thick core, stub | 0.390 | 0.307 | 0.081 | 0.085 |
| pair, through | 0.023 | 0.048 | 0.025 | 0.006 |
| pair, no return, through | 0.198 | 0.060 | 0.026 | 0.006 |

- **Reflection through a via** is two to twenty times nearer. The pair with
  ground vias was right already.
- **Stubs gain less**, and the 0.4 mm core's not at all. On the
  [cross-check](validation-crosscheck.md#via_stub)'s stub FYSA has 214 fF against
  133, and its null 5 to 8 % low.
- S21 is worse in three rows (wide antipad and thin core through, base stub).
- One constant was chosen on these runs: how far a trace is taken to reach over
  the antipad (`TRACE_OVER`, half way between pad and hole).

**What it leaves out**: the planes' edges (no plane resonances), planes of
different nets (no path between them unless the design's vias make one), loss in
the via, capacitance between two barrels, anything not round, and any measured
via. SI Lab gets one line with the same impedance and delay at 1 GHz.

## Via barrels (`fysa/sim/netgraph.py`)

What a via is with *Vias from their fields* off, or with no plane or copper to
solve.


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
- **Not checked against a measurement.** One via has been compared with a 3D
  solver ([cross-check](validation-crosscheck.md#via_through)): the coaxial
  form came out 28 % low there, which is why it is no longer the default. The coaxial form is a reduced model. The antipad it uses is now the board's own rather than a
  guess, which is the improvement; the model itself is unchanged, and a
  via's impedance should be read as an estimate (the same order as the
  ±25 % a coaxial fallback shows against 3D results in published
  comparisons, not a figure FYSA has measured).

### What it leaves out

- The barrel's fringing at each plane, and coupling to neighbouring signal
  vias. The coaxial form puts a solid wall at the antipad's diameter where
  the board has a plane only here and there: on the reference via of the
  next section it gives the bare barrel 25 % more capacitance than a static
  solve of the barrel through its two planes.
- The capacitance of the via's pads, unless *Via pad capacitance* is on
  (next section).
- The return current's actual path between planes (that is the return-path
  cavity model's job, for an aggressor's layer change).
- A non-round antipad is read as the nearest edge on each layer.

## 3D solves (`fysa/solver3d`)

A via or plane crossing solved with *Simulate > Solve in 3D* replaces the
models of this page's via and plane-gap sections. Against stored fine-mesh
openEMS runs the error to 20 GHz is 0.01 to 0.04 (RMS, complex) at the Normal
mesh, where the fast models give 0.02 to 0.11 (0.07 to 0.34 before *Vias from
their fields* and the slot line). The solver is the same on both
sides and nothing has been measured: the table, the limits and what is left out
are in [Solve in 3D](solver-3d.md).

## Via pads (`fysa/sim/viapad.py`, `fysa/solver2d/axisym.py`)

A setting, *Via pad capacitance*, **off by default** (the reason is under
"What the checks show"). It applies only with *Vias from their fields* off:
that model has the pads in it. With it on, each pad of a via is a capacitor to
ground on the barrel at that pad's layer: in the circuit (reflections, eyes,
channels, TDR, exported S-parameters), as a capacitor block in *Open in
SI Lab*, and in the path's impedance and delay, where each piece of barrel
is shown as one short line carrying its pads, sqrt(L / (C + C pads)) and
sqrt(L (C + C pads)).

**Which pads.** One on every copper layer of the via's span, of the via's
pad diameter, except layers the importer marks as cleared (KiCad's *remove
unused layers*, an Allegro plane the via does not join) and layers a
back-drill removes. The Altium reader takes the via's one diameter on every
layer: per-layer sizes and Altium's removal of unused pads are not read.
*Unused via pads are present* off keeps only the pads on layers the net
uses and at the via's two ends, for a fabricator who removes the rest.

**The model.** No closed form was found that covers a pad smaller than the
hole in the plane beside it, which is the usual case and is all fringing
field. Johnson and Graham's formula (*High-Speed Digital Design*, Prentice
Hall 1993, eq. 7.6: C = 1.41 eps_r T D1 / (D2 - D1) pF, inches) is a
coaxial line with the pad as its inner conductor over the whole board
thickness, with ln(D2 / D1) taken as (D2 - D1) / D1; its author describes it
as "within an order of magnitude of the correct answer, but not a lot
closer" (H. Johnson, "Via Capacitance", High-Speed Digital Design Online
Newsletter vol. 5 issue 9). The equation number and that quotation were read
from the newsletter on sigcon.com, not from the book. The analytical
via-plate capacitance of Zhang, Fan, Selli, Cocchini and de Paulis (IEEE
Trans. Microwave Theory Tech. 56(9), 2118-2128, 2008) is for a barrel in a
plane's hole with no pad, and its equations could not be read from here
(only its abstract and text), so it is not used.

So the pad is **solved**: Laplace's equation on the pad's own axisymmetric
geometry, with first-order triangles, using the planar solver's assembly
routine with each triangle weighted by the radius of its centroid (exact
for first-order elements; derived in `fysa/solver2d/axisym.py`). The
geometry is the barrel, the pad at its layer's copper thickness, the nearest
reference plane above and below within 2 mm with the round hole measured
from the copper, any reference copper on the pad's own layer, the board's
dielectric (one Dk) and air beyond its faces. It is solved with the pad and
without, and the pad's capacitance is the difference. Like pads share one
solve (geometry rounded to 5 µm).

### What the checks show (`tests/test_via_pads.py`)

- **The solver against closed forms.** A coaxial line, 2 pi eps L / ln(b/a):
  within 0.1 %, also with two dielectrics side by side. Parallel plates,
  eps A / d: a disc exactly; a ring within 2 % above (its inner edge
  fringes). A thin disc alone in space, 8 eps0 a (W. R. Smythe, *Static and
  Dynamic Electricity*, 3rd ed. 1968, sect. 5.03; the section number is from
  memory, the book was not opened): within 3 % above, in a grounded can 60
  radii away and 1 % of its radius thick, both of which add.
- **A wide pad close over a solid plane** is its parallel plate plus up to
  10 % of fringe.
- **The pad model against a solve of the whole via.** The reference via:
  a 1.67 mm four-layer board, 0.2 mm to each plane, Dk 4.3, 0.3 mm drill,
  0.6 mm pads on all four layers, 0.9 mm round holes in the two planes. The
  pads come out at 0.025 pF on each outer layer and 0.045 pF on each plane
  layer, 0.140 pF together. A static solve of the whole via (barrel, both
  planes, air above and below) with one pad added gives the outer pad within
  5 % and the plane-layer pad within 8 % of that; with all four added the
  model's sum is 8 % over, because each pad is solved without its
  neighbours.
- **In the circuit.** The exported S-parameters' low-frequency delay rises
  by the pads' capacitance times R / 2 (the delay of a short lossless path
  between two resistors R is (L / R + C R) / 2): 0.140 pF x 25 Ω = 3.5 ps,
  within 1 %. The via as a whole goes from 31.8 Ω to 26.9 Ω (sqrt(L / C)
  over its pieces), and its delay in the path profile from 11.3 ps to
  13.3 ps.
- **The order of magnitude.** For the reference via FYSA's barrel is
  0.36 pF and barrel plus pads 0.50 pF; Johnson and Graham's formula gives
  0.80 pF. An earlier internal review quoted about 0.4 pF and 9 ps for one
  through via from E. Bogatin, *Signal and Power Integrity - Simplified*,
  3rd ed., ch. 8; the book was not opened for this work and its geometry is
  not known here, so this agrees in order of magnitude and proves nothing
  more.
- **Why it is off by default.** The pads are right to a few percent; the
  total is not shown to be better. Against the static solve of the whole
  reference via (0.284 pF bare, 0.414 pF with its pads), the coaxial barrel
  alone is 0.356 pF: 25 % over the bare barrel, which happens to make up
  for most of the missing pads (14 % under the whole). Adding the pads to
  it gives 0.496 pF, 20 % over. On a board with more planes the coaxial
  barrel overstates less and the pads would bring the total closer, but
  that case is not in the tests. Until the barrel's own capacitance is
  solved the same way, or the via is compared with a 3D solver, turning the
  pads on moves the error rather than removing it; both stay inside the
  ±25 % a via's impedance is quoted at, which is unchanged.

### What it leaves out

- **Not checked against a 3D solver or a measurement.** The reference is
  FYSA's own static solve of an axisymmetric via.
- The trace leaving the pad: its last pad-radius of length is still counted
  as line, so that strip's capacitance is counted twice.
- A plane's thermal spokes, slots and non-round holes (the hole is taken as
  round, at the nearest edge), neighbouring vias and pads, and planes beyond
  the nearest one each way.
- The solder mask over an outer pad, and the layers' different Dk (one
  value, the via's).
- Frequency: the capacitance is static.
- Pads of through-hole pins (a pin is one node) and component pads.
- Without the board's copper attached, or with no reference copper within
  2 mm of the via, a pad adds nothing.

## Back-drilled via stubs (`fysa/sim/netgraph.py`)

A via's stub is the barrel past the last layer the net uses; its first
resonance, c / (4 L sqrt(Dk)), is flagged against the signal's knee
frequency. Back-drilling shortens it:

- **From the design file, KiCad 10.** A via's `(backdrill (size ..) (layers
  "START" "END"))` and `(tertiary_drill ..)` (board file version 20251101,
  "Backdrill and tertiary drill support") are read. END is KiCad's
  "must-cut" layer: copper is removed from START to END inclusive (KiCad
  source, `pcb_io_kicad_sexpr.cpp` and `PADSTACK::MachiningKnockout`, read
  from the GitHub mirror). The barrel is taken to end at the must-cut layer,
  with no pad there. The drill really stops somewhere between that layer and
  the next, so this is the longest stub it can leave.
- **Altium and Allegro: not read.** Altium keeps back-drilling as drill
  pairs marked as back-drill in the layer stack and a Max Via Stub Length
  (Back Drilling) design rule whose scope picks the nets; which vias are
  drilled is worked out when outputs are made, not stored on the via, and
  FYSA does not evaluate rule scopes. (That is from the fields the Altium
  reader library exposes, not from Altium's documentation.) Nothing about
  back-drilling is known to FYSA's Allegro reader.
- **From a setting**, for those designs: *Back-drilled nets* (names with
  `*` and `?`, comma-separated) and *Stub left by back-drilling* (0.25 mm by
  default, a placeholder of FYSA's, not from a standard: use the
  fabricator's figure). Vias of those nets are cut from both ends to that
  much barrel past the last used layer. Saved in the `.fysa` project;
  `--set backdrill_nets=DDR_* --set backdrill_stub_mm=0.2` on the command
  line.

The shortened stub is what the stub check, the circuit (eyes, channels,
TDR, S-parameters) and *Open in SI Lab* get. With *Via pad capacitance*
on, the pads left on a stub load it and its resonance is found from the
line equations section by section instead (a capacitance on the open end:
cot(2 pi f delay) = 2 pi f C Z0).

- **Checked** (`tests/test_via_backdrill.py`): the resonance is the
  quarter-wave formula for one or several sections, and satisfies the
  cotangent equation with a capacitance on the end. On a six-layer
  synthetic board (0.235 mm layer pitch, Dk 4.3, in on the top, out on
  layer 3) the 0.705 mm stub resonates at 51.3 GHz; drilled through layer 5
  or 4 it is 0.47 mm and 0.235 mm, with the resonance in proportion; the
  setting leaves the length asked for. The notch in the exported S21 sits
  at the formula's frequency within 0.2 % for the full stub, a file
  back-drill and the setting. A KiCad 10 board file with a back-drilled via
  reads as drilled, beside one that is not. A back-drill through a layer
  the net uses is ignored with a note.
- **Not checked** against a board made by KiCad 10 itself (the test file
  is written by hand to the format in KiCad's source), nor against a
  measurement.

### What it leaves out

- The drill's real depth and its tolerance (see above), and the wider hole
  it leaves in the dielectric.
- Back-drills of through-hole pads (KiCad writes them on pads too; a pin is
  one node in FYSA).
- Trace properties on the board use the design file's back-drills but not
  the two settings.

## Plane gaps (`fysa/sim/planegap.py`)

With *Model plane gaps* on (the default) and the board's copper read, a trace
that crosses an opening in its reference plane gets the opening's impedance in
series at the crossing. It reaches reflections, channels and eyes, S-parameter
export, the TDR and a signal sent to SI Lab (as an inductor), and the
Board check finding (S1) shows the value ("modelled as 1.23 nH in series,
+12.5 ps at low frequency, and a resonant slot near 9.1 GHz"). The geometry
comes from the copper polygons (`fysa/return_path.py`, `plane_gaps`): the
opening's outline, how far it runs either side of the trace, the nets either
side, whether a solid plane lies on the next layer beyond it, and the capacitors
across it.

**The opening is a slot line** (`fysa/sim/slotline.py`). A slot guides a wave
along itself, resonates where it is about half a wavelength long and radiates
into what lies each side: air, or the space between two planes. The voltage
across it is a magnetic current in front of a wall on each side (the dual of a
thin wire; Harrington, *Time-Harmonic Electromagnetic Fields*, 1961, chapter 3),
solved in the spectral domain along the slot. The trace drives it with the
magnetic field its current makes on the closed plane, d / (pi (d^2 + y^2)) per
ampere, and feels its voltage weighed the same way.

- **A split** has no ends: the wave runs off both ways for ever.
- **A closed opening** is solved in sines that are 0 at its ends. Its inductance
  at low frequency comes from its true outline, by the magnetostatic aperture
  integral equation with the method of moments (Harrington, *Field Computation by
  Moment Methods*, 1968, section 2-2; Harrington and Mautz, IEEE Trans. Antennas
  Propag. 24(6), 1976; Bethe, Phys. Rev. 66, 1944), and the slot line is scaled
  to it.
- **Capacitors across it** (within 20 mm, the four nearest) are further ports on
  the slot line, closed with their C, ESR and ESL.
- **Several traces over one opening** act on each other through it, a pair's two
  among them, inside a coupled stretch as well.
- **The capacitance the trace loses** over the opening is taken off (derived, not
  published: 0.040 pF against 0.039 in the 3D result).

Nothing in it is fitted. Of these references, the Bethe paper's abstract and the
4 a^3 / 3 polarisability, and the title and year of Harrington and Mautz, were
confirmed online; the books are cited from memory and were not opened.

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
- The slot line against an independent solution in patches of the same slot,
  within 1 to 6 %.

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
Nothing in the model was fitted to any of the four.

"Series L" is the mean of the inductance read from S11 and from the phase of
S21 up to 2 GHz. The two differ because the trace also loses a little
capacitance over the opening, which adds to one and subtracts from the other
(openEMS, 1 mm x 8 mm slot: 1.34 nH from S11, 1.15 nH from S21); FYSA's own
two are 1.34 and 1.15.

| Opening | Series L openEMS (nH) | FYSA | Added delay openEMS (ps) | FYSA | Half wave at or above (GHz) |
|---|---|---|---|---|---|
| 1 mm x 8 mm slot | 1.25 | 1.25 | 12.24 | 12.31 | 9.1 |
| 1 mm x 4 mm slot | 0.80 | 0.81 | 7.41 | 7.40 | 18.3 |
| 0.5 mm x 12 mm slot | 1.30 | 1.29 | 13.63 | 13.35 | 6.1 |
| 1 mm split | 1.07 | 1.06 | 4.39 | 4.36 | - |

S21 in dB, openEMS then FYSA:

| f (GHz) | 1 x 8 slot | 1 x 4 slot | 0.5 x 12 slot | Split |
|---|---|---|---|---|
| 1 | -0.05 / -0.03 | -0.02 / -0.01 | -0.05 / -0.04 | -0.70 / -0.69 |
| 2 | -0.17 / -0.16 | -0.07 / -0.06 | -0.21 / -0.19 | -1.31 / -1.29 |
| 3 | -0.43 / -0.41 | -0.16 / -0.15 | -0.60 / -0.58 | -1.83 / -1.80 |
| 5 | -1.50 / -1.50 | -0.47 / -0.45 | -2.62 / -2.57 | -2.65 / -2.64 |
| 10 | -5.53 / -5.71 | -2.16 / -2.30 | -4.22 / -3.95 | -4.00 / -4.05 |

Within 0.05 dB to 5 GHz and 0.3 dB at 10 GHz, resonance and radiated power
included. (The lumped model before this read the 8 mm slot 0.9 dB short at 5 GHz
and 3.5 dB at 10, and the split 1.0 and 1.8 dB over.)

**Pairs.** Two 0.2 mm traces, 1.2 mm between centres, on the same board, against
FYSA's own 3D solves at Fine (`--solve` runs them again; stored in
`tests/data/crosscheck/pair_gaps`). 3D then FYSA, dB:

Over the 1 mm x 8 mm slot, RMS difference of all S-parameters to 20 GHz 0.019:

| f (GHz) | differential S21 | differential S11 | common S21 | crosstalk |
|---|---|---|---|---|
| 1 | -0.00 / -0.00 | -32.26 / -31.36 | -0.12 / -0.10 | -23.56 / -24.37 |
| 2 | -0.01 / -0.01 | -26.56 / -25.67 | -0.48 / -0.42 | -17.93 / -18.66 |
| 3 | -0.02 / -0.03 | -23.13 / -22.24 | -1.12 / -1.02 | -14.73 / -15.35 |
| 5 | -0.06 / -0.07 | -18.72 / -17.84 | -3.30 / -3.14 | -11.48 / -11.84 |
| 10 | -0.28 / -0.33 | -12.38 / -11.56 | -8.50 / -8.75 | -10.35 / -10.42 |

Over the 1 mm split, 0.020:

| f (GHz) | differential S21 | differential S11 | common S21 | crosstalk |
|---|---|---|---|---|
| 1 | -0.00 / -0.00 | -31.76 / -30.91 | -1.35 / -1.49 | -18.54 / -18.24 |
| 2 | -0.01 / -0.02 | -26.05 / -25.20 | -2.60 / -2.56 | -15.16 / -15.60 |
| 3 | -0.03 / -0.04 | -22.61 / -21.76 | -3.52 / -3.40 | -14.05 / -14.39 |
| 5 | -0.10 / -0.11 | -18.23 / -17.38 | -4.64 / -4.64 | -13.07 / -13.27 |
| 10 | -0.48 / -0.53 | -12.42 / -11.56 | -6.37 / -6.45 | -12.53 / -12.65 |

Over the slot 2 mm off its middle, 0.023.

FYSA only, with no 3D result to hold them to: the 1 mm x 8 mm slot with no
plane beyond reads 1.56 nH; crossed 2 mm off its middle, 1.05 nH; a 0.2 mm
split between two nets with no plane beyond and a 100 nF capacitor 3 mm
along it reads 2.33 + j11.3 ohm at 1 GHz (1.80 nH, 0.60 nH of it the
capacitor's ESL), and with the plane 1 mm beyond as well 1.49 + j7.4 ohm; a 1 mm
split with nothing beyond and no capacitor, 49 + j14 ohm.

### What it leaves out

- **Finite planes.** A split and the space between two planes go on for ever, as
  in the 3D runs: the resonances of real planes and the capacitance of a small
  copper island are not in it. Not checked on a finite board.
- **The trace's own copper** in the opening's field problem, and the trace's
  impedance over it beyond the capacitance it loses.
- **Capacitors across a split** are not checked against 3D. Stitching vias beside
  a slot (joining the plane to the one beyond) are not in it.
- **Traces on opposite sides of a plane** do not couple through its opening.
- **Shape.** An L-shaped slot has its true inductance but the resonance of a
  straight one. An opening longer along the trace than across is an inductance
  only.
- The planes are thin and lossless. Openings shorter than 0.3 mm along the trace
  with the same net either side, antipads of the net's own vias, and an opening
  the trace ends over are skipped. An opening more than 25 mm from the crossing
  in any direction is taken as a split.
- The stripline case and the case with no plane beyond are solved by the same
  code but were not run in 3D.
- **SI Lab** gets a closed opening as its low-frequency inductance and a split as
  its resistance and reactance at 1 GHz, without the coupling between traces.
- **Solve in 3D** solves one net's crossing at a time, so a pair's coupling
  through the opening is in the fast model only.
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

## IPC-2581 import (`fysa/importers/ipc2581`)

An importer has no physics to check; what can be checked is that FYSA reads
what the file says. The section says what the format knowledge rests on, what
was compared with what, and what was assumed.

### Sources

The IPC-2581 standard is a paid document and **was not read**. Everything the
importer knows comes from:

- the IPC-2581 consortium's XSD schemas for revisions B1 and C
  (`IPC-2581B1.xsd`, `IPC-2581C.xsd`), as carried in KiCad's source tree under
  `qa/data/pcbnew/ipc2581`: element and attribute names, enumerations
  (`layerFunction`, `platingStatus`, `units`), which children an element may
  have;
- one real file: the consortium's revision C "testcase 3"
  (`testcase3-RevC-full.xml`, 3 MB, written by Allegro 17.4, in KiCad's source
  tree under `qa/data/pcbnew/plugins/2581`): a 6-layer board in inches with 42
  parts and 261 nets;
- the source of KiCad's IPC-2581 exporter (`pcbnew/pcb_io/ipc2581`,
  GPL-3.0-or-later), read for the structure it writes (nested `Set`s, `Line`
  in `UserSpecial`, `Contour` for zones, `SlotCavity`, back-drill `Spec`s). No
  code was copied.

None of the three is shipped with FYSA (the real file and the schemas carry no
licence statement of their own). `scripts/fetch_ipc2581_testdata.py` downloads
them, pinned to one commit of KiCad's tree and checked by hash; the tests that
need them are skipped without them.

### What was compared

**The real file** (`test_real_file_*` in `tests/test_import_ipc2581.py`, run
with the file downloaded):

| Check | Result |
|-------|--------|
| Holes in the file: 108 `VIA`, 63 `PLATED`, 3 `NONPLATED` | 108 vias, 63 through-hole pads, 3 unplated holes |
| `Pad` elements: (108 + 63 + 3) x 6 layers + 432 surface pads | every one accounted for: 432 surface pads read |
| Via: 0.040 in pad, 0.024 in drill, `Span` TOP to BOTTOM | 1.016 mm, 0.6096 mm, layers 1 to 32 |
| Stack-up: 6 copper layers of 0.001 in, 5 dielectrics of 0.008 in, Dk 4.5, Df 0.035 | 0.0254 mm, 0.2032 mm, 4.5, 0.035, in the file's order |
| Nets (`LogicalNet`) and parts (`Component`) | 261 and 42 |
| Copper `Contour`s on the six copper layers | 294, one region each |
| Net of each of the 487 pins, from the pads on the copper layers, against the file's `LogicalNet` section (which the importer takes only net names from) | all 487 agree |
| Routed length per net and layer, added up from the XML by a separate ElementTree script (`_file_lengths`) | 146 (net, layer) pairs, 3836.496 mm in all; FYSA's tracks and arcs agree on each pair to 10^-6 mm |
| Pads of U10 (top, turned 35.096 degrees) and U11 (bottom, turned 82.601 degrees and mirrored) | each pad's long side is across its row, to 0.5 degrees (the file's 3-decimal inches) |

The length check uses the importer's own arithmetic for nothing: the script
reads `Polyline`, `Line` and `Arc` with `xml.etree` and adds lengths, so it
would catch a dropped segment, a wrong unit or an arc swept the wrong way
round, but not a point both readers place wrongly.

The pad check is what fixes the order of an `Xform`: turning first and
mirroring second puts U11's pads square to their rows; mirroring first does
not (`test_real_file_pads_are_square_to_their_rows`).

**A hand-written twin of a KiCad board**
(`tests/data/ipc2581/fr4_microstrip_revC.xml`). It describes
`ExampleDesigns/Validation_FR4_Microstrip/FR4_Microstrip.kicad_pcb` in
revision C, laid out the way KiCad's exporter source writes a board. **It was
written by hand, not exported by KiCad**, so it checks that the two importers
agree on one board, not that FYSA reads KiCad's output.
`test_the_twin_reads_like_the_kicad_board` and
`test_the_twin_gives_the_same_impedance_as_the_kicad_board`: the same 7 nets,
the same stack-up (0.035 / 1.55 / 0.035 mm, Dk 4.849, Df 0.0213), the same
track ends and widths (6 routed nets, 397.5 mm in all), the same ground pour
(129 x 149 mm), the same outline and the same impedance rows.

**A hand-written revision B board**
(`tests/data/ipc2581/handwritten_4layer_revB.xml`, in microns): one of each
thing the importer reads, with the expected value of each worked out by hand
in the tests: ply thicknesses and Dk / Df, a quarter-turn arc's length, a
through, a blind and a back-drilled via's span, each pad shape, a plane's
three cut-outs, an unplated hole, a slot, the rounded outline's area, parts,
values and a not-fitted part.

Both data files validate against the schema of their revision
(`test_the_data_files_follow_the_schema`, run with lxml and the schemas
downloaded). The real file does not validate against the final revision C
schema (it carries an `Xform` inside dictionary shapes, which revision B
allowed, repeats `PhyNet` names, has no `stackupStatus` and places a part
that is not in its bill of materials); FYSA reads it all the same
(`test_the_real_file_breaks_the_final_schema_and_is_read_all_the_same`).

**Hostile files** (`test_entity_expansion_is_refused`,
`test_an_external_entity_is_never_fetched`, `test_an_external_dtd_is_refused`,
`test_damaged_files_give_an_error_that_names_the_file`): a file with a
`DOCTYPE` is refused before any entity is declared, so nothing is expanded and
nothing is fetched; a cut-off file, 5000 nested elements, a file with no board
data and a file with 33 copper layers each give an error message.

### What was not tested

- **No file exported by KiCad, Altium, Mentor / Siemens, Zuken or any tool but
  Allegro 17.4.** KiCad's layout is covered only by files written by hand from
  its exporter's source.
- **Revision A**: no schema and no sample was found. A file that says
  revision A is read with the same code and opens with a note saying so.
- **Revision B from a real tool**: only the hand-written file.
- Back-drill, blind vias, slots, solder mask plies, a file with no drill
  layer, units other than inches: hand-written files only.
- A mirrored shape that is not symmetric (see below).

### What is assumed (FYSA's own reading, not from the standard)

- An `Xform` turns first and mirrors second (fixed by the real file, above),
  and the mirror negates x. The real file's mirrored shapes are rectangles,
  which look the same mirrored in x or in y, so the axis is a guess. An
  `Xform` offset is added to the `Location`.
- `Octagon` and `Hexagon` `length` is the distance across the flats; a
  `Triangle` is isosceles and centred on its bounding box.
- A dielectric Dk of 1 or less and a Df of 0 mean "not stated" (KiCad's
  exporter treats a solder mask's values that way). The Checklist then asks.
- A `DIELCOVERLAY` outside the outer copper is the board's solder mask.
- A back-drilled via's barrel ends at its `MUST_NOT_CUT_LAYER`.
  `MAX_STUB_LENGTH` is not used: the stub left below that layer is not modelled.
- A `Hole` belongs to the pads at its own x, y; when there are none, to the
  nearest pads of the padstack its `Set` names that still cover it.
- With no drill layer in the file, a pad stack with a `PadstackHoleDef` is
  drilled through the layers its pads are on.

### What it leaves out

- **Negative layers** (`polarity="NEGATIVE"`, on a `Layer` or a `Set`): not
  read; the layer has no copper and a note says so.
- **Thermal reliefs and antipads** from the padstack definitions
  (`padUse="THERMAL"` / `"ANTIPAD"`): only what is drawn in the layer's
  features is copper. A `Thermal` or `Donut` shape is read as a round ring.
  `Butterfly` and `Moire` shapes are not read.
- **Line ends**: every line is drawn with a round end (`lineEnd="SQUARE"` is
  not kept). Hatched and meshed fills are read as solid.
- **Solder mask openings**: the mask layers' features are not read. Pads are
  taken as open and vias as tented.
- **Text, silkscreen, paste, assembly and document layers**, 3D bodies, pin
  names and package drawings.
- **Net classes, differential pairs and `LogicalNet` classes**: pairs are found
  by name, as for an Allegro board.
- **Panels**: one `Step` is read (the one `Content` names first); `StepRepeat`
  is not followed.
- **Impedance requirements** (`Impedance` specs) and material names: not used.
- **Conductor properties**: conductivity, roughness and etch factor in a
  `Spec` are not read; FYSA's own copper model is used.
- **Compressed files**: an IPC-2581 file inside a `.zip` must be unpacked.
- More than 32 copper layers are refused.

## ODB++ import (`fysa/importers/odbpp`)

An importer, not a model: it computes nothing electrical. What it reads,
what it was written from and what it was tested on are in
[`odbpp-import.md`](odbpp-import.md). In short, from
`tests/test_import_odbpp.py`:

- A 4-layer job **written by hand in the test file** (not the output of a
  CAD tool) gives back every value written into it, and the same board in
  mm and inch, as a folder, `.tgz`, `.tar.gz`, `.zip` and with `.Z` files.
- 26 standard symbols match their closed-form areas to 1 part in 10^9
  (`test_standard_symbol_areas`).
- Two real ODB++ 8.1 jobs saved by Valor NPI (not shipped: no licence; the
  tests run only when `ODBPP_TESTDATA` is set) open with the counts listed
  in `odbpp-import.md`. On the 8-layer job no copper of two different nets
  overlaps in 1 443 layer-and-net shapes; on the 10-layer rigid-flex job 35
  overlaps remain, all on the top layer and not explained in full.

### What it leaves out

The full list is in `odbpp-import.md`. The ones that matter most for a
result: solder mask openings, text on copper, net classes and panels are
not read; a via has one pad diameter; negative features are cut only from
surfaces; a back-drill with no stop layer named keeps the barrel to the
inner end of its span; layers with no thickness in the job get FYSA's
default (a 1.6 mm board evenly divided - FYSA's own default, not from a
standard) and are listed on the Checklist. No job written by KiCad, Altium
or Allegro, no real job in mm, with a negative layer, a back-drill or a
`stackup.xml`, and no version other than 8.1 has been tested.

## Allegro stackup (`fysa/importers/allegro/stackup.py`)

An Allegro `.brd` stores its cross-section in records the decoder package
does not read. FYSA reads them itself; the byte layouts, and what each field
was checked against, are in [allegro-stackup-notes.md](allegro-stackup-notes.md).
This is a reading of an undocumented format, not a model, so the reference is
Cadence's own ASCII report (`extracta`) of the same board, which KiCad's test
data has for two public boards. `scripts/check_allegro_stackup.py --public DIR`
prints the comparison; `test_public_board_matches_cadence_extract` asserts it
when the boards are downloaded.

| Board (format) | Layers compared | Mismatches (material, Dk, conductor, name) | Largest thickness difference | Board thickness, report / FYSA (mil) |
| --- | --- | --- | --- | --- |
| CutiePi_V2_3 (16.6) | 11 | 0 | 0.000 nm | 47.200000 / 47.200000 |
| BeagleBone-AI (17.2) | 23 | 0 | 0.406 nm | 61.905906 / 61.906000 |

The report rounds each thickness to 0.001 um, which accounts for the 0.406 nm.

Fourteen more public boards (16.6, 17.2, 17.4, 17.5) and one private 14-layer
16.6 board decode to plausible stacks (0.264 to 2.823 mm; the private board
1.838 mm over 27 layers) with nothing independent to compare against;
`test_public_board_stackup_is_read` pins seven of the totals. The record
layouts themselves are tested on records built byte by byte
(`tests/test_allegro_stackup.py`), without any board file.

### What it leaves out

- **Df has no reference.** The report has no Df column. The field is
  identified by its values (0.035 on FR-4, 0.002 on a low-loss laminate,
  0.019 and 0.022 elsewhere) and by sitting beside Dk.
- **Versions.** Only 16.6 and 17.2 are checked against a report. 17.4 and
  17.5 are read with the 17.2 layout and 16.0 to 16.5 with the 16.6 layout
  (no sample of those exists here); the Checklist marks such a stackup to be
  checked. 18.0 and later are not read at all.
- **The 16.6 reference is a weak one.** That board's stackup was never
  filled in: it has two distinct thicknesses and one Dk.
- **Units.** A 16.x thickness is read when it is a bare number (metres) or
  ends in `MIL`. Any other suffix sends the board to the default stackup.
- **Solder mask** is inferred from position: a dielectric outside the outer
  copper. The file has no mask type.
- **The values are the designer's.** Allegro's cross-section is often left
  at its defaults (8 mil FR-4, Dk 4.5, Df 0.035) or given real thicknesses
  with default Dk and Df. FYSA flags two such patterns by rules of thumb of
  its own, not from a standard; it cannot know that a typed value is right.
- **Not used:** copper conductivity, the Dk and Df Allegro stores on copper
  layers, thermal conductivity, and several fields whose meaning is unknown.
- **Plausibility limits** (copper 0.002 to 0.6 mm, board up to 20 mm, Dk 1
  to 30, Df up to 0.5) are FYSA's own, there only to reject a misread.

## Checklist (`fysa/readiness.py`)

The Checklist reports defaults in force; it computes nothing. Its tests
(`test_gaps_on_an_untouched_board`,
`test_gaps_close_as_the_setup_is_filled_in`) check that each item appears
when its default is in use and goes when the value is set. It does not know
whether a value that was typed in is right.

## Board check (`fysa/boardcheck`)

Geometry rules read from the layout. They compare distances, lengths and counts
with a limit; apart from R7 (impedance on target) and X5 (the coupling
estimate), nothing is simulated.

**Limits.** Each names its source on the tab and in `check --rules`. The published
ones are from TI SPRAAR7 (high-speed interface layout), TI's ESD layout guide,
LearnEMC's design rules and D. Telian's via stub rule. The rest are marked
"FYSA's starting value, no published source": they are a place to start, not a
rule, so what breaks them is a warning and never a fail until you type your
own limit. A published rule is one writer's advice for the boards they had in
mind. Breaking it does not show that a board fails, and passing it does not
show that it works.

**Verdicts.** A check that has nothing to look at, or lacks what it needs, says
*not checked* and why. It is never counted as passed. A differential pair with
a page on the Interfaces tab has its length matching judged there, and the check
points to it.

**Tests.** `tests/test_board_check.py` lays out a small board that keeps each rule
and one that breaks it.

### What it leaves out

- Which nets are high-speed pairs, critical or sensitive comes from their names,
  classes and tags, and what a part is comes from its designator, value and
  footprint. Both are guesses, listed on the tab to be corrected.
- A capacitor's value is read from its value text. A termination or an ESD
  structure inside a chip cannot be seen.
- *Capacitor within* and *Distance* limits are straight lines on the board, not
  the loop's inductance.
- It is not a manufacturing check: clearances, annular rings, drill sizes and
  copper to the board's edge are for the layout tool's own rules.

## Comparison with measured hardware (open data)

Three example folders compare FYSA with measurements other people published
under open licences. [open-measured-data.md](open-measured-data.md) lists
every dataset that was looked at, used or not.

Regenerate: `python ExampleDesigns/<folder>/reference/compare.py` (the two
new folders); pinned in `tests/test_validation_open_data.py`.

| Example folder | Data | What is compared | Result |
|---|---|---|---|
| `Validation_FR4_Microstrip` | Z. Hatab, MIT | 90 ohm line between 50 ohm lines, launches calibrated out, Dk fitted on the 50 ohm line | Complex RMS error S11 0.034, S21 0.018 to 14 GHz ([above](#measured-microstrip-01---14-ghz-exampledesignsvalidation_fr4_microstrip)) |
| `Validation_FR4_Stepped_Line` | scikit-rf, BSD 3-Clause | 8 mm and 1 mm sections, connectors de-embedded, Dk and loss tangent fitted on the plain 3 mm line; FYSA's S-parameter export | Complex RMS error S11 0.023, S21 0.014 (0.01 - 2 GHz); 0.058, 0.053 (0.01 - 5 GHz). First \|S21\| minimum 2.00 against 1.93 GHz |
| same | same | Impedance of the 3 mm line (not fitted) | 48.2 against 48.6 ohm, and 49.3 against 48.8 ohm on a second board |
| same | same | Coplanar line with ground, 1.7 mm wide, 0.5 mm gaps | 52.9 against 51.4 ohm (+2.8 %), effective Dk 2.77 against 2.82 |
| `Validation_Thin_Microstrip_Stubs` | Antmicro, Apache-2.0 | Open stubs on 0.185 mm microstrip over 0.12 mm, the KiCad board as published, nothing fitted, connectors in the data | Resonances 1.994 against 1.994 GHz (0.0 %) and 4.967 against 5.147 GHz (-3.5 %); \|S11\| RMS error 0.087 and 0.068 (0.2 - 6 GHz) |

### What these comparisons leave out

- **Stripline, differential pairs, vias and crosstalk.** No open measured
  data with geometry was found for any of them. Everything above is
  single-ended microstrip.
- **Ground copper beside a trace** is checked on one geometry only.
- **Tees** have no model. The stepped line's minimum is still 4 % high with the
  width steps in: its 8 to 1 mm step is outside the published formula's range.
- **Connectors and launches.** Removed from two of the three datasets by
  calibration or de-embedding; left in the third, where only the size of S11
  is compared.
- **Uncertainty.** None of the datasets comes with one, and no board was
  cross-sectioned. Dk is fitted (on a different line) or nominal.
- A "DNP" field on a part is not read as do-not-populate; only KiCad's own
  mark is. On Antmicro's board that turns two open stubs into shorts.
- **Surface pads.** The stubs comparison is run with *Model surface pads*
  off (the setting is on by default). With it on, the connectors' signal pads
  stay at the trace's width, because the plane is cut away under them, and
  \|S11\| below 0.5 GHz is 0.03 and 0.11 against 0.06 and 0.13 measured. The
  resonances fall by another 3 to 6 %, so the default setting reads the short
  stub 10 % low and the long one 3 % low. Earlier versions of this page gave
  0.27 and 0.33: that script did not load the board's copper, so FYSA could
  not see the cut-outs. It now notes when that is so. Pinned in
  `tests/test_validation_open_data.py`.
