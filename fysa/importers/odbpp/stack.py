"""The physical stack of an ODB++ job: thicknesses and materials.

Where a job carries them (section names are those of the ODB++ Design
Format Specification, Release 8.1 Update 4):

* the order of the layers and which are copper, dielectric and solder mask:
  ``matrix/matrix`` ("matrix/matrix (Matrix)");
* each layer's ``attrlist`` ("<layer_name>/attrlist", with the attributes of
  Appendix B): ``.layer_dielectric`` (thickness of a dielectric or solder
  mask layer, in inch or mm by the file's UNITS), ``.copper_weight`` (oz/ft2
  under UNITS=INCH, micrometres under UNITS=MM: "How Measurements Are
  Stored"), ``.dielectric_constant`` and ``.loss_tangent``;
* ``matrix/stackup.xml`` ("matrix/stackup.xml (Stackup)", new in 8.1): each
  layer's material with its ``Default_Thickness`` and its
  ``DielectricConstant_Dk`` / ``LossTangent_Df``. Where both give a value the
  attrlist's is used and stackup.xml fills what the attrlist lacks. That
  order is FYSA's choice: the specification does not rank the two for
  thickness. A material's values at several frequencies are not told
  apart: the first ``Property`` is read.

A value of 0 is "not set" (it is the attributes' default), so a job written
without a stack-up has none. Such layers get FYSA's default thickness, as an
Allegro board's do, and :func:`default_thickness_plies` names them for the
checklist (fysa.readiness).

Not used: ``.board_thickness``. The specification gives it in mils or
microns; the two jobs from Valor NPI this reader was run on hold it in inch,
so its unit cannot be told from the file.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass

from fysa.importers.altium.extract import (
    STACK_PLY_COPPER,
    STACK_PLY_DIELECTRIC,
    STACK_PLY_SOLDERMASK,
    RawStackPly,
    RawStackupLayer,
)
from fysa.importers.odbpp.parse import INCH_MM, parse_structured, units_scale
from fysa.limits import MB
from fysa.stackup import OZ_MM

# FYSA's default stack-up, as the Allegro importer's: 1 oz copper, 1.6 mm board.
# FYSA's own defaults, not from the ODB++ specification.
DEFAULT_COPPER_MM: float = 0.035
DEFAULT_BOARD_THICKNESS_MM: float = 1.6

#: The start of the load note that lists the plies whose thickness is FYSA's
#: default (the job gave none). :func:`default_thickness_plies` reads it back.
THICKNESS_NOTE = "ODB++: no thickness in the job for "

COPPER_TYPES = frozenset({"SIGNAL", "POWER_GROUND", "MIXED"})

_XML_UNITS = {"MM": 1.0, "MICRON": 0.001, "INCH": INCH_MM, "MIL": INCH_MM / 1000.0}
_MAX_XML_BYTES = 64 * MB          # FYSA's own cap


@dataclass(slots=True)
class MatrixLayer:
    """One LAYER of ``matrix/matrix``. ``name`` is lower-case (the folder's
    name); ``label`` is the name as the matrix writes it."""
    row: int
    name: str
    label: str
    context: str
    type: str
    positive: bool
    add_type: str
    start: str
    end: str
    dielectric_type: str


def default_thickness_plies(extract) -> tuple[str, ...]:
    """Names of the plies of an ODB++ import whose thickness is FYSA's
    default because the job stored none."""
    for note in getattr(extract, "load_notes", ()) or ():
        if note.startswith(THICKNESS_NOTE):
            names = note[len(THICKNESS_NOTE):].partition(":")[0]
            return tuple(n.strip() for n in names.split(",") if n.strip())
    return ()


def _positive(text: str | None) -> float | None:
    try:
        v = float(text) if text is not None else 0.0
    except ValueError:
        return None
    return v if 0.0 < v < 1e9 else None


def parse_stackup_xml(text: str) -> dict[str, tuple[float | None, float | None, float | None]]:
    """Layer name (lower case) -> ``(thickness in mm, Dk, Df)`` from a
    ``matrix/stackup.xml``; each value None when the file has none. Reads
    the design's section (``EdaData``), else the first supplier's. A file
    with a DOCTYPE is refused: its entities could grow without limit."""
    if len(text) > _MAX_XML_BYTES or "<!DOCTYPE" in text or "<!ENTITY" in text:
        return {}
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return {}

    def local(e) -> str:
        return e.tag.rpartition("}")[2]

    def kids(e, name):
        return [c for c in e if local(c) == name]

    default_unit = _XML_UNITS.get((root.get("DefaultUnits") or "MIL").upper(), _XML_UNITS["MIL"])
    section = next((c for c in root if local(c) == "EdaData"), None)
    if section is None:
        section = next((c for c in root if local(c) == "SupplierData"), None)
    if section is None:
        return {}
    materials: dict[tuple[str, str], tuple[float | None, dict[str, tuple], tuple]] = {}
    for specs in kids(section, "Specs"):
        for spec in kids(specs, "Spec"):
            for mat in kids(spec, "Material"):
                thickness = None
                for dt in kids(mat, "Default_Thickness"):
                    unit = _XML_UNITS.get((dt.get("Units") or "").upper(), default_unit)
                    v = _positive(dt.get("Thickness"))
                    thickness = v * unit if v is not None else None
                by_name: dict[str, tuple] = {}
                first: tuple = (None, None)
                for die in kids(mat, "Dielectric"):
                    for props in kids(die, "Properties"):
                        for prop in kids(props, "Property"):
                            pair = (_positive(prop.get("DielectricConstant_Dk")),
                                    _positive(prop.get("LossTangent_Df")))
                            by_name.setdefault(props.get("PropertyName") or "", pair)
                            if first == (None, None):
                                first = pair
                materials[(spec.get("SpecName") or "", mat.get("MaterialName") or "")] = (
                    thickness, by_name, first)
    out: dict[str, tuple[float | None, float | None, float | None]] = {}
    for stack in kids(section, "Stackup"):
        for group in kids(stack, "Group"):
            for layer in kids(group, "Layer"):
                name = (layer.get("LayerName") or "").lower()
                for ref in kids(layer, "SpecRef"):
                    for m in kids(ref, "Material"):
                        found = materials.get((ref.get("MaterialSpecName") or "",
                                               m.get("MaterialName") or ""))
                        if found is None or name in out:
                            continue
                        thickness, by_name, first = found
                        dk, df = by_name.get(m.get("PropertyName") or "\0", first)
                        out[name] = (thickness, dk, df)
    return out


def _layer_values(job, step: str, layer: MatrixLayer, default_mm: float,
                  xml: dict[str, tuple]) -> tuple[float | None, float | None, float | None]:
    """``(thickness mm, Dk, Df)`` of a layer: its attrlist, then stackup.xml."""
    text = job.text(f"steps/{step}/layers/{layer.name}/attrlist")
    fields = parse_structured(text)[0] if text else {}
    scale = units_scale(fields.get("units"), default_mm)
    thickness = None
    if layer.type in COPPER_TYPES:
        weight = _positive(fields.get(".copper_weight"))
        if weight is not None:
            # oz/ft2 under UNITS=INCH, micrometres under UNITS=MM.
            thickness = weight * OZ_MM if scale == INCH_MM else weight / 1000.0
    else:
        v = _positive(fields.get(".layer_dielectric"))
        thickness = v * scale if v is not None else None
    dk = _positive(fields.get(".dielectric_constant"))
    df = _positive(fields.get(".loss_tangent"))
    x_thickness, x_dk, x_df = xml.get(layer.name, (None, None, None))
    if layer.type in COPPER_TYPES:
        dk = df = None
    else:
        dk = dk if dk is not None else x_dk
        df = df if df is not None else x_df
        if dk is not None and dk < 1.0:
            dk = None
    return (thickness if thickness is not None else x_thickness), dk, df


def read_stack(job, step: str, board_rows: list[MatrixLayer], layer_ids: dict[str, int],
               default_mm: float) -> tuple[tuple[RawStackupLayer, ...], tuple[RawStackPly, ...],
                                           list[str]]:
    """``(per-copper-layer rows, plies, load notes)`` for the board layers
    *board_rows* (matrix order, top first). *layer_ids* maps a copper
    layer's name to its FYSA layer id."""
    xml_text = job.text("matrix/stackup.xml")
    xml = parse_stackup_xml(xml_text) if xml_text else {}
    notes: list[str] = []
    copper_at = [i for i, r in enumerate(board_rows) if r.type in COPPER_TYPES]
    first, last = copper_at[0], copper_at[-1]

    # (name, kind, thickness or None, dk, df, layer id)
    plies: list[list] = []
    used: set[str] = set()

    def unique(name: str) -> str:
        base, k = name, 2
        while name in used:
            name = f"{base} ({k})"
            k += 1
        used.add(name)
        return name

    def mask(row: MatrixLayer) -> None:
        thickness, dk, df = _layer_values(job, step, row, default_mm, xml)
        if thickness is None:
            notes.append(f"ODB++: the job gives no thickness for the solder mask {row.label}; "
                         "no solder mask is modelled on that side.")
            return
        plies.append([unique(row.label), STACK_PLY_SOLDERMASK, thickness, dk, df, 0])

    for row in reversed(board_rows[:first]):
        if row.type == "SOLDER_MASK":
            mask(row)
            break
    previous_copper = False
    gap = 0
    for row in board_rows[first:last + 1]:
        if row.type in COPPER_TYPES:
            if previous_copper:         # two copper layers with no dielectric row between
                gap += 1
                plies.append([unique(f"Dielectric {gap}"), STACK_PLY_DIELECTRIC, None, None,
                              None, 0])
            thickness, _dk, _df = _layer_values(job, step, row, default_mm, xml)
            if thickness is None:
                thickness = DEFAULT_COPPER_MM
                notes.append(f"ODB++: the job gives no copper weight for {row.label}; "
                             f"1 oz ({DEFAULT_COPPER_MM * 1000:g} um) is used.")
            plies.append([unique(row.label), STACK_PLY_COPPER, thickness, None, None,
                          layer_ids[row.name]])
            previous_copper = True
        elif row.type == "DIELECTRIC" or (row.type == "SOLDER_MASK"):
            # A solder mask row between copper layers is a coverlay inside a
            # rigid-flex stack: a dielectric there. One the job gives no
            # thickness for is left out, as other inner rows are.
            thickness, dk, df = _layer_values(job, step, row, default_mm, xml)
            if row.type != "DIELECTRIC" and thickness is None:
                continue
            gap += 1
            plies.append([unique(row.label), STACK_PLY_DIELECTRIC, thickness, dk, df, 0])
            previous_copper = False
    for row in board_rows[last + 1:]:
        if row.type == "SOLDER_MASK":
            mask(row)
            break

    # A gap whose plies all lack a thickness would otherwise have none: every
    # dielectric the job gives no thickness for gets the default.
    missing = [p for p in plies if p[1] == STACK_PLY_DIELECTRIC and p[2] is None]
    if missing:
        n = len(copper_at)
        copper = sum(p[2] for p in plies if p[1] == STACK_PLY_COPPER)
        default = max(0.0, DEFAULT_BOARD_THICKNESS_MM - copper) / max(1, n - 1)
        if default <= 0.0:
            default = DEFAULT_BOARD_THICKNESS_MM / max(1, n - 1)
        for p in missing:
            p[2] = default
        notes.insert(0, THICKNESS_NOTE + ", ".join(p[0] for p in missing)
                     + f": FYSA's default is used ({default:.4g} mm each, a "
                     f"{DEFAULT_BOARD_THICKNESS_MM:g} mm board evenly divided). Check it on "
                     "the Stackup tab.")

    raw_plies = tuple(RawStackPly(name=p[0], kind=p[1], thickness_mm=float(p[2]), dk=p[3],
                                  df=p[4], layer_id=p[5]) for p in plies)
    rows: list[RawStackupLayer] = []
    cu = [i for i, p in enumerate(raw_plies) if p.kind == STACK_PLY_COPPER]
    for k, i in enumerate(cu):
        p = raw_plies[i]
        below = raw_plies[i + 1:cu[k + 1]] if k + 1 < len(cu) else ()
        h = sum(q.thickness_mm for q in below)
        with_dk = [q for q in below if q.dk is not None]
        dk = (sum(q.thickness_mm * (q.dk or 0.0) for q in with_dk) / sum(q.thickness_mm for q in with_dk)
              if with_dk and len(with_dk) == len(below) and h > 0 else None)
        with_df = [q for q in below if q.df is not None]
        df = (sum(q.thickness_mm * (q.df or 0.0) for q in with_df) / sum(q.thickness_mm for q in with_df)
              if with_df and len(with_df) == len(below) and h > 0 else None)
        rows.append(RawStackupLayer(
            layer_id=p.layer_id, name=p.name, copper_thickness_mm=p.thickness_mm,
            dielectric_thickness_mm=h, next_layer_id=raw_plies[cu[k + 1]].layer_id
            if k + 1 < len(cu) else 0, is_plane=False, plane_net_name=None, mech_enabled=True,
            dielectric_dk=dk, dielectric_df=df))
    return tuple(rows), raw_plies, notes
