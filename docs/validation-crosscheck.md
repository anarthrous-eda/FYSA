# FYSA against independent field solvers

[Validation](validation.md) checks every FYSA model against closed forms. This
page is the first comparison with other people's solvers: two free 2D field
solvers for the line parameters, and a free 3D full-wave solver (openEMS) for
a via and for a trace crossing a gap in its reference plane. It measures
FYSA's models as they are; nothing in FYSA was changed for it.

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

Two of these have had a model added since this cross-check was made, and the
numbers on this page are without them (`scripts/crosscheck_3d.py` turns both
off, and the surface-pad model too, since the structures have no pad at
their ports, and microstrip dispersion, since the results are normalised to
the trace's low-frequency impedance):

- Row 1, the slot and the split: *Model plane gaps* (on by default) now puts
  the opening's impedance in series. How it does against the same openEMS
  runs is in [validation.md](validation.md), *Plane gaps*.
- Row 2, the pad at a stub's open end: *Via pad capacitance* (off by
  default) adds the via's pads. See [validation.md](validation.md), *Via
  pads*.

| # | What | FYSA against the reference | Reference settled to | Cause, in our view |
|---|---|---|---|---|
| 1 | Trace over a slot or a split in its reference plane | FYSA: no effect at all. openEMS: S21 -1.5 dB at 5 GHz and -5.5 dB at 10 GHz for a 1 mm x 8 mm slot; -0.7 dB at 1 GHz and -4.0 dB at 10 GHz for a split | 0.02 dB across three meshes | Not modelled: the line is solved as if the plane were solid (already listed under "What the solver leaves out"). The return-path check is there to flag such a trace (not run here), but nothing reaches the S-parameters, eye or TDR. |
| 2 | Via stub resonance | FYSA 26.0 GHz, openEMS 20.2 to 20.8 GHz (FYSA 25 to 29 % high) | 3 % across three meshes | The barrel is not a coaxial line of the antipad's diameter (gap 3), and the pad at the stub's open end adds capacitance FYSA leaves out: removing that pad in openEMS moves the null from 20.2 to 22.7 GHz. |
| 3 | Via impedance | FYSA 40.1 ohm (coaxial formula), openEMS effective 56.5 ohm: FYSA 28 % low. With no ground via nearby 35.2 against 65.0 ohm | 3 % across three meshes | Between the planes the return current is not on a cylinder of the antipad's diameter: it runs on the ground vias 1 mm away (or, with none, spreads into the plane pair), so the barrel is more inductive than the coaxial form says. FYSA therefore shows this via as a capacitive dip where the 3D result is slightly inductive. The +-25 % in validation.md was the right size; its sign here is "FYSA low". |
| 4 | Power a via puts into the plane pair | FYSA: none (lossless two-port). openEMS: 14 % of the power at 20 GHz reaches neither port with two ground vias, 25 % at 10 GHz with none | as 3 | Not modelled in the signal path (the return-path cavity model covers it for an aggressor's noise only). In openEMS the planes run into an absorbing boundary, so this is the power launched into the plane pair, not what a finite board with its resonances would do. |
| 5 | Dielectric loss (G) of microstrip and of stripline between unlike plies | +12 to +18 % high; total loss +8 to +14 % high at 1 to 10 GHz | 0.1 % (the two js-2d-fields solvers agree, and so does FYSA's own field solver) | The simulations take G as the layer's Df times the whole capacitance (`netcircuit._loss_fns`), as if all the field were in the lossy dielectric. FYSA's field solver already computes the field-weighted G, within 0.1 % of the reference, but the simulations do not use it. |
| 6 | Resistance of a pair in its odd mode | +14 % (tight microstrip pair), +5 % (stripline pair) | not quantified (one solver) | Each line of a pair gets its single-line resistance (proximity effect is left out, as validation.md says). It matches the pair's self term R11 within 1.3 %. |
| 7 | Resistance at 100 MHz | +2 to +9 % high | reference's two solvers differ by up to 6 % on R | The sqrt(Rdc^2 + Rac^2) blend where the skin depth (6.6 um) is comparable with the copper thickness. |
| 8 | Resistance of an offset stripline | +6.8 % high at 1 to 10 GHz | as 7 | Wheeler's rule on closed-form impedances of two unequal half-striplines; the same 7 % validation.md already reports against FYSA's own solver. |
| 9 | Soldermask shape | Z0 2.9 % low, effective Dk 4.7 % high against a mask that follows the copper | 0.1 % | FYSA fills mask from the board surface to the mask's top over the trace, right across the section. A real mask is thinner beside the trace. On FYSA's own flat-topped shape FYSA and js-2d-fields agree to 0.6 %. |
| 10 | Microstrip Z0 and effective Dk | Z0 0.2 to 0.5 % low, effective Dk between -0.6 and +1.1 % | references differ from each other by up to 0.7 % on Z0 and 1.7 % on effective Dk | Within the spread of the references and within the +-0.5 % / +-1 % FYSA shows. Not a gap. |
| 11 | Stripline Z0, pair impedances, kL, kC | within 0.1 % of js-2d-fields, 0.6 % of MMTL; coupled microstrip kL 2 % below js-2d-fields and equal to MMTL | as 10 | Agreement. |

Rows 1 to 4 are what a 3D solver adds. Rows 5 to 9 are 2D and could be
closed inside FYSA's present models.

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
| ms_mask | microstrip | 0.15 | 0.035 | 0.10 | - | 4.2 / 0.02 | ms_thick under 20 um mask, Dk 3.5, Df 0.025 |
| sl_centred | stripline | 0.15 | 0.018 | 0.20 | 0.20 | 4.2 / 0.02 | midway between planes |
| sl_offset | stripline | 0.12 | 0.035 | 0.10 | 0.40 | 4.5 / 0.015 below, 3.9 / 0.022 above | 4x nearer one plane, two plies |
| ms_pair | microstrip pair | 0.15, gap 0.15 | 0.035 | 0.10 | - | 4.2 / 0.02 | edge-coupled |
| sl_pair | stripline pair | 0.12, gap 0.15 | 0.018 | 0.15 | 0.15 | 4.2 / 0.02 | edge-coupled, centred |

FYSA's numbers are what its simulations use: `fysa.solver2d.board_xsec` for
Z0, effective Dk, L and C at the default tolerance, and
`fysa.sim.netcircuit.line_fns` for R(f), the internal inductance, G(f) and
dispersion,
with the roughness setting at 0. Roughness is not compared: FYSA uses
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
| ms_thin | eff. Dk | 3.108 | 3.125 | 3.126 | 3.098 | -0.5 % | -0.6 % | +0.3 % |
| ms_thick | Z0 (ohm) | 53.76 | 53.96 | 53.98 | 53.95 | -0.4 % | -0.4 % | -0.4 % |
| ms_thick | eff. Dk | 2.933 | 2.950 | 2.952 | 2.914 | -0.6 % | -0.6 % | +0.7 % |
| ms_wide | Z0 (ohm) | 49.76 | 49.94 | 49.93 | 49.84 | -0.4 % | -0.3 % | -0.2 % |
| ms_wide | eff. Dk | 3.282 | 3.299 | 3.302 | 3.273 | -0.5 % | -0.6 % | +0.3 % |
| ms_mask | Z0 (ohm) | 49.71 | 49.91 | 49.89 | 49.98 | -0.4 % | -0.4 % | -0.5 % |
| ms_mask | eff. Dk | 3.434 | 3.452 | 3.453 | 3.396 | -0.5 % | -0.6 % | +1.1 % |
| sl_centred | Z0 (ohm) | 52.26 | 52.22 | 52.21 | 52.56 | +0.1 % | +0.1 % | -0.6 % |
| sl_centred | eff. Dk | 4.200 | 4.200 | 4.200 | 4.194 | -0.0 % | -0.0 % | +0.1 % |
| sl_offset | Z0 (ohm) | 46.92 | 46.92 | 46.89 | 47.19 | -0.0 % | +0.1 % | -0.6 % |
| sl_offset | eff. Dk | 4.247 | 4.247 | 4.248 | 4.235 | -0.0 % | -0.0 % | +0.3 % |
| ms_pair | Z even (ohm) | 59.77 | 60.03 | 60.06 | 59.80 | -0.4 % | -0.5 % | -0.1 % |
| ms_pair | Z odd (ohm) | 46.97 | 46.97 | 46.99 | 47.00 | -0.0 % | -0.0 % | -0.1 % |
| ms_pair | kL | 0.1689 | 0.1723 | 0.1724 | 0.1690 | -2.0 % | -2.1 % | -0.1 % |
| ms_pair | kC | 0.0703 | 0.0711 | 0.0711 | 0.0703 | -1.1 % | -1.1 % | +0.0 % |
| sl_pair | Z even (ohm) | 54.53 | 54.50 | 54.52 | 54.52 | +0.1 % | +0.0 % | +0.0 % |
| sl_pair | Z odd (ohm) | 44.63 | 44.59 | 44.61 | 44.62 | +0.1 % | +0.0 % | +0.0 % |
| sl_pair | kL | 0.0999 | 0.1000 | 0.0999 | 0.0998 | -0.2 % | -0.1 % | +0.0 % |
| sl_pair | kC | 0.0999 | 0.1000 | 0.0999 | 0.0998 | -0.2 % | -0.1 % | +0.0 % |

- FYSA's microstrip Z0 is 0.3 to 0.4 % below js-2d-fields and 0.2 to 0.5 %
  below MMTL; its effective Dk sits between the two. validation.md already
  says FYSA reads about 0.1 % low at the default tolerance; the rest is
  inside the spread of the references.
- Stripline and the stripline pair: within 0.1 % of js-2d-fields. Microstrip
  pair: the odd mode within 0.1 % of all three; the even mode 0.4 to 0.5 %
  below js-2d-fields and 0.1 % below MMTL.
- Coupled microstrip kL: FYSA 0.1689, MMTL 0.1690, js-2d-fields 0.1723 with
  both of its solvers. The references disagree by 2 %; FYSA is with MMTL.
  We did not find out why js-2d-fields differs (its ground plane has
  thickness and a finite box, which may matter for the even mode: its Z even
  is also the 0.4 % outlier).

### Resistance and loss

| Case | f (GHz) | R FYSA (ohm/m) | R full-wave | R diff | loss FYSA (dB/m) | loss full-wave | loss diff | loss QS | loss diff to QS |
|---|---|---|---|---|---|---|---|---|---|
| ms_thin | 0.1 | 9.38 | 8.75 | +7.2 % | 1.14 | 1.04 | +9.4 % | 1.05 | +8.5 % |
| ms_thin | 1 | 28.07 | 27.48 | +2.2 % | 5.66 | 5.21 | +8.5 % | 5.21 | +8.6 % |
| ms_thin | 5 | 62.44 | 61.31 | +1.9 % | 21.60 | 19.55 | +10.5 % | 19.49 | +10.8 % |
| ms_thin | 10 | 88.25 | 86.82 | +1.6 % | 40.09 | 36.12 | +11.0 % | 35.90 | +11.7 % |
| ms_thick | 0.1 | 13.81 | 13.54 | +2.0 % | 1.42 | 1.34 | +6.2 % | 1.34 | +6.2 % |
| ms_thick | 1 | 42.56 | 41.87 | +1.6 % | 6.55 | 6.01 | +9.0 % | 5.97 | +9.8 % |
| ms_thick | 5 | 94.93 | 93.41 | +1.6 % | 23.35 | 20.81 | +12.2 % | 20.70 | +12.8 % |
| ms_thick | 10 | 134.21 | 132.19 | +1.5 % | 42.26 | 37.29 | +13.3 % | 37.06 | +14.0 % |
| ms_wide | 0.1 | 1.99 | 1.93 | +3.1 % | 0.50 | 0.46 | +8.8 % | 0.46 | +9.2 % |
| ms_wide | 1 | 6.23 | 6.11 | +2.0 % | 3.85 | 3.49 | +10.4 % | 3.47 | +10.8 % |
| ms_wide | 5 | 13.91 | 13.78 | +0.9 % | 17.97 | 16.40 | +9.5 % | 15.99 | +12.4 % |
| ms_wide | 10 | 19.67 | 19.93 | -1.3 % | 35.64 | 33.45 | +6.5 % | 31.31 | +13.8 % |
| ms_mask | 0.1 | 13.81 | 13.53 | +2.1 % | 1.54 | 1.49 | +3.0 % | 1.49 | +3.3 % |
| ms_mask | 1 | 42.56 | 41.84 | +1.7 % | 7.09 | 6.94 | +2.2 % | 6.92 | +2.5 % |
| ms_mask | 5 | 94.93 | 93.36 | +1.7 % | 25.25 | 24.71 | +2.2 % | 24.65 | +2.5 % |
| ms_mask | 10 | 134.21 | 132.10 | +1.6 % | 45.69 | 44.75 | +2.1 % | 44.59 | +2.5 % |
| sl_centred | 0.1 | 14.82 | 13.65 | +8.6 % | 1.60 | 1.50 | +6.7 % | 1.47 | +8.9 % |
| sl_centred | 1 | 42.77 | 41.82 | +2.3 % | 7.29 | 7.21 | +1.1 % | 7.01 | +3.9 % |
| sl_centred | 5 | 94.78 | 92.89 | +2.0 % | 26.64 | 26.48 | +0.6 % | 26.00 | +2.5 % |
| sl_centred | 10 | 133.89 | 131.29 | +2.0 % | 48.69 | 48.46 | +0.5 % | 47.76 | +1.9 % |
| sl_offset | 0.1 | 15.87 | 14.86 | +6.8 % | 1.84 | 1.69 | +9.4 % | 1.66 | +11.3 % |
| sl_offset | 1 | 48.66 | 45.60 | +6.7 % | 8.36 | 7.54 | +10.9 % | 7.46 | +12.1 % |
| sl_offset | 5 | 108.49 | 101.55 | +6.8 % | 29.46 | 26.08 | +13.0 % | 25.84 | +14.0 % |
| sl_offset | 10 | 153.38 | 143.67 | +6.8 % | 53.09 | 46.67 | +13.7 % | 46.33 | +14.6 % |

- **R from 1 GHz up** is within 2.3 % of the full-wave reference on every
  microstrip and on the centred stripline, and 6.7 to 6.8 % high on the
  offset stripline. This is the first check of FYSA's skin-effect
  resistance against a solver that is not FYSA's own. Given that the
  reference's two solvers differ by up to 6 % on R, 2 % is agreement; the
  offset-stripline figure repeats the 7 % validation.md reports and is the
  one real conductor-loss gap.
- **R at 100 MHz** is 2 to 9 % high: the skin depth is 6.6 um, comparable
  with the 18 and 35 um copper, and FYSA's sqrt(Rdc^2 + Rac^2) blend
  overshoots in that transition.
- **Total loss from 1 GHz is 8 to 14 % high on bare microstrip and on the
  two-ply stripline, and never low.** Almost all of that is G (next table).
- ms_wide at 5 and 10 GHz: the full-wave reference shows dispersion on the
  0.8 mm substrate (its L and C are 3 % and 1 % above the quasi-static ones
  at 10 GHz). FYSA's simulations have a model of it since (*Microstrip
  dispersion*, see [validation.md](validation.md)) and the figures here are
  with it: L and C are within 0.6 % of the full-wave ones at 10 GHz.

### Dielectric conductance, two ways

| Case | G used by FYSA's simulations (mS/m) | G from FYSA's field solver | js-2d-fields QS | simulations vs QS | field solver vs QS |
|---|---|---|---|---|---|
| ms_thin | 14.808 | 12.991 | 12.984 | +14.1 % | +0.1 % |
| ms_thick | 13.355 | 11.285 | 11.279 | +18.4 % | +0.0 % |
| ms_wide | 15.278 | 13.576 | 13.568 | +12.6 % | +0.1 % |
| ms_mask | 15.626 | 15.220 | 15.208 | +2.8 % | +0.1 % |
| sl_centred | 16.437 | 16.437 | 16.422 | +0.1 % | +0.1 % |
| sl_offset | 18.965 | 16.327 | 16.309 | +16.3 % | +0.1 % |

The reference weights each dielectric's loss tangent by the electric energy
in it. FYSA's field solver does the same (`G_per_omega`) and agrees to
0.1 %. The simulations instead use `2 pi f C tan(delta)` with the whole
capacitance and the thickness-weighted Df of the plies next to the layer
(Djordjevic-Sarkar in frequency, fitted at 1 GHz like the reference). That
counts the field in the air above a microstrip as lossy (+12 to +18 %), and
on sl_offset it weights the two plies by thickness where the field is mostly
in the thin one (+16 %). Under soldermask most of the field is in lossy
material and the gap is 2.7 %; in a homogeneous stripline it is zero.

### Resistance of a pair

| Pair | f (GHz) | FYSA R per line (ohm/m) | full-wave R11 | R odd | R even | FYSA vs R odd | FYSA vs R even |
|---|---|---|---|---|---|---|---|
| ms_pair | 0.1 | 13.81 | 13.71 | 12.08 | 15.35 | +14.4 % | -10.0 % |
| ms_pair | 1 | 42.56 | 42.47 | 37.18 | 47.76 | +14.5 % | -10.9 % |
| ms_pair | 5 | 94.93 | 94.81 | 82.91 | 106.71 | +14.5 % | -11.0 % |
| ms_pair | 10 | 134.21 | 134.17 | 117.29 | 151.05 | +14.4 % | -11.1 % |
| sl_pair | 0.1 | 17.90 | 16.65 | 16.05 | 17.25 | +11.6 % | +3.8 % |
| sl_pair | 1 | 51.30 | 50.64 | 48.74 | 52.54 | +5.3 % | -2.4 % |
| sl_pair | 5 | 113.59 | 112.27 | 108.09 | 116.45 | +5.1 % | -2.4 % |
| sl_pair | 10 | 160.45 | 158.63 | 152.73 | 164.52 | +5.1 % | -2.5 % |

FYSA's per-line resistance equals the pair's self term R11 within 1.3 % from
1 GHz. The mutual term R12, which FYSA leaves out, makes the odd-mode
(differential) resistance lower and the even-mode higher than R11 on these
pairs: FYSA's figure for a differential pair's conductor loss is 14 % high
on the tight microstrip pair and 5 % high on the stripline pair. Only the
full-wave solver gives this, so there is no second reference for it.

### Soldermask shape

js-2d-fields can draw a mask that follows the copper (20 um on the board, on
the trace top and on its sides). FYSA's mask is flat-topped. On FYSA's shape
FYSA and js-2d-fields agree (ms_mask above, within 0.6 %). Against the conformal shape
(`ms_mask_conformal` in the stored file) FYSA's Z0 is 49.71 against
51.18 ohm (-2.9 %) and its effective Dk 3.434 against 3.280 (+4.7 %). Which
shape is nearer a real board depends on the mask process; this only sizes the
difference between the two drawings.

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
| via_stub_nopad | via_stub with no pad on L4 (openEMS only; FYSA's model has no pads, so its result is the same) |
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
tool finds it (FYSA 49.43 ohm, openEMS 49.3 to 49.6 ohm), with reference
planes 6 mm either side of the discontinuity. FYSA's board is built the way
the tests build boards (`tests/design_builder.py`), with the planes as
copper regions with the antipads or the slot cut out, so FYSA measures the
antipad from the copper as it does on a real design.

### How far openEMS is settled

FDTD on a finite mesh is not ground truth either. Three checks:

1. **Its plain line against FYSA's 2D solve** (and Hammerstad-Jensen):

   FYSA 2D (2 um copper): Z0 49.43 ohm, effective Dk 3.194, 5.962 ps/mm. Hammerstad-Jensen, zero thickness: Z0 49.71 ohm, effective Dk 3.207, 5.974 ps/mm.

   | Mesh | Cell (um) | Cells | Wall (s) | Z0 2.4 GHz | Z0 20.8 GHz | eff. Dk 2.4 GHz | eff. Dk 20.8 GHz | Delay (ps/mm, to 5 GHz) | Z0 vs FYSA | Delay vs FYSA | worst S11 to 20 GHz (dB) |
   |---|---|---|---|---|---|---|---|---|---|---|---|
   | coarse | 67 | 439520 | 39 | 49.34 | 50.16 | 3.213 | 3.253 | 5.977 | -0.2 % | +0.3 % | -48 |
   | medium | 50 | 715008 | 109 | 49.47 | 50.29 | 3.212 | 3.252 | 5.978 | +0.1 % | +0.3 % | -47 |
   | fine | 33 | 1411280 | 318 | 49.55 | 50.38 | 3.210 | 3.251 | 5.978 | +0.2 % | +0.3 % | -47 |

   Impedance within 0.2 %, delay within 0.3 % at every mesh; the line's own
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

FYSA's via: antipad 1.18 mm (measured), barrel Z0 40.1 ohm, Dk 4.20, stub 0.00 mm.

| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) | S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) | power not reaching either port, openEMS |
|---|---|---|---|---|---|---|---|
| 1.0 | -41.9 | -38.0 | -0.01 | 0.00 | -3.7 | -3.5 | 0.2 % |
| 5.0 | -26.7 | -24.1 | -0.06 | -0.02 | -18.3 | -17.7 | 1.2 % |
| 10.0 | -22.9 | -18.6 | -0.19 | -0.06 | -36.4 | -35.2 | 3.7 % |
| 15.0 | -20.8 | -15.8 | -0.39 | -0.12 | -54.5 | -52.5 | 7.7 % |
| 20.0 | -20.8 | -14.3 | -0.69 | -0.16 | -73.0 | -69.6 | 13.9 % |

