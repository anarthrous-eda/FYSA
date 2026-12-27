# Allegro `.brd` stack-up records: format notes

How FYSA reads the layer stack-up (cross-section) out of a Cadence Allegro
`.brd`: where the records are, their byte layout, and how far each field is
proven. Written so the reader can move into
[allegro-brd-decoder](https://github.com/anarthrous-eda/allegro-brd-decoder),
whose 0.1.0 README says the stack-up is not decoded. The code is
`fysa/importers/allegro/stackup.py`; the numbers below come from
`scripts/check_allegro_stackup.py`.

Not affiliated with or endorsed by Cadence. Allegro is a trademark of Cadence
Design Systems. Nothing here comes from Cadence documentation or software: the
layouts were worked out from board files.

## Summary

| Allegro format | Where | Encoding | Proven by |
| --- | --- | --- | --- |
| 16.6 | one block `0x21`, subtype `0x0518`, per layer (168-byte payload) | text in fixed fields | Cadence's own report of one board, 11 layers; 6 more public boards and 1 private board read plausibly |
| 17.2 | items of the `0x36` table with code `0x10` (108 bytes each) | Allegro doubles, metres | Cadence's own report of one board, 23 layers; 3 more public boards read plausibly |
| 17.4, 17.5 | as 17.2 | as 17.2 | plausibility only (4 boards of 17.4, 1 of 17.5) |
| 16.0 to 16.5 | not known | not known | no sample. FYSA tries the 16.6 layout and marks the result unchecked |
| 18.0 and later | not looked at | | the decoder refuses these files |

"Cadence's own report" is the ASCII file Cadence's `extracta` tool writes, with
a `LAYER_SORT ... LAYER_THICKNESS` table. KiCad's test data has one for two of
its public boards, and that is the only independent reference used.

What is **not** established: Df (the report has no Df column, so the field is
identified by its values only), any thickness unit other than metres and
`MIL` in a 16.x file, the layout before 16.6, and the meaning of the fields
listed as unknown below.

## Sources

- **Block framing only** (which bytes are a block's type, size and key; how a
  `0x36` table's header and item size depend on the version): the decoder's
  `blocks.py` (`_read_x21`, `_read_x36`, `_x36_item_size`), which follows
  KiCad's `pcbnew/pcb_io/allegro/convert/allegro_pcb_structs.h`
  (`BLK_0x21_BLOB`, `BLK_0x36_DEF_TABLE`) and `allegro_parser.cpp`, GPL-3.0-or-later,
  Copyright Quilter and The KiCad Developers. KiCad's header describes `0x21`
  as "layer stackup definitions, material properties, and design rule tables"
  with an uninterpreted payload, and the `0x36` substruct `X10` as 108 unknown
  bytes. KiCad's importer (read at mirror commit `5f4d909`, 2026-12-27) does
  not build a stack-up from either.
- **The "Allegro double"** (two little-endian 32-bit words, high word first):
  the decoder's `_allegro_double`, used there for arc centres.
- **Every field inside the records**: FYSA's own work, from the sample boards
  and the two `extracta` reports. No other public project that decodes these
  records was found (OpenAllegroParser, Werni2A, reads `.pad` files, not
  boards; the `brd_parser` project is not on a host this work could reach, so
  it was not consulted).
- **Sample boards**: KiCad's `qa/data/pcbnew/plugins/allegro/boards` (the set
  the decoder's `scripts/fetch_test_boards.py` downloads) and one private
  board. None is in this repository.

## Allegro 16.6: block `0x21`, subtype `0x0518`

A `0x21` block is, as the decoder reads it: type byte `0x21`, one byte, a
16-bit subtype, a 32-bit size (the whole block), a 32-bit key, then
`size - 12` bytes of payload. A board has many `0x21` blocks of other
subtypes. Each cross-section layer, the two air surfaces included, is one
block with subtype `0x0518` and a 168-byte payload. The blocks are not in
stack order and are not next to each other in the file.

Offsets are from the start of the payload (add 12 for the block). Text
fields are NUL-terminated; the bytes after the NUL are whatever an earlier,
longer value left there and must be ignored.

| Offset | Size | Field | How far proven |
| --- | --- | --- | --- |
| `0x00` | u8 | ETCH subclass index of a copper layer (0 = top); `0xFD` otherwise | matches the copper layer order on all 8 boards |
| `0x01` | u8 | 0 in every sample | unknown |
| `0x02` | u8 | 1 on a copper layer, else 0 | observed; not used |
| `0x03` | u8 | 1 on a `PLANE` layer, else 0 | observed; not used |
| `0x04` | u32 | position in the stack: 0 is the surface above the top, counting down | sorted by it, the rows match the report's `LAYER_SORT` order |
| `0x08` | text[20] | material name | equals `LAYER_MATERIAL` |
| `0x1C` | text[20] | thickness: a bare number in **metres**, or a number and `MIL` | equals `LAYER_THICKNESS` in both forms (see below) |
| `0x30` | text[20] | thermal conductivity, e.g. `0 w/cm-degC` | named by its unit only; the report's column is empty |
| `0x44` | text[20] | electrical conductivity: bare number in S/m, or `mho/cm` | `595900 mho/cm` equals `LAYER_ELECTRICAL_CONDUCTIVITY`; the bare form (`5.959e+007`) is the same value in S/m |
| `0x58` | text[20] | Dk | equals `LAYER_DIELECTRIC_CONSTANT` (4.5 on all 11 layers of the one report; the surfaces' 1 agrees too, by eye) |
| `0x6C` | text[11] | `CONDUCTOR`, `PLANE`, `DIELECTRIC` or `SURFACE` | agrees with `LAYER_CONDUCTOR` and with the byte at `0x00` |
| `0x77` | u8 | 0, 2 or 0x11 in the samples | unknown |
| `0x78` | u32, u32 | two numbers, the first 2 more than the second, or both 0 | unknown |
| `0x80` | text[20] | Df | by value only: 0.035 on FR-4, 0.002 on layers named `MEG6_...`, 0 on air |
| `0x94` | 20 bytes | zero in every sample | unknown |

The thickness field has two forms in the same file. In the board with a
report, three records hold `1.2 MIL` / `8 MIL` and eight hold `3.048e-005` /
`0.0002032`; the report gives 1.2 mil and 8 mil for them, so a bare number is
in metres whatever the board's own units are (a board in millimetres also
stores `1.250000000000e-003` for a 1.25 mm core). The conductivity field
behaves the same way (`595900 mho/cm` or `5.959000000000e+007`), which is the
second reason to read a bare number as SI. No other unit suffix appears in
any sample, so FYSA refuses a thickness with any other suffix rather than
guess its spelling.

A `SURFACE` record's thickness is not always 0 (one board has
`1.574800000000e-003` on the top surface); surfaces are not part of the
board and are dropped.

## Allegro 17.2, 17.4, 17.5: block `0x36`, code `0x10`

A `0x36` block is a table: type byte, one byte, a 16-bit code, key, next,
one more word from 17.2, the item capacity, the number of items in use, two
words, one more word from 17.4, then `capacity` fixed-size items. The table
with code `0x10` has 108-byte items (the decoder's `_x36_item_size`) and
there is exactly one in each sample, with capacity 150. Its first `in use`
items are the cross-section layers in stack order, the two air surfaces
included. The decoder steps over the items without keeping them, so FYSA
reads them from the file bytes at the block's offset.

Offsets are from the start of an item. A "double" is an Allegro double.

| Offset | Size | Field | How far proven |
| --- | --- | --- | --- |
| `0x00` | u32 | a key, rising by a fixed step from item to item | observed; not used |
| `0x04` | u8 | ETCH subclass index of a copper layer; `0xFF` otherwise | matches the copper layer order on all 9 boards |
| `0x05` | u8 | kind: 0 surface, 1 conductor, 2 dielectric, 3 plane | agrees with `LAYER_CONDUCTOR`; kind 3 sits on the report's `EMBEDDED_PLANE` layers, by eye |
| `0x06` | u16 | position in the stack, 0 first | equals the item's index and `LAYER_SORT` |
| `0x08` | u32 | the same position | equal to `0x06` in every sample |
| `0x0C` | u32 | 1 in every sample | unknown |
| `0x10` | u32 | 90000 on copper, 0 otherwise | unknown (a guess: an etch angle of 90 degrees in thousandths) |
| `0x14` | u32 | 0, 1 (planes) or 2 on copper | unknown |
| `0x18` | u32 | 0 surface, 1 conductor, 2 dielectric, 3 plane | repeats the kind; not used |
| `0x20`, `0x24` | u32, u32 | on copper, two lengths in the board's units (e.g. 4720 and 5000 at 1000 per mil) | unknown (a guess: default line width and spacing) |
| `0x28` | u32 | string-table id of the material name | equals `LAYER_MATERIAL` |
| `0x3C` | double | thickness in **metres** | equals `LAYER_THICKNESS` on 23 layers |
| `0x44`, `0x4C` | double, double | 0 in every sample | unknown |
| `0x54` | double | Dk | equals `LAYER_DIELECTRIC_CONSTANT` on 23 layers (values 1 and 4.5) |
| `0x5C` | double | Df | by value only: 0.035 on FR-4, 0.019 on `TU-768`, 0.022 on `SOLDERMASK` |
| `0x64` | double | electrical conductivity in S/m | `5.959e7` against the report's `595900 mho/cm` |

From 17.2 the cross-section can hold dielectric layers outside the outer
copper (kind 2, like any dielectric). One sample names them `SOLDERMASK`,
another leaves the material as `FR-4`. The record has no separate kind for a
mask, so FYSA takes any dielectric above the top copper or below the bottom
copper as solder mask. That is an inference from position, not something the
file says.

## What the samples give

`uv run python scripts/check_allegro_stackup.py --public DIR` over KiCad's
public boards (16 readable by the decoder; 3 are refused as 13.x, 18.1 and
19.0 files), and the same script on the private board:

| Board | Format | Copper layers | Layers | Total (mm) | Reference |
| --- | --- | --- | --- | --- | --- |
| CutiePi_V2_3 | 16.6 | 6 | 11 | 1.1989 | `extracta`: 11 layers, 0 mismatches, 0.000 nm; 47.200000 mil against 47.200000 |
| BeagleBone-AI | 17.2 | 12 | 23 | 1.5724 | `extracta`: 23 layers, 0 mismatches, 0.406 nm; 61.905906 mil against 61.906000 |
| ProiectBoard | 16.6 | 2 | 3 | 1.5225 | none |
| MIPI_Camera_Sub (issue25654) | 16.6 | 4 | 7 | 1.6005 | none |
| VCU118_REV2-0 | 16.6 | 22 | 43 | 2.8230 | none |
| TRS80_POWER, mainBoard, mainBoard2 | 16.6 | 2 | 3 | 0.2642 | none (new-board values) |
| private board | 16.6 | 14 | 27 | 1.8384 | none |
| BeagleBone_Black_RevC | 17.2 | 6 | 11 | 1.5748 | none |
| EVK_BaseBoard | 17.2 | 8 | 17 | 1.6050 | none |
| EVK_SOM | 17.2 | 8 | 15 | 1.1836 | none |
| led_youtube | 17.4 | 2 | 3 | 1.6610 | none |
| OpenBreath_encoder, copper_text, rects | 17.4 | 2 | 3 | 0.2642 | none (new-board values) |
| ABX00162_UNOQ | 17.5 | 8 | 17 | 0.9962 | none |

The two comparisons cover every layer's thickness, material, Dk, conductor
flag and copper layer name. The report rounds a thickness to 0.001 um before
printing it in mils, which is the whole of the 0.406 nm; the board totals
differ in the seventh digit for the same reason. The 16.6 reference board
never had its stack-up filled in (every layer is 1.2 mil or 8 mil), so it
proves where the fields are and both text forms of the thickness, on two
distinct values, and not much more. The 17.2 reference board has five distinct
thicknesses.

"None" means what it says: the stack is physically plausible (copper 0.55 to
2.4 mil, a symmetric or near-symmetric build, a total near a usual board
thickness) and the copper layers line up with the board's, but nothing
independent confirms the numbers. For the private board in particular the
vendor's published stack-up was not reachable from where this work was done,
so its decode is checked for internal consistency only.

## Checks FYSA makes before trusting a decode

All structural, in `_checked`:

- the positions are 0, 1, 2 ... with none missing or repeated;
- the first and last layers are surfaces and no other layer is;
- the copper layers' subclass indices are 0, 1, 2 ... in stack order and as
  many as the board model has copper layers;
- every copper layer is 0.002 to 0.6 mm thick, every dielectric at most
  10 mm, the whole at most 20 mm, and two neighbouring copper layers have
  some dielectric between them. These limits are FYSA's own, chosen only to
  tell a real stack from a misread one; they are not from a standard;
- a Dk outside 1 to 30 or a Df outside 0 to 0.5 (FYSA's own limits) is
  treated as not stored.

If any fails, the importer uses its default stack-up and says why.

A decode that passes can still carry a caution, which the Checklist shows
(`stackup-check`). These are rules of thumb of FYSA's own:

- the format version is not 16.6 or 17.2;
- every dielectric is 8 mil and every copper layer 1.2 mil. Seven of the
  sample boards have exactly this, among them KiCad's minimal test boards, so
  it is taken to be what a new Allegro board starts with;
- two or more dielectric materials with different names share one Dk and one
  Df (seen on the private board: two laminate names, both Dk 4.3 and Df
  0.035).

## Open questions for the decoder

- Is `0x0518` the subtype in 16.0 to 16.5 too? No sample.
- The spelling of other unit suffixes in a 16.x thickness field (a board
  whose cross-section was typed in millimetres or microns).
- Whether a deleted layer leaves a stale `0x0518` block behind. The
  numbering check would refuse such a file.
- The unknown fields above, the thermal conductivity in 17.x, and where
  17.x keeps a layer's "shield" and negative-artwork flags.
- 18.0 and later (the `X10` item grows by a word there, per KiCad).
