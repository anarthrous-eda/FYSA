# Checking the via transition against openEMS

The [transient simulator](transient-simulator.md) includes a video preset with zero, one
and four ground vias. This check compares two independent field solvers on that preset.
The dimensions and pulse are estimates based on the video. The Ansys project
and numerical data behind the video were unavailable.

## Reproduce the comparison

Set up openEMS in FYSA under **Board → Simulate → Solve in 3D**, or point
`FYSA_OPENEMS` at the installed executable. For one comparison, run
**Video demo • via transition** in the Transient Simulator. Choose
**Check against openEMS** below the setup panel. The report opens in
**Measurements & model** and the original animation stays available.
The standard mesh uses openEMS normal. Selecting **Finer 3D mesh** uses
openEMS fine.

To reproduce all rows, run the following from the FYSA checkout with its Python
environment active.

```sh
python -m scripts.crosscheck_transient_openems
```

The script runs twelve solves and reports peaks and percentage differences. Add
`--returns 0 4` to compare only the two cases shown in the video. The script uses
temporary directories and removes the simulation files after each run.

Both solvers start from `video_experiment()`. The board is 14 × 4 mm with a
0.19 mm trace, 0.10 mm outer dielectrics and a 1.00 mm plane gap. The signal via
at (7, 2) mm has a 0.30 mm drill, 0.60 mm pad and 1.00 mm antipad. The single
ground via sits at (7, 3.2) mm. Four ground vias sit 1.2 mm from the centre
in the ±X and ±Y directions. They connect only the two reference planes.
Both solvers use ideal conductors and a dielectric with relative permittivity
4.2 and loss tangent 0.02 represented by conductivity at 5 GHz.

FYSA records 600 ps with a 2 V open-circuit pulse, a 50 Ω source and a
50 Ω load. The waveform begins at zero, ramps up over 40 ps, holds for
40 ps, then ramps down over 40 ps. The 10–90% transition time is 32 ps.
The script uses openEMS's analytical custom excitation (type 10) to match
these timings. The regular **openEMS coupon** solver in the GUI uses a
Gaussian pulse.

## Peaks at common locations

Each row is scaled to **1 V peak magnitude at the driven port**. This accounts for
the arbitrary amplitude of openEMS's field excitation and small differences in
the launch models. Figures are rounded. The comparison used openEMS 0.37.0.

| Ground vias | Solver and mesh | P1 (mV) | Jsurf (A/m) | E (V/m) |
| ---: | --- | ---: | ---: | ---: |
| 0 | FYSA standard | 514.84 | 42.35 | 488.38 |
| 0 | FYSA finer | 517.77 | 43.90 | 492.31 |
| 0 | openEMS normal | 548.28 | 45.59 | 521.06 |
| 0 | openEMS fine | 552.07 | 45.34 | 520.33 |
| 1 | FYSA standard | 305.79 | 42.35 | 281.15 |
| 1 | FYSA finer | 303.33 | 43.90 | 281.78 |
| 1 | openEMS normal | 321.87 | 45.63 | 288.49 |
| 1 | openEMS fine | 319.95 | 45.27 | 283.45 |
| 4 | FYSA standard | 58.08 | 42.40 | 36.27 |
| 4 | FYSA finer | 62.25 | 43.96 | 41.34 |
| 4 | openEMS normal | 55.97 | 45.54 | 33.07 |
| 4 | openEMS fine | 52.30 | 44.67 | 33.05 |

- **P1** measures voltage across the two planes at (9.8, 2) mm. The script
  uses the full recorded voltage history. openEMS snaps the probe to its mesh.
- **Jsurf** samples the outer face of L2 under the incoming trace at (3.5, 2) mm.
  FYSA reconstructs sheet current from nearby tangential magnetic fields.
  The openEMS check uses the first H sample strictly between L2 and the trace.
- **E** samples the field in the gap at (5.25, 0.75, 0.60) mm. This point
  clears the ground via at (7, 0.8) mm. The current and electric field comparisons
  interpolate vector components before taking magnitudes. Each uses up to 121
  frames. The reference solve saves a strip across both points at full mesh
  resolution, while the solver advances the entire coupon.

## Agreement on the finer meshes

The script divides each absolute peak difference by the corresponding openEMS
fine result. Each percentage below compares the same location and quantity.

| Ground vias | P1 difference | Jsurf difference | E difference |
| ---: | ---: | ---: | ---: |
| 0 | 6.2% | 3.2% | 5.4% |
| 1 | 5.2% | 3.0% | 0.6% |
| 4 | 19.0% | 1.6% | 25.1% |

With four returns the peak plane voltage falls by **88.0% in FYSA** and
**90.5% in openEMS** relative to each solver's zero-return result. The small
remaining signal is less certain. For example, the E peak in the four-via
case differs by 8.29 V/m per volt of launch. Refining FYSA's mesh alone
changes that value by 5.08 V/m per volt. FYSA models round posts with
adjusted edge coefficients. The openEMS fixture uses square posts matched
to the electrical radius. The port locations, field interpolation and
absorbing boundaries also differ. Further refinement or measurements are
needed for precise residual amplitudes. These peak comparisons do not
establish agreement at every point or time.

## How much the mesh changes the animation

The last three columns in the script show **unscaled FYSA peaks** across the
recording, using the preset's actual drive. Here the sheet maximum covers all
L2 outer copper, the rim maximum covers radii of 0.50–0.90 mm around the signal
via, and perimeter E covers the outermost sampled cells on all four sides of
the plane gap. Peaks can occur at different times. The colour limits only
affect how the viewer draws them.

| Ground vias | FYSA mesh | L2 peak (A/m) | Rim peak (A/m) | Perimeter E (V/m) |
| ---: | --- | ---: | ---: | ---: |
| 0 | Standard | 47.14 | 37.66 | 688.54 |
| 0 | Finer | 51.05 | 40.10 | 758.11 |
| 1 | Standard | 47.14 | 39.99 | 396.63 |
| 1 | Finer | 51.06 | 41.94 | 430.39 |
| 4 | Standard | 47.22 | 43.06 | 105.99 |
| 4 | Finer | 51.06 | 44.56 | 117.69 |

A nearby return path reduces the field spreading across the plane gap. It can
also concentrate current locally near the via. The incoming trace still needs
return current on L2 in all three cases, so its peak alone is a poor measure
of cavity noise. Refinement changes the largest perimeter E by roughly 9–11%.
Use the same scale and mesh for comparisons and treat local maxima near metal
edges as mesh sensitive.