| | Cells | Added delay (ps) | Net series L at low f (nH) | Effective Z (ohm) | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |
|---|---|---|---|---|---|---|
| openEMS coarse | 439520 | 10.43 | 0.11 | 54.8 | -0.18 | -0.72 |
| openEMS medium | 715008 | 10.44 | 0.13 | 56.2 | -0.19 | -0.72 |
| openEMS fine | 1411280 | 10.13 | 0.13 | 56.5 | -0.19 | -0.69 |
| FYSA | - | 9.81 | -0.19 | 40.5 | -0.06 | -0.16 |

- **Delay:** FYSA 9.81 ps, openEMS 10.1 to 10.4 ps. FYSA is 3 to 6 % short,
  which is at the edge of openEMS's own 3 %. No clear gap.
- **Impedance:** FYSA's coaxial barrel is 40.1 ohm (antipad read from the
  copper as 1.18 mm: 1.0 mm in the planes, 1.4 mm to the ground vias' pads
  on the outer layers, combined as FYSA does). The effective impedance of
  the openEMS via, from its delay and its low-frequency reflection (see
  `effective_impedance` in the script: a lumped view of our own, used only
  to put one number on it), is 56.5 ohm. **FYSA is 28 % low**, nine times
  openEMS's uncertainty. The sign matters: FYSA shows this via as a
  capacitive dip (equivalent to 80 fF of excess capacitance), the 3D
  result is slightly inductive (0.13 nH net). The reflection FYSA predicts
  is therefore 2.6 to 6.5 dB too large (-14.3 dB against -20.8 dB at
  20 GHz), on the pessimistic side.
