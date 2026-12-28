# Solve in 3D

*Simulate > Solve in 3D* (or `python FYSA.py solve3d`) cuts one via, one
differential pair's two vias, a plane crossing or a part's footprint out of
the board and solves it with a full-wave 3D solver. The result is shown beside
FYSA's fast model, and for vias and plane crossings it replaces the fast model
in every simulation, for as long as the board does not change there.

## Using it

1. Select a signal and open *Simulate > Solve in 3D*. The other leg of a
   differential pair is added for you.
2. The first time, press **Download openEMS** (64-bit Windows, 65 MB, 156 MB
   unpacked, into `%LOCALAPPDATA%\FYSA\openEMS`), or **Choose Program** for one
   you already have.
3. Pick a structure. The preview shows the copper that will be solved, layer
   by layer, and the numbered ports; the line below gives a rough time.
4. **Solve**. It runs in the background at below-normal priority and can be
   stopped. The window can stay open while you work elsewhere.
5. Read the one-line verdict, the S-parameters and the TDR, 3D against the fast
   model. **Export Touchstone** saves the 3D result, **Remove Result** goes back
   to the fast model. *Use 3D results* on the Simulation tab turns them all off.

A result carries a fingerprint of the copper, stackup, ports and settings it
was made from. FYSA rebuilds the model before using one; if anything that
matters has changed the result is marked *Out of date* and is not used.

From the command line:

```
python FYSA.py solve3d DESIGN --net CLK                  # list what can be solved
python FYSA.py solve3d DESIGN --net CLK --solve 1        # solve number 1
python FYSA.py solve3d DESIGN --net P --net N --solve all --check --output results
```

## The solver

