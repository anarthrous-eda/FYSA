# FYSA against independent field solvers

[Validation](validation.md) checks every FYSA model against closed forms. This
page is the first comparison with other people's solvers: two free 2D field
solvers for the line parameters, and a free 3D full-wave solver (openEMS) for
a via and for a trace crossing a gap in its reference plane. It measures
FYSA's models as they are now. The first run of it found nine gaps; the models
behind them have since been changed, and the figures here are with the changes.
One constant was chosen on 3D runs of vias, these among them (how far a trace
reaches over a via's antipad, `TRACE_OVER`); nothing else was fitted.

The reference programs are not part of FYSA, are not shipped with it and are
not needed to run it or its tests. Their output is stored in
`tests/data/crosscheck`, with the scripts that produced it.

| Program | Method | Licence (from its own files) | Used for |
|---|---|---|---|
| js-2d-fields 0.1.0 (H. Forsten), https://github.com/Ttl/js_2d_fields | Two solvers of its own: quasi-static finite differences, and full-wave finite elements that also solve the current inside the conductors | GPL-3.0-or-later (`package.json`, `LICENSE`) | Z0, effective Dk, R, L, G, C, loss, pairs |
| MMTL `bem` (Mayo Clinic SPPDG), https://mmtl.sourceforge.net | Boundary elements | GPL-2.0-or-later (`README`, `COPYING`) | Lossless L and C, pairs |
| openEMS 0.37 development build (T. Liebig), https://github.com/thliebig/openEMS-Project | 3D finite-difference time-domain | GPL-3.0-or-later (`openEMS/COPYING`, source headers); its geometry library CSXCAD is LGPL-3.0-or-later | Via, stub, slot and split S-parameters |

**What a comparison like this can show.** Another solver is not ground
truth. Each table below says how far the reference itself is settled (its
own error estimate, the spread between references, or a mesh-convergence
run). A difference smaller than that is agreement; a difference larger than
that is a gap in one of the two, and the text says which side the evidence
points to. Nothing here is a measurement of a real board.

## Summary: the gaps, largest first

`scripts/crosscheck_3d.py` turns three settings off, because the openEMS
structures are made that way: surface pads (none at the ports), unused via pads
(none on the inner layers) and microstrip dispersion (the results are
normalised to the trace's low-frequency impedance). Everything else is at its
default.

| # | What | FYSA against the reference | Reference settled to | What is left, in our view |
|---|---|---|---|---|
| 1 | Capacitance of a via stub | 214 against 133 fF, so the reflection below resonance is 2 to 4 dB too large | 7 % across three meshes | Likely the trace passing over the barrel. Not resolved. |
| 2 | Via stub resonance | 19.1 against 20.2 to 20.8 GHz (5 to 8 % low; it was 25 to 29 % high) | 3 % across three meshes | The same extra capacitance. A stub now reads worse than it is, not better. |
| 3 | A via above 15 GHz | S21 -0.99 against -0.69 dB at 20 GHz with ground vias, -3.04 against -2.13 dB without | 0.05 to 0.1 dB | Not traced. |
| 4 | Via impedance | 53.2 against 56.5 ohm (it was 40.5); with no ground via 62.2 against 65.0 (it was 36.1) | 3 % across three meshes | About twice the reference's own uncertainty. |
| 5 | A slot above 10 GHz | S21 within 0.2 dB to 10 GHz and 0.35 dB to 20 GHz (it was not modelled) | 0.02 dB across three meshes | Likely the trace's own copper, which is not in the slot's field problem. |
| 6 | A split | S21 within 0.05 dB to 20 GHz | 0.02 dB across three meshes | Phase up to 3 degrees at 20 GHz. |
| 7 | Resistance at 100 MHz | +0.6 to +8.6 % | the reference's two solvers differ by up to 6 % on R | The sqrt(Rdc^2 + Rac^2) blend where the skin depth (6.6 um) is comparable with the copper thickness. |
| 8 | Resistance from 1 GHz | within 1.7 %; -2.4 % on ms_wide at 10 GHz; a pair's odd and even modes within 1.9 % (one solver) | as 7 | Agreement. |
| 9 | Dielectric loss (G) | within 0.2 % (it was +12 to +18 % on microstrip) | 0.1 % | Agreement. |
| 10 | Total loss from 1 GHz | within 2 %, except -4.9 % on ms_wide at 10 GHz (it was +8 to +14 %) | the two js-2d-fields solvers differ by up to 7 % on ms_wide, 3 % elsewhere | Agreement. |
| 11 | Microstrip Z0 and effective Dk, soldermask included | Z0 0.2 to 0.4 % low, effective Dk between -0.6 and +0.7 % | references differ from each other by up to 0.7 % on Z0 and 1.7 % on effective Dk | Not a gap. |
| 12 | Stripline Z0, pair impedances, kL, kC | within 0.1 % of js-2d-fields, 0.6 % of MMTL; coupled microstrip kL 2 % below js-2d-fields and equal to MMTL | as 11 | Agreement. |

Rows 1 to 6 are against the 3D solver, 7 to 12 against the 2D ones.

## Part A: 2D line parameters

Regenerate: `uv run python scripts/crosscheck_2d.py` (add `--full` for R, L,
G and C at every frequency). With `--js2d DIR` and `--mmtl DIR` it re-runs
the two programs and rewrites `tests/data/crosscheck/2d_js2d.json` and
`2d_mmtl.json`. The test `tests/test_crosscheck_2d.py` holds FYSA to the
stored numbers.

### Cross-sections

All FR-4 style, lengths in mm, reference planes 35 um copper, conductivity
5.8e7 S/m, smooth copper.

| Case | Kind | Width | Copper | Height below | Height above | Dk / Df | Note |
|---|---|---|---|---|---|---|---|
| ms_thin | microstrip | 0.30 | 0.018 | 0.16 | - | 4.2 / 0.02 | t/h = 0.11 |
| ms_thick | microstrip | 0.15 | 0.035 | 0.10 | - | 4.2 / 0.02 | t/h = 0.35 |
| ms_wide | microstrip | 1.50 | 0.035 | 0.80 | - | 4.4 / 0.02 | two-layer board style |
| ms_mask | microstrip | 0.15 | 0.035 | 0.10 | - | 4.2 / 0.02 | ms_thick under 20 um mask that follows the copper, Dk 3.5, Df 0.025 |
| sl_centred | stripline | 0.15 | 0.018 | 0.20 | 0.20 | 4.2 / 0.02 | midway between planes |
| sl_offset | stripline | 0.12 | 0.035 | 0.10 | 0.40 | 4.5 / 0.015 below, 3.9 / 0.022 above | 4x nearer one plane, two plies |
| ms_pair | microstrip pair | 0.15, gap 0.15 | 0.035 | 0.10 | - | 4.2 / 0.02 | edge-coupled |
| sl_pair | stripline pair | 0.12, gap 0.15 | 0.018 | 0.15 | 0.15 | 4.2 / 0.02 | edge-coupled, centred |

FYSA's numbers are what its simulations use: `fysa.solver2d.board_xsec` for
Z0, effective Dk, L and C at the default tolerance, and
`fysa.sim.netcircuit.line_fns` for R(f), the internal inductance, G(f) and
dispersion, with the roughness setting at 0. Roughness is not compared: FYSA uses
Hammerstad's factor and js-2d-fields a gradient model, so a difference there
would be a difference of chosen model, not of solver.

### How far the references are settled

- **js-2d-fields** was run at tolerance 0.002 (default 0.01). Its own error
  estimate for the static solution is 0.06 to 0.13 % on every case; one
  case (the quasi-static solve of ms_pair) stopped at its pass limit with
  0.12 % estimated. Its two solvers use different meshes and methods and
  agree with each other within 0.06 % on Z0 and 0.1 % on effective Dk.
  That estimate does not cover R: on R its two solvers differ by 0.1 to
  1.3 % on the narrow microstrips, 2 to 3 % on sl_offset, 4 % on ms_wide at
  10 GHz (where the full-wave solver also shows dispersion) and 6 % on
  sl_centred. The
  full-wave one solves the current inside the conductors and is the one
  the R columns use.
- **MMTL bem** was run with 160 boundary elements per conductor and plane.
  Halving that moves Z0 by 0.03 to 0.23 %, so it is settled to a few tenths
  of a percent, less well than the other two.
- **Between references:** MMTL is within 0.2 % of js-2d-fields on microstrip
  Z0, within 0.5 % on the pair impedances, 0.6 to 0.7 % above it on the two
  single striplines, and 0.9 to 1.7 % below it on effective Dk of
  microstrip. So the references pin Z0 to about 0.7 % and effective Dk of
  microstrip to about 1.7 %, and differences smaller than that are not
  attributed to anyone.

### Lossless values

| Case | Quantity | FYSA | js-2d-fields QS | js-2d-fields full-wave | MMTL bem | FYSA vs QS | FYSA vs full-wave | FYSA vs MMTL |
|---|---|---|---|---|---|---|---|---|
| ms_thin | Z0 (ohm) | 49.91 | 50.11 | 50.11 | 50.00 | -0.4 % | -0.4 % | -0.2 % |
| ms_thin | eff. Dk | 3.109 | 3.125 | 3.126 | 3.098 | -0.5 % | -0.6 % | +0.3 % |
| ms_thick | Z0 (ohm) | 53.76 | 53.96 | 53.98 | 53.95 | -0.4 % | -0.4 % | -0.4 % |
| ms_thick | eff. Dk | 2.933 | 2.950 | 2.952 | 2.914 | -0.6 % | -0.6 % | +0.7 % |
| ms_wide | Z0 (ohm) | 49.75 | 49.94 | 49.93 | 49.84 | -0.4 % | -0.4 % | -0.2 % |
| ms_wide | eff. Dk | 3.282 | 3.299 | 3.302 | 3.273 | -0.5 % | -0.6 % | +0.3 % |
| ms_mask | Z0 (ohm) | 50.99 | 51.21 | 51.18 | - | -0.4 % | -0.4 % | - |
| ms_mask | eff. Dk | 3.262 | 3.279 | 3.280 | - | -0.5 % | -0.5 % | - |
| sl_centred | Z0 (ohm) | 52.26 | 52.22 | 52.21 | 52.56 | +0.1 % | +0.1 % | -0.6 % |
| sl_centred | eff. Dk | 4.200 | 4.200 | 4.200 | 4.194 | -0.0 % | -0.0 % | +0.1 % |
| sl_offset | Z0 (ohm) | 46.92 | 46.92 | 46.89 | 47.19 | -0.0 % | +0.1 % | -0.6 % |
| sl_offset | eff. Dk | 4.247 | 4.247 | 4.248 | 4.235 | -0.0 % | -0.0 % | +0.3 % |
| ms_pair | Z even (ohm) | 59.76 | 60.03 | 60.06 | 59.80 | -0.5 % | -0.5 % | -0.1 % |
| ms_pair | Z odd (ohm) | 46.96 | 46.97 | 46.99 | 47.00 | -0.0 % | -0.1 % | -0.1 % |
| ms_pair | kL | 0.1688 | 0.1723 | 0.1724 | 0.1690 | -2.0 % | -2.1 % | -0.1 % |
| ms_pair | kC | 0.0703 | 0.0711 | 0.0711 | 0.0703 | -1.1 % | -1.1 % | +0.0 % |
| sl_pair | Z even (ohm) | 54.53 | 54.50 | 54.52 | 54.52 | +0.1 % | +0.0 % | +0.0 % |
| sl_pair | Z odd (ohm) | 44.63 | 44.59 | 44.61 | 44.62 | +0.1 % | +0.0 % | +0.0 % |
| sl_pair | kL | 0.0999 | 0.1000 | 0.0999 | 0.0998 | -0.2 % | -0.1 % | +0.0 % |
| sl_pair | kC | 0.0999 | 0.1000 | 0.0999 | 0.0998 | -0.2 % | -0.1 % | +0.0 % |

MMTL was not run with a mask that follows the copper.

- FYSA's microstrip Z0 is 0.3 to 0.4 % below js-2d-fields and 0.2 to 0.5 %
  below MMTL; its effective Dk sits between the two. validation.md already
  says FYSA reads about 0.1 % low at the default tolerance; the rest is
  inside the spread of the references.
- Stripline and the stripline pair: within 0.1 % of js-2d-fields. Microstrip
  pair: the odd mode within 0.1 % of all three; the even mode 0.4 to 0.5 %
  below js-2d-fields and 0.1 % below MMTL.
- Coupled microstrip kL: FYSA 0.1688, MMTL 0.1690, js-2d-fields 0.1723 with
  both of its solvers. The references disagree by 2 %; FYSA is with MMTL.
  We did not find out why js-2d-fields differs (its ground plane has
  thickness and a finite box, which may matter for the even mode: its Z even
  is also the 0.4 % outlier).

### Resistance and loss

| Case | f (GHz) | R FYSA (ohm/m) | R full-wave | R diff | loss FYSA (dB/m) | loss full-wave | loss diff | loss QS | loss diff to QS |
|---|---|---|---|---|---|---|---|---|---|
| ms_thin | 0.1 | 9.29 | 8.75 | +6.2 % | 1.09 | 1.04 | +4.8 % | 1.05 | +3.9 % |
| ms_thin | 1 | 27.78 | 27.48 | +1.1 % | 5.24 | 5.21 | +0.4 % | 5.21 | +0.5 % |
| ms_thin | 5 | 61.80 | 61.31 | +0.8 % | 19.54 | 19.55 | -0.0 % | 19.49 | +0.3 % |
| ms_thin | 10 | 87.34 | 86.82 | +0.6 % | 35.99 | 36.12 | -0.4 % | 35.90 | +0.2 % |
| ms_thick | 0.1 | 13.62 | 13.54 | +0.6 % | 1.35 | 1.34 | +1.3 % | 1.34 | +1.3 % |
| ms_thick | 1 | 41.92 | 41.87 | +0.1 % | 6.01 | 6.01 | +0.1 % | 5.97 | +0.7 % |
| ms_thick | 5 | 93.51 | 93.41 | +0.1 % | 20.78 | 20.81 | -0.2 % | 20.70 | +0.4 % |
| ms_thick | 10 | 132.20 | 132.19 | +0.0 % | 37.16 | 37.29 | -0.4 % | 37.06 | +0.3 % |
| ms_wide | 0.1 | 1.97 | 1.93 | +2.0 % | 0.46 | 0.46 | +0.6 % | 0.46 | +1.0 % |
| ms_wide | 1 | 6.16 | 6.11 | +0.9 % | 3.48 | 3.49 | -0.2 % | 3.47 | +0.1 % |
| ms_wide | 5 | 13.76 | 13.78 | -0.2 % | 16.09 | 16.40 | -1.9 % | 15.99 | +0.6 % |
| ms_wide | 10 | 19.46 | 19.93 | -2.4 % | 31.82 | 33.45 | -4.9 % | 31.31 | +1.6 % |
| ms_mask | 0.1 | 13.68 | 13.53 | +1.1 % | 1.46 | 1.44 | +1.6 % | 1.43 | +1.9 % |
| ms_mask | 1 | 42.11 | 41.83 | +0.7 % | 6.62 | 6.59 | +0.4 % | 6.57 | +0.7 % |
| ms_mask | 5 | 93.93 | 93.34 | +0.6 % | 23.24 | 23.23 | +0.0 % | 23.10 | +0.6 % |
| ms_mask | 10 | 132.79 | 132.08 | +0.5 % | 41.83 | 41.91 | -0.2 % | 41.77 | +0.2 % |
| sl_centred | 0.1 | 14.75 | 13.65 | +8.1 % | 1.59 | 1.50 | +6.3 % | 1.47 | +8.6 % |
| sl_centred | 1 | 42.55 | 41.82 | +1.7 % | 7.27 | 7.21 | +0.8 % | 7.01 | +3.7 % |
| sl_centred | 5 | 94.27 | 92.89 | +1.5 % | 26.60 | 26.48 | +0.4 % | 26.00 | +2.3 % |
| sl_centred | 10 | 133.17 | 131.29 | +1.4 % | 48.63 | 48.46 | +0.3 % | 47.76 | +1.8 % |
| sl_offset | 0.1 | 15.12 | 14.86 | +1.7 % | 1.72 | 1.69 | +2.0 % | 1.66 | +3.8 % |
| sl_offset | 1 | 46.20 | 45.60 | +1.3 % | 7.59 | 7.54 | +0.7 % | 7.46 | +1.8 % |
| sl_offset | 5 | 102.97 | 101.55 | +1.4 % | 26.22 | 26.08 | +0.5 % | 25.84 | +1.5 % |
| sl_offset | 10 | 145.56 | 143.67 | +1.3 % | 46.88 | 46.67 | +0.4 % | 46.33 | +1.2 % |

- **R from 1 GHz up** is within 1.7 % of the full-wave reference on every
  line but ms_wide at 10 GHz (-2.4 %, where the reference has dispersion).
  The reference's two solvers differ by up to 6 % on R, so this is agreement.
  FYSA takes R from its own field solver (the current each surface carries,
  Wheeler's incremental inductance rule); before that it came from closed-form
  impedances, which read the offset stripline 6.8 % high.
- **R at 100 MHz** is 1 to 8 % high: the skin depth is 6.6 um, comparable
  with the 18 and 35 um copper, and FYSA's sqrt(Rdc^2 + Rac^2) blend
  overshoots in that transition.
- **Total loss from 1 GHz** is within 2 %, ms_wide at 10 GHz apart. It was 8 to
  14 % high on bare microstrip and on the two-ply stripline.
- ms_wide at 5 and 10 GHz: the full-wave reference shows dispersion on the
  0.8 mm substrate (its L and C are 3 % and 1 % above the quasi-static ones
  at 10 GHz). FYSA's *Microstrip dispersion* is in these figures: L and C are
  within 0.6 % of the full-wave ones at 10 GHz.

### Dielectric conductance at 1 GHz

| Case | G used by FYSA's simulations (mS/m) | G from FYSA's field solver | js-2d-fields QS | simulations vs QS | field solver vs QS |
|---|---|---|---|---|---|
| ms_thin | 12.992 | 12.991 | 12.984 | +0.1 % | +0.1 % |
| ms_thick | 11.286 | 11.285 | 11.279 | +0.1 % | +0.0 % |
| ms_wide | 13.592 | 13.577 | 13.568 | +0.2 % | +0.1 % |
| ms_mask | 13.702 | 13.702 | 13.688 | +0.1 % | +0.1 % |
| sl_centred | 16.437 | 16.437 | 16.422 | +0.1 % | +0.1 % |
| sl_offset | 16.327 | 16.327 | 16.309 | +0.1 % | +0.1 % |

The reference weights each dielectric's loss tangent by the electric energy
in it. FYSA's field solver does the same (`G_per_omega`), and the simulations
now take that share (Djordjevic-Sarkar in frequency, fitted at 1 GHz like the
reference). They used to apply the loss tangent to the whole capacitance, the
field in the air included: +12 to +18 % on bare microstrip.

### Resistance of a pair

| Pair | f (GHz) | R odd FYSA (ohm/m) | full-wave | diff | R even FYSA | full-wave | diff |
|---|---|---|---|---|---|---|---|
| ms_pair | 0.1 | 12.29 | 12.08 | +1.7 % | 15.40 | 15.35 | +0.3 % |
| ms_pair | 1 | 37.60 | 37.18 | +1.1 % | 47.70 | 47.76 | -0.1 % |
| ms_pair | 5 | 83.82 | 82.91 | +1.1 % | 106.46 | 106.71 | -0.2 % |
| ms_pair | 10 | 118.50 | 117.29 | +1.0 % | 150.53 | 151.05 | -0.3 % |
| sl_pair | 0.1 | 17.43 | 16.05 | +8.6 % | 18.44 | 17.25 | +6.9 % |
| sl_pair | 1 | 49.66 | 48.74 | +1.9 % | 53.19 | 52.54 | +1.2 % |
| sl_pair | 5 | 109.89 | 108.09 | +1.7 % | 117.86 | 116.45 | +1.2 % |
| sl_pair | 10 | 155.21 | 152.73 | +1.6 % | 166.49 | 164.52 | +1.2 % |

In the odd mode the current crowds to the facing edges and into less of the
plane, in the even mode the reverse. FYSA solves each mode's R in its field
solver. It used to give both lines their single-line R, which was 14 % high on
the microstrip pair's odd mode and 11 % low on its even mode. Only the
full-wave solver gives this, so there is no second reference for it.

### Soldermask shape

FYSA's mask follows the copper: the mask's thickness on the board, on the
trace's top and on its sides. ms_mask compares that with the same drawing in
js-2d-fields. It used to be flat-topped, filled from the board to the mask's top
over the trace, which read Z0 2.9 % low and effective Dk 4.7 % high against
this shape (the flat shape is `ms_mask` in the stored file, this one
`ms_mask_conformal`). Which is nearer a real board depends on the mask process.

## Part B: 3D via, stub, slot and split

Regenerate FYSA's side and the tables: `uv run python scripts/crosscheck_3d.py`.
The openEMS runs are made by `scripts/crosscheck_3d_openems.py` with a
Python that has openEMS (see [the trial note](3d-solver-trial.md)); their
output is stored as Touchstone files, with a run record beside each, in
`tests/data/crosscheck/openems`. The test `tests/test_crosscheck_3d.py`
holds FYSA and the stored files to the numbers below.

### The structures

One four-layer board (`scripts/crosscheck_3d_structures.py`): L1 signal,
0.2 mm prepreg, L2 ground plane, 1.0 mm core, L3 ground plane, 0.2 mm
prepreg, L4 signal; Dk 4.2 throughout. Traces are 0.4 mm wide (about
49.5 ohm). The via has a 0.3 mm barrel, 0.6 mm pads on L1 and L4, no pads
on the inner layers, and 1.0 mm round antipads in both planes.

| Name | What |
|---|---|
| line | L1 trace over the solid L2 plane (the check on openEMS itself, and the baseline) |
| via_through | L1 trace, the via, L4 trace; two ground vias 1.0 mm either side of it |
| via_through_noreturn | the same with no ground via |
| via_stub | L1 trace passing over the via and going on along L1; nothing attached on L4, so the whole 1.4 mm barrel is an open stub |
| via_stub_nopad | via_stub with no pad on L4 |
| slot | the L1 trace crossing a 1 mm wide, 8 mm long slot in L2 at right angles, centred; L3 solid below |
| split | the same with the 1 mm gap right across the plane |

A four-layer board has no inner signal layer between its planes, so the
stub is the usual one of a through via or through-hole pin on a net that
stays on the top layer, not a stub left by a layer change.

**Made the same in both tools, on purpose:** everything is lossless
(perfect conductors, Df 0; FYSA with *Model losses* off), and copper has no
thickness in openEMS and 2 um in FYSA. So what is compared is the
discontinuity, not loss (Part A) or the strip-thickness correction. Both
sets of S-parameters are normalised to the trace's own impedance as each
tool finds it (FYSA 49.42 ohm, openEMS 49.3 to 49.6 ohm), with reference
planes 6 mm either side of the discontinuity. FYSA's board is built the way
the tests build boards (`tests/design_builder.py`), with the planes as
copper regions with the antipads or the slot cut out, so FYSA measures the
antipad from the copper as it does on a real design.

### How far openEMS is settled

FDTD on a finite mesh is not ground truth either. Three checks:

1. **Its plain line against FYSA's 2D solve** (and Hammerstad-Jensen):

   FYSA 2D (2 um copper): Z0 49.42 ohm, effective Dk 3.194, 5.962 ps/mm. Hammerstad-Jensen, zero thickness: Z0 49.71 ohm, effective Dk 3.207, 5.974 ps/mm.

   | Mesh | Cell (um) | Cells | Wall (s) | Z0 2.4 GHz | Z0 20.8 GHz | eff. Dk 2.4 GHz | eff. Dk 20.8 GHz | Delay (ps/mm, to 5 GHz) | Z0 vs FYSA | Delay vs FYSA | worst S11 to 20 GHz (dB) |
   |---|---|---|---|---|---|---|---|---|---|---|---|
   | coarse | 67 | 439520 | 39 | 49.34 | 50.16 | 3.213 | 3.253 | 5.977 | -0.2 % | +0.3 % | -48 |
   | medium | 50 | 715008 | 109 | 49.47 | 50.29 | 3.212 | 3.252 | 5.978 | +0.1 % | +0.3 % | -47 |
   | fine | 33 | 1411280 | 318 | 49.55 | 50.38 | 3.210 | 3.251 | 5.978 | +0.3 % | +0.3 % | -47 |

   Impedance and delay within 0.3 % at every mesh; the line's own
   reflection is below -47 dB to 20 GHz. So the ports, the dielectric and the
   reference planes are right to a few tenths of a percent (0.3 % of the
   12 mm of line is 1.5 degrees at 20 GHz). The
   phase columns below are in any case each tool's S21 over its own plain
   line, which takes the line out.
2. **Three meshes** (67, 50 and 33 um cells in the prepreg and around the
   via; the 0.3 mm barrel is 4.5, 6 and 9 cells across). The convergence
   rows under each structure show: via delay 10.43, 10.44, 10.13 ps;
   effective via impedance 54.8, 56.2, 56.5 ohm; stub null 20.3, 20.2,
   20.8 GHz; stub capacitance 142, 139, 133 fF; slot S21 at 10 GHz -5.55,
   -5.54, -5.53 dB. The via figures do not move in one direction (the round
   barrel and pads are staircased differently at each mesh), so they are
   not extrapolated: we take **3 % on via delay, impedance and stub null
   frequency and 7 % on the stub's capacitance** as openEMS's residual
   uncertainty here, and 0.02 dB on the slot.
3. **Run length:** each run stops when the energy left in the model is
   50 dB below its peak (40 dB for the slot and split, which ring).

Not covered by these: the model's own simplifications, which both tools
share or which only openEMS has. The planes run into absorbing boundaries
5 to 7 mm from the via (an endless board: no plane resonances, no board
edge); the copper has no thickness and no loss; the barrel is a solid
cylinder. A difference below is called a gap in FYSA's model only where it
is several times the 3 %.

### via_through

FYSA solves the barrel's field with its planes, pads and ground vias, and adds
the plane pair the return current crosses
([Vias from their fields](validation.md#vias-from-their-fields-fysasimviafieldspy)).

| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) | S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) | power not reaching either port, openEMS |
|---|---|---|---|---|---|---|---|
| 1.0 | -41.9 | -46.3 | -0.01 | 0.00 | -3.7 | -3.5 | 0.2 % |
| 5.0 | -26.7 | -32.3 | -0.06 | -0.05 | -18.3 | -17.3 | 1.2 % |
| 10.0 | -22.9 | -24.7 | -0.19 | -0.17 | -36.4 | -34.9 | 3.7 % |
| 15.0 | -20.8 | -19.1 | -0.39 | -0.44 | -54.5 | -53.5 | 7.7 % |
| 20.0 | -20.8 | -14.7 | -0.69 | -0.99 | -73.0 | -73.3 | 13.9 % |

| | Cells | Added delay (ps) | Net series L at low f (nH) | Effective Z (ohm) | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |
|---|---|---|---|---|---|---|
| openEMS coarse | 439520 | 10.43 | 0.11 | 54.8 | -0.18 | -0.72 |
| openEMS medium | 715008 | 10.44 | 0.13 | 56.2 | -0.19 | -0.72 |
| openEMS fine | 1411280 | 10.13 | 0.13 | 56.5 | -0.19 | -0.69 |
| FYSA | - | 9.58 | 0.07 | 53.2 | -0.17 | -0.99 |

- **Impedance:** 53.2 against 56.5 ohm. The effective impedance is a lumped view
  of our own (delay and low-frequency reflection, `effective_impedance` in the
  script), used only to put one number on it. The coaxial formula gave 40.5.
- **Delay:** 9.58 ps, openEMS 10.1 to 10.4 ps: 5 % short of the finest mesh.
- **Reflection:** 4 to 6 dB too small to 5 GHz, where both are below -26 dB;
  within 2 dB from 10 to 15 GHz; 6 dB too large at 20 GHz.
- **Insertion loss:** within 0.05 dB to 15 GHz, 0.3 dB too much at 20 GHz. Part
  of the power goes into the plane pair in both.

### via_through_noreturn

| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) | S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) | power not reaching either port, openEMS |
|---|---|---|---|---|---|---|---|
| 1.0 | -26.6 | -27.2 | -0.19 | -0.18 | -5.6 | -5.4 | 4.0 % |
| 5.0 | -17.3 | -18.1 | -0.84 | -0.85 | -21.6 | -20.9 | 15.7 % |
| 10.0 | -15.1 | -14.9 | -1.42 | -1.59 | -38.1 | -37.0 | 24.8 % |
| 15.0 | -14.0 | -13.1 | -1.82 | -2.30 | -53.7 | -51.9 | 30.2 % |
| 20.0 | -13.8 | -11.9 | -2.13 | -3.04 | -69.7 | -66.2 | 34.6 % |

| | Cells | Added delay (ps) | Net series L at low f (nH) | Effective Z (ohm) | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |
|---|---|---|---|---|---|---|
| openEMS coarse | 439520 | 11.66 | 0.28 | 63.0 | -1.44 | -2.24 |
| openEMS medium | 715008 | 11.60 | 0.30 | 64.2 | -1.42 | -2.15 |
| openEMS fine | 1411280 | 11.32 | 0.31 | 65.0 | -1.42 | -2.13 |
| FYSA | - | 10.94 | 0.25 | 62.2 | -1.59 | -3.04 |

With no ground via the return current has to cross from L2 to L3 through
the plane pair itself. S21 is within 0.02 dB to 5 GHz and 0.2 dB at 10 GHz; at
20 GHz FYSA shows 0.9 dB too much. With the coaxial formula it was -0.16 dB at
10 GHz against -1.42. In a real board the plane pair is finite and resonant, so
both figures are the loss into an endless plane pair, not a prediction for a
board.

### via_stub

| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) | S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) | power not reaching either port, openEMS |
|---|---|---|---|---|---|---|---|
| 1.0 | -33.4 | -29.6 | -0.01 | 0.00 | -2.0 | -1.9 | 0.2 % |
| 5.0 | -19.7 | -15.3 | -0.06 | -0.13 | -10.5 | -9.9 | 0.2 % |
| 10.0 | -11.3 | -8.3 | -0.39 | -0.75 | -24.4 | -22.6 | 1.3 % |
| 15.0 | -5.0 | -3.3 | -2.38 | -3.63 | -47.6 | -42.8 | 10.2 % |
| 20.0 | -2.0 | -2.4 | -12.74 | -11.64 | -43.9 | 18.8 | 31.6 % |