- **Insertion loss:** FYSA's |S21| is within 0.6 dB of openEMS to 20 GHz and
  always higher. FYSA's via is a lossless two-port; in openEMS 3.7 % of the
  power at 10 GHz and 13.9 % at 20 GHz reaches neither port. It goes into
  the plane pair between L2 and L3 and out through the absorbing boundary.

### via_through_noreturn

FYSA's via: antipad 1.00 mm (measured), barrel Z0 35.2 ohm, Dk 4.20, stub 0.00 mm.

| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) | S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) | power not reaching either port, openEMS |
|---|---|---|---|---|---|---|---|
| 1.0 | -26.6 | -33.6 | -0.19 | 0.00 | -5.6 | -3.7 | 4.0 % |
| 5.0 | -17.3 | -19.8 | -0.84 | -0.05 | -21.6 | -18.2 | 15.7 % |
| 10.0 | -15.1 | -14.3 | -1.42 | -0.16 | -38.1 | -36.1 | 24.8 % |
| 15.0 | -14.0 | -11.6 | -1.82 | -0.31 | -53.7 | -53.5 | 30.2 % |
| 20.0 | -13.8 | -10.2 | -2.13 | -0.43 | -69.7 | -70.3 | 34.6 % |

| | Cells | Added delay (ps) | Net series L at low f (nH) | Effective Z (ohm) | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |
|---|---|---|---|---|---|---|
| openEMS coarse | 439520 | 11.66 | 0.28 | 63.0 | -1.44 | -2.24 |
| openEMS medium | 715008 | 11.60 | 0.30 | 64.2 | -1.42 | -2.15 |
| openEMS fine | 1411280 | 11.32 | 0.31 | 65.0 | -1.42 | -2.13 |
| FYSA | - | 10.13 | -0.32 | 36.1 | -0.16 | -0.43 |