[openEMS](https://www.openems.de) is an FDTD field solver under
GPL-3.0-or-later. FYSA does not contain or link it: it writes a model file,
runs the program, and reads the voltages and currents it records. The download
is the openEMS project's own v0.37.0 Windows package from its GitHub release
page; the address, size and SHA-256 are fixed in `fysa/solver3d/install.py`
and a file that differs is refused. The environment variable `FYSA_OPENEMS`
names another program.

The Windows package has been run through FYSA on one Windows PC: the download,
the solves and the tests passed, and an earlier mesh's accuracy table came out
the same as on Linux. The table's times are from openEMS v0.37.0 built for Linux.

## How far it can be trusted

### Against the stored fine-mesh runs

`scripts/validate_solve3d.py` solves the structures of the
[cross-check](validation-crosscheck.md) from their boards and puts each result
through FYSA's circuit engine. RMS error of the complex S-parameters to 20 GHz,
including 12 mm of trace (4 cores):

| Structure | Fast model S11 / S21 | 3D quick | 3D normal | 3D fine | Time, normal |
|---|---|---|---|---|---|
| Via, return vias beside it | 0.035 / 0.026 | 0.013 / 0.011 | 0.009 / 0.016 | 0.011 / 0.016 | 6 s |
| Via without return vias | 0.029 / 0.045 | 0.011 / 0.006 | 0.007 / 0.013 | 0.008 / 0.011 | 7 s |
| Via with a stub | 0.098 / 0.108 | 0.020 / 0.031 | 0.030 / 0.039 | 0.011 / 0.018 | 7 s |
| 1 mm x 8 mm slot | 0.022 / 0.026 | 0.017 / 0.016 | 0.015 / 0.015 | 0.017 / 0.016 | 6 s |

The fast models are *Vias from their fields* and *Model plane gaps*, both on by
default. For these shapes a stub gains most from a 3D solve; a plain via or a
straight slot gains little.

The reference runs use the **same solver** with an independently written
geometry and mesh. The table therefore checks FYSA's cutting-out, meshing and
port handling; it does not check openEMS, nor the board data. **No result has
been compared with a measurement**: no open measured data for vias was found
([open measured data](open-measured-data.md)).

### Mesh

The field at the edge of a thin sheet makes its copper act about a third of a
cell larger than the cells it fills. Straight trace and slot edges have grid
lines that allow for it (openEMS's "thirds rule"). Round pads and antipads
can't, so their copper is drawn a third of a cell smaller. Results kept from
before this was added stay in use until the place is solved again.

*Check with a coarser mesh* solves twice and gives the largest RMS change of
any S-parameter. Between Quick and Normal that was 0.05 for a via and 0.065 for
a pair of vias to 30 GHz on a dense 14-layer board. The change is mostly delay,
of the order of a picosecond.

A round barrel is drawn as a square post of the same electrical radius (half
side = radius / 1.1803, from the logarithmic capacity of a square,
Gamma(1/4)^2 / (4 pi^1.5) times its side). A circle on a coarse grid keeps only
the grid points inside it and comes out too thin.

### Time

On a dense 14-layer board, to 30 GHz with losses, a pair's two vias (4 ports)
at Normal take about 1 min 55 s on 4 cores under Linux. Before the mesh far
from the via was made leaner (14 % less work, result changed by at most 0.01),
these were the times:

| | Quick | Normal |
|---|---|---|
| One via (2 ports), Linux, 4 cores | 22 s | 45 s |
| One via (2 ports), Windows, 20 cores | 25 to 30 s | 45 s |
| A pair's two vias (4 ports), Linux, 4 cores | 73 s | 149 s |
| A pair's two vias (4 ports), Windows, 20 cores | 66 s | 132 s |

More cores gain little: on the Windows PC one via took 35 s with 4 threads,
27 s with 8 and 25 s with 20. Setting up inside openEMS, before the fields are
stepped, took 6.6 s of 25.9 s there.

One run is needed per port. Structures with more ports or larger boxes take
longer. The time shown in the window uses the speed of the last solve on the
same computer, and is rough.

## What it leaves out

- **Feed lines are straightened.** Traces leave the box straight, along an
  axis; the bends near the via are not solved. FYSA notes the angle turned.
- **Neighbours.** Vias and traces of other signals inside the box are left out,
  apart from a pair's own two. Copper on the trace's own layer within three
  dielectric heights of a feed line is removed, and the plane under a feed line
  is made solid.
- **Copper has no thickness** except in its loss; the thickness of inner copper
  is added to a dielectric, so the barrel keeps its length. No solder mask.
- **Losses.** The loss tangent is exact at 5 GHz only (it is modelled as a
  conductivity). Barrels are lossless. Copper roughness is not included.
- **Via-in-pad** (a pin on the via with no trace between) cannot be solved yet;
  FYSA says so.
- **Footprints** are for viewing and export only: simulations do not use them.
  The part itself is not modelled. On a through-hole pin the port stands on the
  rim of the pad. With one ground pin the test connector loses a third to a half
  of the power by 20 GHz; a ring of ground vias brought most of that back, which
  is what loss into the space between the planes would do, but nothing
  independent confirms the port above about 10 GHz.
- **Outside the solved band.** Below 1 GHz the result is joined to the known DC
  value. Above the highest frequency the last value is held with its delay: a
  guess, there only so that a fast edge's last harmonics do not see a hole.
- **Delays** listed by the DDR timing and length reports still use the fast
  model of the barrel.

## Code

| Module | |
|---|---|
| `fysa/solver3d/extract.py` | The model from the board: box, copper, barrels, ports |
| `fysa/solver3d/mesh.py` | Grid lines |
| `fysa/solver3d/openems.py` | The model file, running the program, reading its records |
| `fysa/solver3d/ports.py` | S-parameters from the records, with the feed lines taken off |
| `fysa/solver3d/block.py` | A result as an element of the circuit engine |
| `fysa/solver3d/store.py` | What can be solved, kept results, fitting them into a net |
| `fysa/solver3d/compare.py` | 3D against the fast model |
| `fysa/solver3d/install.py` | Finding and downloading openEMS |
| `fysa/viewer/solve3d_dialog.py`, `fysa/cli_3d.py` | The window and the command |

`tests/test_solver3d_openems.py` runs the real solver and is skipped where
there is none.
