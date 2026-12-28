# openEMS trial: what a 3D solver took to set up and run

A factual note from one trial, to help plan whether FYSA should embed a 3D
solver. openEMS (FDTD) was installed, driven from Python and used to solve
seven small structures for [the cross-check](validation-crosscheck.md#part-b-3d-via-stub-slot-and-split).
This note records the effort, the run times and what went wrong. It does not
recommend anything. Every number below comes from the run records in
`tests/data/crosscheck/openems/*.json` (printed by
`uv run python scripts/crosscheck_3d.py --runs`) unless it names another
source.

The machine: 4 cores, 15 GB, Ubuntu 24.04, shared with other jobs while the
runs were made (so wall times vary; CPU seconds and cell-steps per second are
the steadier figures). Every run used 2 threads.

## Licences and availability (checked, with where)

| Fact | Source |
|---|---|
| openEMS (the solver) is GPL version 3 or later | `openEMS/COPYING` in the source tree is the GPLv3 text; the header of `openEMS/openems.cpp` says "either version 3 of the License, or (at your option) any later version"; `openEMS/README.md` says "License: GPLv3" |
| CSXCAD (the geometry library every model is built with) is LGPL version 3 or later | `CSXCAD/COPYING` is the LGPLv3 text; header of `CSXCAD/src/ContinuousStructure.cpp` |
| fparser (expression parser both depend on) is LGPL version 3 | header of `fparser/fparser.hh` |
| AppCSXCAD (the 3D viewer) is GPLv3; QCSXCAD (its Qt widgets) LGPLv3; hyp2mat (HyperLynx import) GPLv3 | each directory's `COPYING` |
| FYSA itself is AGPL-3.0-or-later | `pyproject.toml` |
| The GPLv3 has a clause for combining with AGPLv3 work | GPLv3 section 13, "Use with the GNU Affero General Public License" |
| There is a ready-made Windows build: a ZIP described as "Windows 64-bit binary package for openEMS v0.37.0 (MSVC build)" holding the openEMS binary, CSXCAD, AppCSXCAD, Octave/Matlab scripts and Python wheels | The v0.37.0 release on https://github.com/thliebig/openEMS-Project/releases (read 27 Dec 2026 from a copy of the page stored 23 Oct 2026; the asset file names did not load, so they are not quoted) |
| The Python wheels in that ZIP are for CPython 3.13 and 3.14 | The same release text ("cp313/cp314"). FYSA is pinned to Python 3.12 (`requires-python = ">=3.12,<3.13"` in `pyproject.toml`), so those wheels would not load in FYSA's interpreter as they are |
| The project warns about its Windows build: "we've observed pathological performance degradations in certain situations due to MSVC-related behaviors" and calls the package "a quick start" | `doc-src/install/package.rst` in the source tree |
| `pip install openEMS` does not install the solver | `doc-src/llms.txt`: "installs an empty placeholder"; `pip index versions openEMS` here lists only 0.0.0 |
| Ubuntu 24.04 has no openEMS package in the lists this machine had | `apt-cache policy openems`: no candidate |

Source versions used: openEMS-Project at commit 22f9a39, openEMS 82ca365,
CSXCAD ce729a6 (all dated 26 Dec 2026; the build calls itself 0.37.0 plus 137
commits). This is the development head, not the 0.37.0 release. The default
engine was used ("compressed SSE + multi-threading" in its log); the
development head also announces GPU and new CPU engines in its changelog,
which were not tried.

Not checked: whether the licences suit FYSA's distribution (a legal
question), the Windows package itself (no Windows machine here), macOS.

## Installing

What it took on this machine, in order:

1. `apt-get install` of the build dependencies (HDF5, CGAL, TinyXML, Boost,
   VTK development packages, Cython, a compiler): 338 packages, 233 MB
   download, 1.26 GB on disk. Most of that is VTK, which CSXCAD needs even
   without the viewer.