With no ground via the return current has to cross from L2 to L3 through
the plane pair itself. openEMS: effective impedance 65 ohm, 4 % of the
power lost at 1 GHz, 25 % at 10 GHz, S21 -1.4 dB at 10 GHz. FYSA: the
antipad is read from the planes alone (1.0 mm), so its barrel is 35.2 ohm,
**44 % low**, and its S21 at 10 GHz is -0.16 dB. FYSA's return-path check
is there to flag a layer change with no stitching via, and the noise
estimate models the cavity for a victim (neither was run here), but the
signal's own S-parameters, eye and TDR do not see it. In a real board the plane pair is finite and resonant,
so the openEMS figure is the loss into an endless plane pair, not a
prediction for a board.

### via_stub

FYSA's via: antipad 1.18 mm (measured), barrel Z0 40.1 ohm, Dk 4.20, stub 1.41 mm.

| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) | S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) | power not reaching either port, openEMS |
|---|---|---|---|---|---|---|---|
| 1.0 | -33.4 | -28.6 | -0.01 | -0.01 | -2.0 | -2.1 | 0.2 % |
| 5.0 | -19.7 | -14.5 | -0.06 | -0.16 | -10.5 | -10.9 | 0.2 % |
| 10.0 | -11.3 | -8.2 | -0.39 | -0.72 | -24.4 | -23.0 | 1.3 % |
| 15.0 | -5.0 | -4.2 | -2.38 | -2.09 | -47.6 | -38.1 | 10.2 % |
| 20.0 | -2.0 | -1.4 | -12.74 | -5.60 | -43.9 | -58.3 | 31.6 % |