| | Cells | Added delay (ps) | Shunt C at low f (fF) | S21 null (GHz) | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |
|---|---|---|---|---|---|---|
| openEMS coarse | 439520 | 6.16 | 142 | 20.3 | -0.45 | -13.84 |
| openEMS medium | 715008 | 6.00 | 139 | 20.2 | -0.44 | -13.87 |
| openEMS fine | 1411280 | 5.81 | 133 | 20.8 | -0.39 | -12.74 |
| FYSA | - | 5.48 | 214 | 19.1 | -0.75 | -11.64 |

- **Null frequency:** 19.1 GHz against 20.2 to 20.8 GHz. The coaxial formula
  put it at 26.0 GHz, above where it is; now it is a little below.
- **Below the null** FYSA is pessimistic (S21 -0.75 dB against -0.39 dB at
  10 GHz, -3.63 against -2.38 dB at 15 GHz) because of its larger capacitance.
- The depth of the null is set by loss; both are lossless here except for the
  power into the plane pair, so the depth is not compared. Past it the phase
  turns over, which is why the 20 GHz phases differ.

The stub with no pad at its open end (openEMS at the medium mesh):

| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) | S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) | power not reaching either port, openEMS |
|---|---|---|---|---|---|---|---|
| 1.0 | -34.8 | -30.5 | -0.01 | 0.00 | -1.8 | -1.7 | 0.2 % |
| 5.0 | -21.3 | -16.3 | -0.04 | -0.10 | -9.5 | -8.8 | 0.1 % |
| 10.0 | -13.1 | -9.5 | -0.26 | -0.55 | -21.6 | -19.5 | 0.9 % |
| 15.0 | -6.8 | -4.7 | -1.42 | -2.24 | -40.6 | -35.6 | 7.1 % |
| 20.0 | -2.7 | -2.2 | -7.63 | -10.87 | -59.4 | -33.9 | 28.6 % |