2. `git clone --recursive` of openEMS-Project, then one CMake build of
   fparser, CSXCAD and openEMS with `-DBUILD_APPCSXCAD=NO` (no viewer):
   1 min 45 s with `make -j2`. Installed size 18 MB.
3. `scripts/build_python.sh` for the Python bindings, into a virtual
   environment: it worked, but pulled a newer numpy into the environment,
   which broke the system h5py it was sharing ("numpy.dtype size changed").
   Installing h5py into the same environment fixed it. Environment size
   168 MB.

Nothing needed patching; the numpy / h5py clash was the only snag. The
viewer (AppCSXCAD) was not built, so no model was ever looked at: every
geometry error had to be found from the results.

## Building the models

`scripts/crosscheck_3d_openems.py` is about 280 lines for seven structures,
of which about 110 (the `build` function) describe geometry, mesh and ports. openEMS has no board
importer in the Python path used here (hyp2mat, for HyperLynx files, is a
separate Octave-side tool and was not tried); everything is boxes,
cylinders and polygons placed by coordinates.

**Easy:**

- Materials, copper sheets, cylinders for barrels, polygons for pads.
- The microstrip port (`AddMSLPort`): it draws the trace, excites it, and
  afterwards returns incident and reflected waves and the line's own
  impedance and phase constant, so the S-parameters and a check of the
  line come from the same run.
- Absorbing boundaries (`PML_8` on all six sides) worked with the board,
  planes and traces running straight into them.
- A cut-out in a plane: there is no boolean subtraction, but a sheet of
  dielectric with a higher priority than the copper cuts the hole. It
  worked first time. We confirmed it only from the result (a via through
  uncut planes would be shorted; S21 is near 1 at low frequency).

**Hard, or needing care by hand:**

- **The mesh is written by hand, line by line.** FDTD needs a grid line at
  every copper edge that matters, and the usual rule puts a sheet's edge a
  third of a cell inside a cell. The first slot model put those extra
  lines on top of a uniform grid, which made sliver cells: its time step at
  the coarse mesh was 56 fs (from the console log of that run, which was
  discarded), and is 94 fs now, so that run cost 1.7 times the steps for
  nothing. The fix (drop any grid line closer than half a cell to a special
  line) is ten lines of our own code. An embedded solver would need an
  automatic mesher that knows these rules; openEMS supplies only
  `SmoothMeshLines`, which fills the gaps between lines you give it.
- **Thin dielectrics set the cost.** The 0.2 mm prepreg was given 3, 4 and
  6 cells (67, 50 and 33 um); 3 were already enough for the plain line's
  impedance to be within 0.2 % (table below), but the via figures still
  moved by 3 % between meshes. The time step follows the smallest cell (50
  to 114 fs here) for the whole model, and a run needed 11 000 to 37 000
  steps. A board with 75 um prepregs would need cells about 2.5 times
  smaller. Our own estimate, not a measurement: with the cell and the time
  step both scaling, that is up to 2.5^4 = 40 times the work if the fine
  cells fill the model, less as far as the graded mesh keeps them local.
- **Round barrels are staircased.** A 0.3 mm barrel is 4.5 to 9 cells
  across at these meshes. The results moved little between meshes
  (cross-check, convergence table), but nothing in openEMS reports this
  error; it has to be found by re-running.
- **Reference planes snap to the mesh.** The port measures at the grid
  line nearest the position asked for. In our first runs (discarded) the
  plain line's delay came out 1.6 % high at the coarse mesh and 1.7 % low at
  the medium one for that reason. A grid line has to be put at each
  reference plane by hand; the run records now store where the port
  measured (`reference_planes_mm`).
- **Lossless structures ring.** The via with no ground via needed 2.1 ns
  of simulated time (36 938 steps at the fine mesh) for the energy to fall
  50 dB, against 1.5 ns (26 134 steps) with ground vias. The slot and split
  were stopped at 40 dB down, after 1.3 to 1.5 ns, to stay inside the time
  box; how long 50 dB would take was not measured. Real losses would
  shorten this; we ran lossless.