| | Cells | Added delay (ps) | Shunt C at low f (fF) | S21 null (GHz) | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |
|---|---|---|---|---|---|---|
| openEMS coarse | 439520 | 6.16 | 142 | 20.3 | -0.45 | -13.84 |
| openEMS medium | 715008 | 6.00 | 139 | 20.2 | -0.44 | -13.87 |
| openEMS fine | 1411280 | 5.81 | 133 | 20.8 | -0.39 | -12.74 |
| FYSA | - | 6.03 | 239 | 26.0 | -0.72 | -5.60 |

- **Null frequency:** FYSA 26.0 GHz, which is c / (4 L sqrt(Dk)) for the
  1.41 mm barrel, the same figure the SI tab reports for a via stub.
  openEMS 20.2 to 20.8 GHz. **FYSA is 25 to 29 % high.** A stub FYSA places
  safely above a signal's band may be inside it.
- **Why, as far as the runs show:** the same stub with no pad at its open
  end has its null at 22.7 GHz against 20.2 GHz with the pad (both at the
  medium mesh), so the end pad's capacitance is 2.5 GHz of the 5.8 GHz.
  The rest is the barrel: its low-frequency capacitance in openEMS is
  133 fF against FYSA's 239 fF, yet it resonates lower, so its inductance
  is well above the coaxial figure. That is the same finding as the via
  impedance above.