| | Cells | Added delay (ps) | Shunt C at low f (fF) | S21 null (GHz) | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |
|---|---|---|---|---|---|---|
| openEMS medium | 715008 | 5.28 | 113 | 22.7 | -0.26 | -7.63 |
| FYSA | - | 4.88 | 192 | 20.9 | -0.55 | -10.87 |

Taking the pad away moves the null up by 2.5 GHz in openEMS (same mesh) and
1.8 GHz in FYSA.

### slot and split

Slot:

| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) | S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) | power not reaching either port, openEMS |
|---|---|---|---|---|---|---|---|
| 1.0 | -21.5 | -21.4 | -0.05 | -0.03 | -4.2 | -4.2 | 0.5 % |
| 5.0 | -7.3 | -7.3 | -1.50 | -1.50 | -21.5 | -21.6 | 10.5 % |
| 10.0 | -5.0 | -5.1 | -5.53 | -5.71 | -17.4 | -14.9 | 40.1 % |
| 15.0 | -5.9 | -6.4 | -5.71 | -5.36 | -2.4 | 0.2 | 47.2 % |
| 20.0 | -6.5 | -6.8 | -5.10 | -4.81 | 0.4 | 1.5 | 46.7 % |

| | Cells | Added delay (ps) | Series L at low f (nH) | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |
|---|---|---|---|---|---|
| openEMS coarse | 602208 | 12.29 | 1.34 | -5.55 | -5.11 |
| openEMS medium | 960960 | 12.27 | 1.34 | -5.54 | -5.10 |
| openEMS fine | 1821684 | 12.24 | 1.34 | -5.53 | -5.10 |
| FYSA | - | 12.31 | 1.33 | -5.71 | -4.81 |