- **S-parameters are normalised to the line as meshed**, not to 50 ohm,
  unless a reference is forced; we wrote the Touchstone files ourselves
  (ten lines). One run gives one column of the S-matrix; a general N-port
  needs N runs.
- **No picture.** Without the viewer there is no check that the model is
  the one intended.

## Run times and mesh sizes

| Structure | Mesh | Cell (um) | Mesh lines x, y, z | Cells | Time step (fs) | Steps | Simulated (ns) | Speed (Mcells/s) | Wall (s) | CPU (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| line | coarse | 67 | 135 x 81 x 42 | 439520 | 114.3 | 11310 | 1.29 | 136 | 39 | 77 |
| line | medium | 50 | 153 x 99 x 49 | 715008 | 85.6 | 15648 | 1.34 | 107 | 109 | 217 |
| line | fine | 33 | 185 x 131 x 60 | 1411280 | 57.0 | 24601 | 1.40 | 113 | 318 | 634 |
| via_through | coarse | 67 | 135 x 81 x 42 | 439520 | 114.3 | 12035 | 1.37 | 134 | 42 | 83 |
| via_through | medium | 50 | 153 x 99 x 49 | 715008 | 85.6 | 16320 | 1.40 | 122 | 100 | 200 |
| via_through | fine | 33 | 185 x 131 x 60 | 1411280 | 57.0 | 26134 | 1.49 | 122 | 313 | 624 |
| via_through_noreturn | coarse | 67 | 135 x 81 x 42 | 439520 | 114.3 | 19224 | 2.20 | 103 | 86 | 171 |
| via_through_noreturn | medium | 50 | 153 x 99 x 49 | 715008 | 85.6 | 25248 | 2.16 | 116 | 163 | 325 |
| via_through_noreturn | fine | 33 | 185 x 131 x 60 | 1411280 | 57.0 | 36938 | 2.11 | 121 | 446 | 890 |
| via_stub | coarse | 67 | 135 x 81 x 42 | 439520 | 114.3 | 11020 | 1.26 | 104 | 50 | 98 |
| via_stub | medium | 50 | 153 x 99 x 49 | 715008 | 85.6 | 15456 | 1.32 | 107 | 109 | 216 |
| via_stub | fine | 33 | 185 x 131 x 60 | 1411280 | 57.0 | 24236 | 1.38 | 130 | 274 | 546 |
| via_stub_nopad | medium | 50 | 153 x 99 x 49 | 715008 | 85.6 | 15072 | 1.29 | 108 | 104 | 207 |
| slot | coarse | 67 | 137 x 109 x 42 | 602208 | 94.0 | 14168 | 1.33 | 114 | 79 | 157 |
| slot | medium | 50 | 155 x 131 x 49 | 960960 | 75.4 | 17655 | 1.33 | 103 | 172 | 342 |
| slot | fine | 33 | 187 x 167 x 60 | 1821684 | 50.3 | 25010 | 1.26 | 124 | 381 | 758 |
| split | coarse | 67 | 137 x 97 x 42 | 535296 | 94.0 | 15400 | 1.45 | 105 | 83 | 164 |
| split | medium | 50 | 155 x 115 x 49 | 842688 | 75.4 | 19800 | 1.49 | 116 | 150 | 298 |
| split | fine | 33 | 187 x 147 x 60 | 1602204 | 50.3 | 28372 | 1.43 | 145 | 325 | 648 |

Reading it:

- The engine's speed was 103 to 145 million cell-steps per second on 2 threads
  (lower figures are from when other jobs were busy).
- At the mesh the cross-check quotes (fine, 33 um cells), a via or the
  plain line took 546 to 890 CPU seconds (274 to 446 s wall) and the slot
  758 CPU seconds. All runs stayed inside the 15 CPU-minute box set
  for the trial; a 25 um mesh was prepared (`finest`) but not run because
  it would not have.
- The model is a 24 mm by 10 to 14 mm piece of a 1.4 mm board with one via.
  Cost grows with volume, so a whole net with several vias, or a region
  with a connector, is a different order of run time on this class of
  machine.
- FYSA's own model of the same structures takes well under a second each.

## Checks made on openEMS itself

- **A plain 50 ohm microstrip** (0.4 mm on 0.2 mm, Dk 4.2, no thickness),
  against FYSA's 2D solve and Hammerstad and Jensen's formulas:

  FYSA 2D (2 um copper): Z0 49.43 ohm, effective Dk 3.194, 5.962 ps/mm. Hammerstad-Jensen, zero thickness: Z0 49.71 ohm, effective Dk 3.207, 5.974 ps/mm.

  | Mesh | Cell (um) | Cells | Wall (s) | Z0 2.4 GHz | Z0 20.8 GHz | eff. Dk 2.4 GHz | eff. Dk 20.8 GHz | Delay (ps/mm, to 5 GHz) | Z0 vs FYSA | Delay vs FYSA | worst S11 to 20 GHz (dB) |
  |---|---|---|---|---|---|---|---|---|---|---|---|
  | coarse | 67 | 439520 | 39 | 49.34 | 50.16 | 3.213 | 3.253 | 5.977 | -0.2 % | +0.3 % | -48 |
  | medium | 50 | 715008 | 109 | 49.47 | 50.29 | 3.212 | 3.252 | 5.978 | +0.1 % | +0.3 % | -47 |
  | fine | 33 | 1411280 | 318 | 49.55 | 50.38 | 3.210 | 3.251 | 5.978 | +0.2 % | +0.3 % | -47 |

  The impedance at low frequency is within 0.2 % of FYSA's 2D solve and
  the delay within 0.3 % at every mesh, and the line's own reflection is
  below -47 dB to 20 GHz. The impedance openEMS reports rises by about
  0.8 ohm from 2 to 21 GHz and its effective Dk by 1.3 %. FYSA's dispersion
  model, added since, gives the same rise in effective Dk to 0.5 %
  (`tests/test_dispersion.py`).
- **Mesh convergence** on the via, the stub and the slot: three meshes
  (67, 50 and 33 um). The figures are in the cross-check; the via's delay
  moved by 3 % and the stub's null by 3 % between the
  coarsest and the finest.
- **Power balance.** On the plain line |S11|^2 + |S21|^2 is within
  0.3 % of 1 to 20 GHz. On the via and slot structures it falls short
  of 1 by up to tens of percent: that power leaves between the planes and
  through the slot into the absorbing boundaries. It is a property of
  the structure in an endless board, not a solver error, but it means these
  S-parameters are for that setting only.
- **Not checked:** openEMS against a measurement or against another 3D
  solver; lossy conductors and dielectrics (thin lossy sheets need a
  separate model in FDTD); thick copper; anything above 30 GHz.

## What this means for sizing an embedded solver

Facts only:

- Per structure of this size: 1 to 15 CPU-minutes on a 4-core machine
  at an accuracy of roughly 1 % on a line and a few percent on a via
  (cross-check, convergence).
- The work that had to be done by hand here, and that an embedded solver
  would have to do automatically, is: cutting the region of the board to
  solve, meshing it by the edge rules above with thin layers resolved,
  placing ports with a stretch of uniform line each, choosing the stop
  criterion, de-embedding the port lines, and checking convergence by a
  second mesh. None of it is provided by openEMS for a PCB.
- openEMS can also be run as a separate program on an XML model file (its
  own usage line is `openEMS <FDTD_XML_FILE> [<options>...]`). The Python
  bindings used here run the engine inside the Python process instead; the
  separate-program route was not tried. What either route means for FYSA's
  licence is for the owner to decide.