- **Below the null** FYSA is the pessimistic one at first (S21 -0.72 dB
  against -0.39 dB at 10 GHz, because of its larger capacitance) and then
  the optimistic one (-5.6 dB against -12.7 dB at 20 GHz).
- The depth of the null (-14 dB in openEMS, bottomless in FYSA) is set by
  loss; both are lossless here except for openEMS's power into the plane
  pair, so the depth is not compared.

The stub with no pad at its open end (openEMS at the medium mesh):

| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) | S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) | power not reaching either port, openEMS |
|---|---|---|---|---|---|---|---|
| 1.0 | -34.8 | -28.6 | -0.01 | -0.01 | -1.8 | -2.1 | 0.2 % |
| 5.0 | -21.3 | -14.5 | -0.04 | -0.16 | -9.5 | -10.9 | 0.1 % |
| 10.0 | -13.1 | -8.2 | -0.26 | -0.72 | -21.6 | -23.0 | 0.9 % |
| 15.0 | -6.8 | -4.2 | -1.42 | -2.09 | -40.6 | -38.1 | 7.1 % |
| 20.0 | -2.7 | -1.4 | -7.63 | -5.60 | -59.4 | -58.3 | 28.6 % |

| | Cells | Added delay (ps) | Shunt C at low f (fF) | S21 null (GHz) | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |
|---|---|---|---|---|---|---|
| openEMS medium | 715008 | 5.28 | 113 | 22.7 | -0.26 | -7.63 |
| FYSA | - | 6.03 | 239 | 26.0 | -0.72 | -5.60 |

