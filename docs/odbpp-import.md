# ODB++ import (`fysa/importers/odbpp`)

FYSA opens an ODB++ job: its unpacked folder, or the `.tgz`, `.tar.gz`,
`.tar` or `.zip` it was sent as. This page says what is read, what is not,
what the reader was written from and what it was tested on.

## What it was written from

- **ODB++ Design Format Specification, Release 8.1 Update 4** (Siemens,
  August 2024). The publisher's site (odbplusplus.com) could not be reached
  from the machine this was written on. The copy used is the one kept in the
  public repository `github.com/nam20485/OdbDesign`
  (`docs/reference/odbpp/odb_spec_user.pdf`, commit `e5c996f5`). The
  specification is not in this repository. Section names quoted in the
  code's comments are that document's.
- **KiCad's ODB++ exporter** (`pcbnew/pcb_io/odbpp/` of
  `github.com/KiCad/kicad-source-mirror`, commit `5f4d909e`, GPL), read to
  learn which attributes and files a current exporter writes
  (`.layer_dielectric`, `.copper_weight`, `.dielectric_constant`,
  `.loss_tangent`, `matrix/stackup.xml`, `.drill`, pad orientation `8
  <angle>`, `.no_pop`). No code was copied from it. **No job written by
  KiCad was available**, so none was tested.
- **`.Z` files**: the decoder for files stored with `compress` is FYSA's
  own, written from the LZW scheme of ncompress and checked against files
  made by ncompress 5.0 (see below).

No other parser's code was used.

## What is read

| From the job | Becomes |
|---|---|
| `matrix/matrix`: rows of context BOARD | The copper layers (types SIGNAL, POWER_GROUND, MIXED) in order, the dielectric and solder mask layers between them, the drill layers with their spans (`START_NAME`, `END_NAME`), back-drill layers (`ADD_TYPE=BACKDRILL`), the component layers, each layer's polarity |
| `steps/<step>/layers/<layer>/features` of a copper layer | Lines and arcs (tracks), pads, surfaces with their holes (pours). Units inch or mm by the file's `UNITS`, else the job's (`misc/info`) |
| Symbols | The standard symbols listed below, and user-defined symbols from `symbols/<name>/features` (which may use other symbols, eight deep) |
| Negative features on a positive layer | Cut out of the surfaces drawn before them on that layer |
| A negative layer (`POLARITY=NEGATIVE`) | Its copper is built: the board outline less the layer's features. Each piece takes the net of the plated holes standing in it |
| Drill layers | Vias, plated holes (through-hole pads) and unplated holes, told apart by the `.drill` attribute, else the layer's `tools` file, else the kind of subnet in `eda/data`. A slot (a line in a drill layer) becomes stamps along its length |
| Back-drill layers | The barrel of the hole at the same place is shortened |
| `steps/<step>/eda/data` | Net names, and the net of each feature through its `FID` records; which pad is which pin through the toeprint subnets; package names |
| `layers/comp_+_top`, `comp_+_bot` `/components` | Parts: reference, part name, package, side, rotation, `PRP` properties (so `Value` where the job has it), pins. `.no_pop` marks a part as not fitted |
| `steps/<step>/profile` | Board outline and cut-outs |
| Layer `attrlist`: `.layer_dielectric`, `.copper_weight`, `.dielectric_constant`, `.loss_tangent` | Thickness, Dk and Df of each ply |
| `matrix/stackup.xml` (8.1) | Fills in a layer's thickness, Dk and Df where its `attrlist` has none |
| Files stored as `<name>.Z` | Unpacked in memory |

Standard symbols drawn exactly (curves as polygons, 16 segments to the
quarter circle): `r`, `s`, `rect` (also rounded and chamfered, with a corner
list), `oval`, `di`, `oct`, `donut_r`, `donut_s`, `donut_sr`, `donut_rc`,
`donut_o`, `hex_l`, `hex_s`, `bfr`, `bfs`, `tri`, `oval_h`, `el`, `hole`.
Thermals (`thr`, `ths`, `s_ths`, `s_tho`, `s_thr`, `sr_ths`, `rc_ths`,
`rc_tho`, `o_ths`, `oblong_ths`) are drawn as their ring less straight
spoke bars. The shapes of `hex_l`, `hex_s`, `bfr`, `bfs`, `tri` and `oval_h`
were taken from the figures in the specification's "Standard Symbols".

### Stack-up, and what the Checklist flags

A job carries a stack-up only if the tool that wrote it put one in. FYSA
reads what is there, layer by layer, and fills the rest with defaults that
it names:

- A dielectric with no thickness gets FYSA's default: a 1.6 mm board less
  its copper, divided evenly over the gaps between copper layers. The
  Checklist shows **"Layer thicknesses not in the ODB++ job"** (high
  priority, the same item an Allegro board gets) listing those layers until
  each has a thickness typed on the *Stackup* tab. The 1.6 mm and the even
  split are FYSA's own default, not from a standard.
- A copper layer with no `.copper_weight` gets 0.035 mm (FYSA's own default)
  and a note on load.
- A solder mask layer with no thickness is left out, with a note on load.
- A dielectric with no Dk or Df is left blank; the existing Checklist items
  for Dk and Df cover it.
- `.copper_weight` is ounces per square foot under `UNITS=INCH` and
  micrometres under `UNITS=MM` (specification, "How Measurements Are
  Stored"). An ounce is taken as 0.0348 mm (`fysa.stackup.OZ_MM`).
- Where both a layer's `attrlist` and `stackup.xml` give a value, the
  `attrlist` is used. The specification does not rank them; this order is
  FYSA's choice.
- Several dielectric layers between two copper layers are kept as separate
  plies. Where FYSA needs one Dk for the gap it uses the thickness-weighted
  mean of the plies - FYSA's own estimate, not from a standard, and only
  when every ply in the gap has a Dk.

### A job from someone else

A job is a tree of files from outside, so:

- An archive is **never unpacked to disk**. The files FYSA reads are read
  from the archive into memory; every other member is skipped.
- A member whose path is absolute, has a drive letter or contains `..` is
  skipped. Links and devices in a tar are skipped. Links in a job's folder
  are not followed, and only the `matrix`, `misc`, `steps` and `symbols`
  folders are walked.
- Caps, all FYSA's own choice (the specification sets none): 512 MB for one
  file as stored and as unpacked, 4096 MB for a job, 500 000 members, 20
  million lines and 5 million surface points for one features file, 64 MB
  for `stackup.xml`. A zip's stated sizes are not trusted: each member is
  read up to the cap. Over a cap the job is refused with a message.
- `stackup.xml` with a `DOCTYPE` or an entity declaration is not read.
- More than 32 copper layers are refused (FYSA's layer numbering holds 32).

## What it leaves out

- **Solder mask openings, paste, silkscreen, documentation and rout
  layers.** Only copper, drill and component layers and the profile are
  read. The mask's thickness and Dk are read; where it is open is not.
- **Text and barcodes on copper** (`T` and `B` records). They are skipped
  with a note. They still count as features, so nets stay on the right
  features.
- **Net classes, differential-pair definitions, constraints, impedance
  requirements** (`stackup.xml`'s impedance sections, `.imp_line` and
  similar attributes). Pairs are found by net name as for other boards.
- **The `cadnet` netlist** (`steps/<step>/netlists`). Nets come from
  `eda/data` only; a job without `eda/data` opens with no nets.
- **Panels.** One step is read: the one named `pcb` if there is one, else
  the first step that repeats no other, else the first; a note on load
  names it. Step-and-repeat is not followed.
- **Variants, the bill of materials files, component heights and outlines,
  package pin shapes.** Parts have a position, side and rotation and no
  body.
- **Per-layer via pads.** A via has one pad diameter: that of its pad on
  the first copper layer where it has one. A through-hole pad keeps one size and shape per layer.
- **Square line ends.** A line drawn with a square symbol has round ends in
  FYSA (wrong by at most half its width at each end).
- **Negative lines, arcs and pads over tracks and pads.** A negative
  feature is cut only from surfaces drawn before it on the layer; tracks,
  arcs and pads under it are left whole. A note on load says which layers.
- **Thermal details.** Rounded spoke ends (`thr`) are drawn square, and the
  spokes of the rectangular and oblong thermals are straight bars of the
  stated width.
- **Solder stencil symbols** (`hplate`, `rhplate`, `fhplate`, `radhplate`,
  `dshape`, `cross`, `dogbone`, `dpack`) are drawn as their bounding
  rectangle; `moire` is not drawn. Neither belongs on copper.
- **A user-defined symbol's resize** is applied as a uniform grow of its
  outline.
- **Back-drill depth.** Only which copper layers lose the barrel is read.
  If the back-drill layer has no `.backdrill_penetrate_stop_layer`, the
  barrel is kept down to the inner end of the back-drill's span - at worst
  one layer of stub more than the board has, never a connection lost. That
  choice is FYSA's own; the specification does not settle it.
- **`.board_thickness`.** Not used: the specification gives it in mils or
  microns, both real jobs tested hold it in inch.
- **A material's Dk at several frequencies** in `stackup.xml`: the first
  entry is read.
- **The datum and origin** in `stephdr`: coordinates are used as written.
- **ODB++ versions other than 8.1.** Version 7 jobs use the same files for
  what FYSA reads and may well open, but none was tested; a note on load
  says so when the job states another version.
- **`.Z` files written with 9-bit codes** (`compress -b 9`) are refused:
  ncompress 5.0 cannot read its own output for that setting, so there was
  nothing to check against.
- There is **no schematic**, as for any board-only import.

## What it was tested on

All of it by `tests/test_import_odbpp.py`.

**Jobs written by hand.** The test file writes a small 4-layer job itself
(`write_job`), following the specification. **It is not the output of any
CAD tool.** It has a negative plane layer, a blind via, a back-drill, a
slot, a user-defined symbol, a surface with a hole and a negative pad over
it, parts on both sides, and a stack-up given partly by attributes, partly
by `stackup.xml` and partly not at all. The tests check every value against
the number written into the job, and that the same job gives the same board
written in mm and in inch, as a folder, a `.tgz`, a `.tar.gz`, a `.zip`, and
with its files stored as `.Z`. The record examples printed in the
specification ("P - Pad Records", "UNITS - Measurement Units", the feature
attribute table, the `eda/data` example) are parsed and checked too.

**Symbols against closed forms.** `test_standard_symbol_areas` compares the
area of 26 symbols with the area worked out by hand from their definition
(a circle as the 64-sided polygon it is drawn as; the one stencil symbol in
the list as its rectangle), to 1 part in 10^9.

**`.Z` decoding.** `tests/data/odbpp/lzw_b10.Z` and `lzw_b16.Z` were made
with ncompress 5.0 (`compress -b 10`, `compress -b 16`) from the 45 855
bytes that `_lzw_plain` in the test file rebuilds; the test checks that
FYSA's decoder returns exactly those bytes.

**Hostile archives.** Members with `../`, absolute paths and drive
letters, a symbolic link member, a link in a job folder, a zip member over
the cap, a cut-off archive, each cap, a `DOCTYPE` in
`stackup.xml`, a user symbol that uses itself, short and non-numeric
records.

**Two real jobs**, both ODB++ 8.1 saved by Valor NPI, from the public
repository `github.com/nam20485/OdbDesignTestData` (commit `b58ab882`,
folder `TEST_DATA`). That repository states no licence, so **the jobs are
not in this repository**; the two tests marked `private` run when
`ODBPP_TESTDATA` names a folder holding them and are skipped otherwise
(so they do not run in an ordinary test run):

| Job | Written by | What the test checks |
|---|---|---|
| `sample_design.tgz` | Valor NPI 11.4, from a PADS design, inch | 8 copper layers, 643 nets, 813 parts, 14 409 tracks, 32 arcs, 1 834 vias, 177 through-hole pads, 6 unplated holes, 2 838 pads bound to a part; every dielectric 0.254 mm with Dk 4.3 from the layers' attributes; **no copper of two different nets overlaps** in 1 443 layer-and-net shapes |
| `designodb_rigidflex.tgz` | Valor NPI 10.0, from an Xpedition design, inch | 10 copper layers, 676 nets, 692 parts, 44 633 tracks, 608 arcs, 9 389 vias with spans 1-2, 2-3, 3-8, 8-9 and 9-10 (blind and buried); 11 dielectric plies with thickness, Dk and Df from the layers' attributes; **35 overlaps between copper of different nets, all on the top layer** |

The "no overlap" check is the strongest one here: if features were given
the wrong net, the wrong place or the wrong size, nets would short. It does
not show that the numbers are what the CAD tool meant - there was no CAD
tool to compare against - only that the result is consistent with itself.

The 35 overlaps on the rigid-flex job are **not explained in full**. In a
one-off look (not kept as a test) most sat on pads drawn with a
user-defined symbol that has a tab reaching the neighbouring pad, which
looks deliberate in the design; the rest were not traced. Treat the top
layer of a job that uses such symbols with care.

### Not tested at all

- A job written by KiCad, Altium, Allegro, OrCAD, Zuken or any tool other
  than Valor NPI.
- A real job in mm, a real job with `.Z` files, a real `.zip`, a real job
  with a negative layer, a back-drill, a `stackup.xml`, or more than one
  step. These paths are covered by the hand-written job only.
- ODB++ version 7 and earlier.
- Windows. The reader uses nothing particular to an operating system, but
  the tests were run on Linux only.
- What the Simulation and impedance views make of an ODB++ board beyond
  opening it: the board model is the same one the other importers fill, and
  its own tests are not repeated for this importer.