Split:

| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) | S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) | power not reaching either port, openEMS |
|---|---|---|---|---|---|---|---|
| 1.0 | -16.4 | -16.4 | -0.70 | -0.69 | -7.1 | -7.1 | 12.6 % |
| 5.0 | -8.9 | -8.9 | -2.65 | -2.64 | -12.7 | -12.6 | 32.8 % |
| 10.0 | -6.9 | -7.0 | -4.00 | -4.05 | -11.5 | -10.9 | 39.8 % |
| 15.0 | -6.0 | -6.2 | -4.91 | -4.93 | -8.6 | -6.9 | 42.5 % |
| 20.0 | -5.5 | -5.8 | -5.55 | -5.53 | -5.4 | -2.3 | 44.2 % |

| | Cells | Added delay (ps) | Series L at low f (nH) | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |
|---|---|---|---|---|---|
| openEMS coarse | 535296 | 4.41 | 0.86 | -4.01 | -5.56 |
| openEMS medium | 842688 | 4.41 | 0.85 | -4.00 | -5.56 |
| openEMS fine | 1602204 | 4.39 | 0.86 | -4.00 | -5.55 |
| FYSA | - | 4.36 | 0.85 | -4.05 | -5.53 |

*Model plane gaps* is on, as by default. How the opening is solved, two more
slots, pairs across a gap and what is left out are in
[validation.md](validation.md), *Plane gaps*. With it off FYSA solves both as the
plain line: no reflection, no loss, no added delay.

- **Slot (1 mm x 8 mm):** S21 within 0.2 dB to 10 GHz and 0.35 dB above. From
  10 GHz 40 % or more of the power reaches neither port: it travels along the
  slot and between the planes.
- **Split:** S21 within 0.05 dB at every frequency listed.
- openEMS's three meshes agree within 0.02 dB on both, far better than on the
  via.

The solid L3 plane 1.0 mm below carries part of the return current here, so a
two-layer board would be worse; and the planes are endless, so the 40 % that
leaves is not reflected back by board edges as it would be on a real board.

### What Part B does not show

- One stackup and one antipad size here. Six more vias are in
  [validation.md](validation.md), *Vias from their fields*, against FYSA's own
  3D solves with openEMS.
- No inner-layer pads, no back-drill, no connector, no BGA breakout.
- No loss, no copper thickness, no roughness.
- No measurement. openEMS is one more model, settled to about 3 % here.