### slot and split

Slot:

| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) | S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) | power not reaching either port, openEMS |
|---|---|---|---|---|---|---|---|
| 1.0 | -21.5 | none | -0.05 | 0.00 | -4.2 | 0.0 | 0.5 % |
| 5.0 | -7.3 | none | -1.50 | 0.00 | -21.5 | 0.0 | 10.5 % |
| 10.0 | -5.0 | none | -5.53 | 0.00 | -17.4 | 0.0 | 40.1 % |
| 15.0 | -5.9 | none | -5.71 | 0.00 | -2.4 | 0.0 | 47.2 % |
| 20.0 | -6.5 | none | -5.10 | 0.00 | 0.4 | 0.0 | 46.7 % |

| | Cells | Added delay (ps) | Series L at low f (nH) | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |
|---|---|---|---|---|---|
| openEMS coarse | 602208 | 12.29 | 1.34 | -5.55 | -5.11 |
| openEMS medium | 960960 | 12.27 | 1.34 | -5.54 | -5.10 |
| openEMS fine | 1821684 | 12.24 | 1.34 | -5.53 | -5.10 |
| FYSA | - | 0.00 | 0.00 | 0.00 | 0.00 |

Split:

| f (GHz) | S11 openEMS (dB) | S11 FYSA (dB) | S21 openEMS (dB) | S21 FYSA (dB) | S21 phase over the plain line, openEMS (deg) | same, FYSA (deg) | power not reaching either port, openEMS |
|---|---|---|---|---|---|---|---|
| 1.0 | -16.4 | none | -0.70 | 0.00 | -7.1 | 0.0 | 12.6 % |
| 5.0 | -8.9 | none | -2.65 | 0.00 | -12.7 | 0.0 | 32.8 % |
| 10.0 | -6.9 | none | -4.00 | 0.00 | -11.5 | 0.0 | 39.8 % |
| 15.0 | -6.0 | none | -4.91 | 0.00 | -8.6 | 0.0 | 42.5 % |
| 20.0 | -5.5 | none | -5.55 | 0.00 | -5.4 | 0.0 | 44.2 % |

| | Cells | Added delay (ps) | Series L at low f (nH) | S21 at 10 GHz (dB) | S21 at 20 GHz (dB) |
|---|---|---|---|---|---|
| openEMS coarse | 535296 | 4.41 | 0.86 | -4.01 | -5.56 |
| openEMS medium | 842688 | 4.41 | 0.85 | -4.00 | -5.56 |
| openEMS fine | 1602204 | 4.39 | 0.86 | -4.00 | -5.55 |
| FYSA | - | 0.00 | 0.00 | 0.00 | 0.00 |

With *Model plane gaps* off, FYSA solves both as the plain line: no
reflection, no loss, no added delay (with it on, see
[validation.md](validation.md), *Plane gaps*). openEMS:

- **Slot (1 mm x 8 mm):** barely visible at 1 GHz (S21 -0.05 dB, S11
  -21.5 dB), -1.5 dB at 5 GHz and -5.5 dB from 10 GHz up. At low frequency
  it acts as 1.34 nH in series and adds 12 ps of delay; from 10 GHz 40 %
  or more of the power reaches neither port (it travels along the slot and
  between the planes).
- **Split:** already -0.7 dB at 1 GHz (S11 -16 dB), -2.7 dB at 5 GHz,
  -4.0 dB at 10 GHz, -5.6 dB at 20 GHz.
- These are converged far better than the via (the three meshes agree
  within 0.02 dB on the slot).

This is the largest gap found, and it is one validation.md already lists as
left out. Two things limit what the figures mean: the solid L3 plane 1.0 mm
below carries part of the return current here, so a two-layer board would
be worse; and the planes are endless, so the 40 % that leaves is not
reflected back by board edges as it would be on a real board.

### What Part B does not show

- One via geometry, one stackup, one antipad size. The 28 % is for this via;
  the direction (coaxial form too low when the return is a few vias, not a
  cylinder) is physical, the size will vary with antipad and ground-via
  distance.
- No inner-layer pads, no back-drill, no differential via pair, no
  connector, no BGA breakout.
- No loss, no copper thickness, no roughness.
- No measurement. openEMS is one more model, settled to about 3 % here.
