"""ODB++ job import (fysa.importers.odbpp).

Three kinds of test:

* jobs **written by hand here** (:func:`write_job`), following the ODB++
  Design Format Specification, Release 8.1 Update 4. They are not the output
  of any CAD tool. They check each mapping against values worked out by hand
  and shapes against closed-form areas;
* the ``.Z`` decoder against two files made by ncompress 5.0
  (``tests/data/odbpp/lzw_b10.Z``, ``lzw_b16.Z``; how they were made is in
  docs/odbpp-import.md);
* two **real jobs** saved by Valor NPI, when ``ODBPP_TESTDATA`` names the
  folder they are in (``sample_design.tgz`` and ``designodb_rigidflex.tgz``
  of github.com/nam20485/OdbDesignTestData, which carries no licence, so
  they are not shipped); skipped otherwise.
"""
from __future__ import annotations

import hashlib
import io
import math
import os
import shutil
import tarfile
import zipfile
from pathlib import Path

import pytest

from fysa.importers.altium.extract import NO_NET, extract_project
from fysa.importers.design_source import (
    ODBPP,
    TOOL_NAMES,
    design_source_files,
    is_design_path,
    kind_of_path,
)
from fysa.importers.odbpp import is_odbpp_path, odbpp_job_path
from fysa.importers.odbpp import job as odb_job
from fysa.importers.odbpp import parse as op
from fysa.importers.odbpp.extract import (
    arc_points,
    extract_odbpp_project,
    surface_polygons,
)
from fysa.importers.odbpp.job import OdbJob, OdbppError, unix_uncompress
from fysa.importers.odbpp.stack import default_thickness_plies, parse_stackup_xml
from fysa.importers.odbpp.symbols import CIRCLE_QUAD_SEGS, standard_symbol
from fysa.limits import TooLargeError

DATA = Path(__file__).parent / "data" / "odbpp"
MULTI = 74

# --- a job written by hand ------------------------------------------------------------


def write_job(root: Path, units: str = "MM", *, compress: bool = False, eda: bool = True,
              stop_layer: str | None = None, stackup_xml: bool = True,
              upper_matrix: bool = True, extra_layers: int = 0) -> Path:
    """Write a small 4-layer job below *root* and return its folder.

    Everything is given here in mm and written in *units*: coordinates in
    mm or inch, symbol sizes in microns or mils. The numbers in the tests
    below are these numbers."""
    job = root / "handjob"
    inch = units == "INCH"

    def c(v: float) -> str:                       # a coordinate
        return f"{v / 25.4:.10f}" if inch else f"{v:.7f}"

    def sym(template: str, *sizes_mm: float) -> str:
        return template.format(*(f"{(s / 0.0254 if inch else s * 1000):.9g}" for s in sizes_mm))

    def put(rel: str, text: str) -> None:
        path = job / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if compress and rel.endswith(("features", "eda/data")) and shutil.which("compress"):
            import subprocess
            path.with_name(path.name + ".Z").write_bytes(
                subprocess.run(["compress", "-c"], input=text.encode(), capture_output=True,
                               check=False).stdout)
        else:
            path.write_text(text)

    def name(n: str) -> str:
        return n.upper() if upper_matrix else n

    rows = [("comp_+_top", "COMPONENT", "POSITIVE", "", "", ""),
            ("smt", "SOLDER_MASK", "POSITIVE", "", "", ""),
            ("top", "SIGNAL", "POSITIVE", "", "", ""),
            ("d1", "DIELECTRIC", "POSITIVE", "", "", ""),
            ("in1", "POWER_GROUND", "NEGATIVE", "", "", ""),
            ("d2", "DIELECTRIC", "POSITIVE", "", "", ""),
            ("in2", "MIXED", "POSITIVE", "", "", ""),
            ("d3", "DIELECTRIC", "POSITIVE", "", "", "")]
    rows += [(f"x{k}", "SIGNAL", "POSITIVE", "", "", "") for k in range(extra_layers)]
    rows += [("bot", "SIGNAL", "POSITIVE", "", "", ""),
             ("smb", "SOLDER_MASK", "POSITIVE", "", "", ""),
             ("comp_+_bot", "COMPONENT", "POSITIVE", "", "", ""),
             ("drill", "DRILL", "POSITIVE", "", "", ""),
             ("d_1_3", "DRILL", "POSITIVE", "top", "in2", ""),
             ("bd_4_3", "DRILL", "POSITIVE", "in2", "bot", "BACKDRILL"),
             ("rout", "ROUT", "POSITIVE", "", "", "")]
    matrix = "STEP {\n    COL=1\n    NAME=" + name("pcb") + "\n}\n"
    for i, (n, typ, pol, start, end, add) in enumerate(rows):
        matrix += (f"LAYER {{\n    ROW={i + 1}\n    CONTEXT=BOARD\n    TYPE={typ}\n"
                   f"    NAME={name(n)}\n    POLARITY={pol}\n    START_NAME={name(start)}\n"
                   f"    END_NAME={name(end)}\n    OLD_NAME=\n    ADD_TYPE={add}\n    COLOR=0\n}}\n")
    matrix += ("LAYER {\n    ROW=40\n    CONTEXT=MISC\n    TYPE=DOCUMENT\n    NAME="
               + name("notes") + "\n    POLARITY=POSITIVE\n}\n")
    put("matrix/matrix", matrix)
    put("misc/info", f"UNITS={units}\nJOB_NAME=handjob\nODB_VERSION_MAJOR=8\n"
                     "ODB_VERSION_MINOR=1\nODB_SOURCE=written by hand for FYSA's tests\n")
    put("fonts/standard", "XSIZE 0.302\n")
    step = "steps/pcb"
    put(f"{step}/stephdr", f"UNITS={units}\nX_DATUM=0\nY_DATUM=0\nX_ORIGIN=0\nY_ORIGIN=0\n")

    # The outline: 20 x 10 mm with a round cut-out of radius 1 mm at (16, 8).
    put(f"{step}/profile", f"UNITS={units}\n#\nF 1\n#\nS P 0\n"
        f"OB {c(0)} {c(0)} I\nOS {c(0)} {c(10)}\nOS {c(20)} {c(10)}\nOS {c(20)} {c(0)}\n"
        f"OS {c(0)} {c(0)}\nOE\n"
        f"OB {c(17)} {c(8)} H\nOC {c(17)} {c(8)} {c(16)} {c(8)} N\nOE\nSE\n")

    def header(symbols: list[str], attrs: tuple[str, ...] = (), texts: tuple[str, ...] = ()) -> str:
        out = f"UNITS={units}\nID=5\n#\n#Feature symbol names\n#\n"
        out += "".join(f"${i} {s}\n" for i, s in enumerate(symbols))
        out += "".join(f"@{i} {a}\n" for i, a in enumerate(attrs))
        out += "".join(f"&{i} {t}\n" for i, t in enumerate(texts))
        return out + "#\n#Layer features\n#\n"

    # --- top ---
    top_syms = [sym("r{}", 0.2), sym("rect{}x{}", 1.0, 0.6), sym("r{}", 0.6),
                sym("oval{}x{}", 1.5, 0.8), sym("rect{}x{}xr{}", 1.0, 0.6, 0.15),
                sym("r{}", 1.6), sym("s{}", 1.6), "tee", sym("r{}", 1.0), sym("s{}", 0.3),
                "bogus_sym"]
    top = header(top_syms, (".smd", ".pad_usage"), ("x",))
    top += f"P {c(2)} {c(2)} 1 P 0 1;0,1=0;ID=10\n"                    # 0  U1.1 SIG1, turned 90
    top += f"P {c(2)} {c(4)} 4 P 0 8 90;0\n"                           # 1  U1.2 GND
    top += f"L {c(2)} {c(2)} {c(6)} {c(2)} 0 P 0;;ID=11\n"             # 2  SIG1 trace
    top += f"P {c(6)} {c(2)} 2 P 0 0\n"                                # 3  via A pad
    top += f"P {c(10)} {c(5)} 5 P 0 0\n"                               # 4  J1.1 VCC
    top += f"P {c(12.54)} {c(5)} 6 P 0 0\n"                            # 5  J1.2 GND
    top += (f"S P 0;;ID=12\n  OB {c(14)} {c(1)} I\n  OS {c(14)} {c(6)}\n  OS {c(19)} {c(6)}\n"
            f"  OS {c(19)} {c(1)}\n  OS {c(14)} {c(1)}\n  OE\n"
            f"  OB {c(15)} {c(2)} H\n  OS {c(16)} {c(2)}\n  OS {c(16)} {c(3)}\n"
            f"  OS {c(15)} {c(3)}\n  OS {c(15)} {c(2)}\n  OE\nSE\n")       # 6  GND pour
    top += f"P {c(17)} {c(4.5)} 8 N 0 0\n"                             # 7  negative disc
    top += f"A {c(3)} {c(7)} {c(5)} {c(7)} {c(4)} {c(7)} 0 P 0 Y\n"    # 8  SIG2 arc
    top += f"T {c(1)} {c(9)} standard P 8 0 {c(1)} {c(1)} 2.00000 'A;B' 1\n"   # 9  text
    top += f"P {c(8)} {c(8)} 7 P 0 0\n"                                # 10 user symbol
    top += f"P {c(4)} {c(9)} 3 P 0 8 30\n"                             # 11 oval, 30 deg clockwise
    top += f"L {c(12)} {c(8)} {c(14)} {c(8)} 9 P 0\n"                  # 12 square-symbol line
    top += f"P {c(1)} {c(1)} 10 P 0 0\n"                               # 13 unknown symbol
    top += f"P {c(9)} {c(8.5)} 2 P 0 0\n"                              # 14 via B pad
    put(f"{step}/layers/top/features", top)

    # --- in1: a negative plane; its features are clearances ---
    in1 = header([sym("r{}", 1.0), sym("r{}", 2.0), sym("ths{}x{}x45x4x{}", 2.0, 1.6, 0.3)])
    in1 += f"P {c(6)} {c(2)} 0 P 0 0\n"            # round via A
    in1 += f"P {c(10)} {c(5)} 1 P 0 0\n"           # round J1.1 (VCC)
    in1 += f"P {c(12.54)} {c(5)} 2 P 0 0\n"        # thermal: J1.2 (GND) joins the plane
    in1 += f"P {c(9)} {c(8.5)} 0 P 0 0\n"          # round via B
    put(f"{step}/layers/in1/features", in1)

    # --- in2 ---
    in2 = header([sym("r{}", 0.2), sym("r{}", 0.6), sym("r{}", 1.4)])
    in2 += f"P {c(6)} {c(2)} 1 P 0 0\n"                                # 0 via A pad
    in2 += f"L {c(6)} {c(2)} {c(6)} {c(8)} 0 P 0\n"                    # 1 SIG1 trace
    in2 += f"P {c(10)} {c(5)} 2 P 0 0\n"                               # 2 J1.1, smaller here
    in2 += f"P {c(9)} {c(8.5)} 1 P 0 0\n"                              # 3 via B pad
    in2 += (f"S P 0\nOB {c(11.5)} {c(4)} I\nOS {c(11.5)} {c(6)}\nOS {c(13.5)} {c(6)}\n"
            f"OS {c(13.5)} {c(4)}\nOS {c(11.5)} {c(4)}\nOE\nSE\n")     # 4 GND pour over J1.2
    put(f"{step}/layers/in2/features", in2)

    # --- bot ---
    bot = header([sym("r{}", 0.6), sym("r{}", 1.6), sym("s{}", 1.6), sym("rect{}x{}", 0.6, 0.8)])
    bot += f"P {c(6)} {c(2)} 0 P 0 0\n"                                # 0 via A pad
    bot += f"P {c(10)} {c(5)} 1 P 0 0\n"                               # 1 J1.1
    bot += f"P {c(12.54)} {c(5)} 2 P 0 0\n"                            # 2 J1.2
    bot += f"P {c(5.5)} {c(8)} 3 P 0 0\n"                              # 3 C1.1
    bot += f"P {c(6.5)} {c(8)} 3 P 0 0\n"                              # 4 C1.2
    put(f"{step}/layers/bot/features", bot)
    for k in range(extra_layers):
        put(f"{step}/layers/x{k}/features", header([]))

    # --- drills ---
    drill = header([sym("r{}", 0.3), sym("r{}", 0.9), sym("r{}", 3.0), sym("r{}", 0.8)],
                   (".geometry", ".drill"))
    drill += f"P {c(6)} {c(2)} 0 P 1 0;1=2\n"                          # 0 via A
    drill += f"P {c(10)} {c(5)} 1 P 2 0;1=0\n"                         # 1 J1.1 plated
    drill += f"P {c(12.54)} {c(5)} 1 P 2 0;1=0\n"                      # 2 J1.2 plated
    drill += f"P {c(1)} {c(9)} 2 P 3 0;1=1\n"                          # 3 unplated
    drill += f"L {c(17)} {c(8.5)} {c(19)} {c(8.5)} 3 P 4;1=1\n"        # 4 unplated slot
    put(f"{step}/layers/drill/features", drill)
    put(f"{step}/layers/d_1_3/features",
        header([sym("r{}", 0.3)]) + f"P {c(9)} {c(8.5)} 0 P 1 0\n")    # via B: its kind from tools
    put(f"{step}/layers/d_1_3/tools", f"UNITS={units}\nTHICKNESS=0\nTOOLS {{\n    NUM=1\n"
        "    TYPE=VIA\n    TYPE2=STANDARD\n    FINISH_SIZE=11.8\n}\n")
    put(f"{step}/layers/bd_4_3/features",
        header([sym("r{}", 0.5)]) + f"P {c(6)} {c(2)} 0 P 0 0\n")      # back-drill under via A
    put(f"{step}/layers/bd_4_3/attrlist", f"UNITS={units}\n.drill_layer_direction=bottom2top\n"
        + (f".backdrill_penetrate_stop_layer={stop_layer}\n" if stop_layer else ""))

    # --- a user-defined symbol: a T made of two bars, 1 x 0.2 mm and 0.2 x 1 mm ---
    tee = header([sym("rect{}x{}", 1.0, 0.2), sym("rect{}x{}", 0.2, 1.0)])
    tee += f"P {c(0)} {c(0.4)} 0 P 0 0\nP {c(0)} {c(-0.1)} 1 P 0 0\n"
    put("symbols/tee/features", tee)

    # --- stack-up: attributes, and stackup.xml for d3 ---
    def weight(mm: float) -> str:                 # oz/ft2 under INCH, micrometres under MM
        return f"{mm / 0.0348:.9g}" if inch else f"{mm * 1000:.9g}"

    put(f"{step}/layers/smt/attrlist", f"UNITS={units}\n.layer_dielectric={c(0.02)}\n"
        ".dielectric_constant=3.3\n")
    put(f"{step}/layers/top/attrlist", f"UNITS={units}\n.copper_weight = {weight(0.035)}\n"
        ".layer_dielectric = 0\n")
    put(f"{step}/layers/d1/attrlist", f"UNITS={units}\n.layer_dielectric={c(0.2)}\n"
        ".dielectric_constant=4.2\n.loss_tangent=0.015\n")
    put(f"{step}/layers/in1/attrlist", f"UNITS={units}\n.copper_weight={weight(0.0175)}\n")
    put(f"{step}/layers/d2/attrlist", f"UNITS={units}\n.layer_dielectric=0\n"
        ".dielectric_constant=0\n")
    put(f"{step}/layers/bot/attrlist", f"UNITS={units}\n.copper_weight={weight(0.035)}\n")
    if stackup_xml:
        put("matrix/stackup.xml",
            '<?xml version="1.0"?>\n<StackupFile Version="8.1" DefaultUnits="MIL">\n'
            ' <EdaData CompanyName="hand">\n  <Specs><Spec SpecName="s">\n'
            '   <Material MaterialName="core"><Dielectric DielectricType="CORE">'
            '<Properties PropertyName="p"><Property FrequencyVal="1" '
            'DielectricConstant_Dk="3.9" LossTangent_Df="0.01"/></Properties></Dielectric>'
            '<Default_Thickness Thickness="100" Units="MICRON"/></Material>\n'
            '   <Material MaterialName="thick"><Dielectric DielectricType="CORE"/>'
            '<Default_Thickness Thickness="40"/></Material>\n'
            '  </Spec></Specs>\n  <Stackup StackupName="pcb" StackupThickness="60">'
            '<Group GroupName="g">\n'
            '   <Layer LayerName="D3" LayerType="DIELECTRIC"><SpecRef MaterialSpecName="s">'
            '<Material MaterialName="core"/></SpecRef></Layer>\n'
            '   <Layer LayerName="d1" LayerType="DIELECTRIC"><SpecRef MaterialSpecName="s">'
            '<Material MaterialName="thick"/></SpecRef></Layer>\n'
            '  </Group></Stackup>\n </EdaData>\n</StackupFile>\n')

    # --- nets and parts ---
    if eda:
        data = (f"HDR written by hand\nUNITS={units}\nLYR top in1 in2 bot drill d_1_3\n"
                "#\n# NET 0\nNET $NONE$ ;;ID=1\nSNT TRC\nFID C 0 12\n"
                "# NET 1\nNET SIG1 ;;ID=2\n"
                "SNT TOP T 0 0\nFID C 0 0\n"
                "SNT TRC\nFID C 0 2\nFID C 2 1\n"
                "SNT VIA\nFID C 0 3\nFID C 2 0\nFID C 3 0\nFID H 4 0\n"
                "SNT TOP B 0 0\n"
                "# NET 2\nNET GND ;;ID=3\n"
                "SNT TOP T 0 1\nFID C 0 1\n"
                "SNT TOP T 1 1\nFID C 0 5\nFID C 3 2\nFID H 4 2\n"
                "SNT PLN S E 0\nFID C 0 6\nFID C 2 4\n"
                "SNT TOP B 0 1\n"
                "# NET 3\nNET VCC ;;ID=4\n"
                "SNT TOP T 1 0\nFID C 0 4\nFID C 2 2\nFID C 3 1\nFID H 4 1\n"
                "SNT VIA\nFID C 0 14\nFID C 2 3\nFID H 5 0\n"
                "# NET 4\nNET SIG2 ;;ID=5\n"
                "SNT TRC\nFID C 0 8\nFID C 0 11\n"
                f"# PKG 0\nPKG SOT {c(2)} {c(-1)} {c(-1)} {c(1)} {c(1)};\n"
                f"RC {c(-1)} {c(-1)} {c(2)} {c(2)}\nPIN 1 S {c(0)} {c(-1)} 0 E S\n"
                f"RC {c(-0.5)} {c(-1.3)} {c(1)} {c(0.6)}\n"
                f"# PKG 1\nPKG HDR2 {c(2.54)} {c(-1)} {c(-1)} {c(3.5)} {c(1)};\n"
                f"RC {c(-1)} {c(-1)} {c(4.5)} {c(2)}\n"
                f"# PKG 2\nPKG C0603 {c(1)} {c(-1)} {c(-1)} {c(1)} {c(1)};\n"
                f"RC {c(-1)} {c(-1)} {c(2)} {c(2)}\n"
                "# FGR 0\nFGR TEXT\nPRP string 'x'\nFID C 0 9\n")
        put(f"{step}/eda/data", data)
    put(f"{step}/layers/comp_+_top/components",
        f"UNITS={units}\n@0 .comp_height\n@1 .no_pop\n&0 x\n"
        f"# CMP 0\nCMP 0 {c(2)} {c(3)} 90.0 N U1 LM1117 ;0=1.5;ID=20\n"
        "PRP VALUE '3V3 reg'\nPRP Tolerance '5%' 1.0\n"
        f"TOP 0 {c(2)} {c(2)} 90.0 N 1 0 1\nTOP 1 {c(2)} {c(4)} 90.0 N 2 0 2\n"
        f"# CMP 1\nCMP 1 {c(10)} {c(5)} 0.0 N J1 ??? ;;ID=21\n"
        f"TOP 0 {c(10)} {c(5)} 0.0 N 3 0 A1\nTOP 1 {c(12.54)} {c(5)} 0.0 N 2 1 A2\n")
    put(f"{step}/layers/comp_+_bot/components",
        f"UNITS={units}\n@0 .comp_height\n@1 .no_pop\n"
        f"# CMP 0\nCMP 2 {c(6)} {c(8)} 180.0 M C1 CAP-100N ;1;ID=22\nPRP Value '100n'\n"
        f"TOP 0 {c(5.5)} {c(8)} 180.0 M 1 3 1\nTOP 1 {c(6.5)} {c(8)} 180.0 M 2 4 2\n")
    return job


@pytest.fixture(scope="module")
def job_dir(tmp_path_factory) -> Path:
    return write_job(tmp_path_factory.mktemp("odbpp"))


@pytest.fixture(scope="module")
def x(job_dir):
    return extract_odbpp_project(job_dir)


def _net(x, index: int) -> str:
    return x.net_name(index)


def _tgz(job: Path, out: Path, top: str | None = "handjob") -> Path:
    with tarfile.open(out, "w:gz") as tar:
        tar.add(job, arcname=top or ".")
    return out


def _zip(job: Path, out: Path) -> Path:
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(job.rglob("*")):
            if f.is_file():
                z.write(f, f"deep/er/{job.name}/{f.relative_to(job).as_posix()}")
    return out


def _same_board(a, b, tol: float = 1e-6) -> None:
    """Two extracts hold the same board (paths and notes aside)."""
    assert [n.name for n in a.nets] == [n.name for n in b.nets]
    for name in ("tracks", "arcs", "vias", "pads", "shape_based_regions", "npth_holes",
                 "pcb_components", "stackup", "stack_plies", "regions"):
        assert len(getattr(a, name)) == len(getattr(b, name)), name
    for ta, tb in zip(a.tracks, b.tracks, strict=True):
        assert (ta.layer_id, ta.net_index) == (tb.layer_id, tb.net_index)
        assert ta.a.x == pytest.approx(tb.a.x, abs=tol) and ta.b.y == pytest.approx(tb.b.y, abs=tol)
        assert ta.width_mm == pytest.approx(tb.width_mm, abs=tol)
    for pa, pb in zip(a.pads, b.pads, strict=True):
        assert (pa.layer_id, pa.net_index, pa.designator, pa.shape, pa.component_index) == \
            (pb.layer_id, pb.net_index, pb.designator, pb.shape, pb.component_index)
        assert pa.center.x == pytest.approx(pb.center.x, abs=tol)
        assert pa.width_mm == pytest.approx(pb.width_mm, abs=tol)
        assert pa.hole_mm == pytest.approx(pb.hole_mm, abs=tol)
        assert pa.rotation_deg == pytest.approx(pb.rotation_deg)
    for va, vb in zip(a.vias, b.vias, strict=True):
        assert (va.layer_start, va.layer_end, va.net_index, va.unconnected_layer_ids) == \
            (vb.layer_start, vb.layer_end, vb.net_index, vb.unconnected_layer_ids)
        assert va.diameter_mm == pytest.approx(vb.diameter_mm, abs=tol)
    for sa, sb in zip(a.stack_plies, b.stack_plies, strict=True):
        assert (sa.name.upper(), sa.kind, sa.layer_id, sa.dk, sa.df) == \
            (sb.name.upper(), sb.kind, sb.layer_id, sb.dk, sb.df)
        assert sa.thickness_mm == pytest.approx(sb.thickness_mm, rel=1e-6)
    assert _area(a) == pytest.approx(_area(b), rel=1e-5)


def _poly(region):
    from shapely.geometry import Polygon
    return Polygon([(v.pos.x, v.pos.y) for v in region.outline],
                   [[(p.x, p.y) for p in h] for h in region.holes])


def _area(x) -> float:
    return sum(_poly(r).area for r in x.shape_based_regions)


# --- telling a job from other paths --------------------------------------------------

def test_a_job_is_told_by_its_matrix_file(job_dir, tmp_path):
    assert is_odbpp_path(job_dir)
    assert is_odbpp_path(job_dir / "matrix" / "matrix")
    assert odbpp_job_path(job_dir / "matrix" / "matrix") == job_dir
    assert odbpp_job_path(job_dir.parent) == job_dir        # the folder an archive unpacked to
    assert kind_of_path(job_dir) == ODBPP and is_design_path(job_dir)
    assert TOOL_NAMES[ODBPP] == "ODB++"
    assert not is_odbpp_path(tmp_path)                      # an empty folder
    assert not is_odbpp_path(job_dir / "misc" / "info")
    assert not is_odbpp_path(None) and not is_odbpp_path(tmp_path / "missing.tgz")
    tgz = _tgz(job_dir, tmp_path / "j.tgz")
    targz = _tgz(job_dir, tmp_path / "j.tar.gz", top=None)
    zipped = _zip(job_dir, tmp_path / "j.zip")
    for archive in (tgz, targz, zipped):
        assert is_odbpp_path(archive) and kind_of_path(archive) == ODBPP, archive
    other = tmp_path / "other.zip"
    with zipfile.ZipFile(other, "w") as z:
        z.writestr("board.kicad_pcb", "(kicad_pcb)")
    assert not is_odbpp_path(other) and not is_design_path(other)
    junk = tmp_path / "junk.tgz"
    junk.write_bytes(b"not an archive at all")
    assert not is_odbpp_path(junk)


def test_other_designs_are_not_looked_at_on_disk(monkeypatch):
    # A path with another design's suffix may be on a server: no disk access.
    def boom(*_a, **_k):
        raise AssertionError("looked at the disk")

    monkeypatch.setattr(os, "scandir", boom)
    monkeypatch.setattr(Path, "is_dir", boom)
    monkeypatch.setattr(Path, "is_file", boom)
    for name in (r"\\server\share\a.PrjPcb", "//server/share/b.kicad_pcb", "c.brd", "d.fysa"):
        assert not is_odbpp_path(name)
        assert odbpp_job_path(name) == Path(name)


# --- folder, archives and compressed files give the same board -----------------------

def test_archives_read_the_same_as_the_folder(job_dir, x, tmp_path):
    for archive in (_tgz(job_dir, tmp_path / "j.tgz"),
                    _tgz(job_dir, tmp_path / "flat.tar.gz", top=None),
                    _zip(job_dir, tmp_path / "j.zip")):
        y = extract_odbpp_project(archive)
        _same_board(x, y)
        assert y.pcbdoc_path == archive
    assert not list(tmp_path.glob("handjob*")), "an archive must not be unpacked to disk"
    assert extract_project(job_dir / "matrix" / "matrix").pcbdoc_path == job_dir


def test_inch_job_is_the_same_board(x, tmp_path):
    y = extract_odbpp_project(write_job(tmp_path, "INCH"))
    _same_board(x, y, tol=2e-6)


def test_lower_case_matrix_is_the_same_board(x, tmp_path):
    _same_board(x, extract_odbpp_project(write_job(tmp_path, upper_matrix=False)))


@pytest.mark.skipif(shutil.which("compress") is None, reason="compress(1) is not installed")
def test_compressed_files_are_read(x, tmp_path):
    job = write_job(tmp_path, compress=True)
    assert (job / "steps/pcb/layers/top/features.Z").is_file()
    assert not (job / "steps/pcb/layers/top/features").exists()
    _same_board(x, extract_odbpp_project(job))


def _lzw_plain() -> bytes:
    """What the two .Z files were made from (``compress -b 10`` and ``-b 16``
    of ncompress 5.0): feature-like text, bytes that do not compress, text
    again, so the table fills and is cleared."""
    import random

    rng = random.Random(7)
    words = [b"L", b"P", b"OS", b"OC", b"0.125", b"-3.5", b"r100", b"P 0;0=1", b"\n"]

    def text(n: int) -> bytes:
        return b" ".join(rng.choice(words) for _ in range(n))

    first = text(4000)
    noise = bytes(rng.randrange(256) for _ in range(14000))
    return first + noise + text(4000)


@pytest.mark.parametrize("bits", [10, 16])
def test_unix_uncompress_matches_ncompress(bits):
    # With 10-bit codes the table fills and is cleared (two CLEAR codes were
    # counted in lzw_b10.Z when it was made); with 16 the codes grow from 9 bits.
    packed = (DATA / f"lzw_b{bits}.Z").read_bytes()
    plain = unix_uncompress(packed)
    assert plain == _lzw_plain()
    assert len(plain) == 45855
    assert hashlib.sha256(plain).hexdigest() == \
        "fa522435f9db2db57b3213c63fb45aaf3bd4611d0e5d173dcb057c94474ffa04"
    with pytest.raises(TooLargeError):
        unix_uncompress(packed, limit=1000)
    with pytest.raises(OdbppError):
        unix_uncompress(b"\x1f\x8b" + packed[2:])
    with pytest.raises(OdbppError):
        unix_uncompress(packed[:2] + b"\x89" + packed[3:])      # 9-bit codes only: refused


# --- layers and stack-up --------------------------------------------------------------

def test_copper_layers_follow_the_matrix(x):
    assert [(s.layer_id, s.name) for s in x.stackup] == [(1, "TOP"), (2, "IN1"), (3, "IN2"),
                                                         (32, "BOT")]
    assert x.enabled_copper_layer_ids() == [1, 2, 3, 32]


def test_stackup_is_read_where_the_job_has_it(x):
    plies = {p.name: p for p in x.stack_plies}
    assert [p.name for p in x.stack_plies] == ["SMT", "TOP", "D1", "IN1", "D2", "IN2", "D3", "BOT"]
    assert plies["SMT"].kind == "soldermask"
    assert plies["SMT"].thickness_mm == pytest.approx(0.02) and plies["SMT"].dk == 3.3
    # copper weight: micrometres under UNITS=MM
    assert plies["TOP"].thickness_mm == pytest.approx(0.035)
    assert plies["IN1"].thickness_mm == pytest.approx(0.0175)
    # the attrlist wins over stackup.xml (which says 40 mil for d1)
    assert plies["D1"].thickness_mm == pytest.approx(0.2)
    assert (plies["D1"].dk, plies["D1"].df) == (4.2, 0.015)
    # d3 has only stackup.xml: 100 microns, Dk 3.9, Df 0.01
    assert plies["D3"].thickness_mm == pytest.approx(0.1)
    assert (plies["D3"].dk, plies["D3"].df) == (3.9, 0.01)
    # in2 gives no copper weight: 1 oz; d2 gives no thickness: the default,
    # (1.6 - copper) / 3 gaps = (1.6 - 0.035 - 0.0175 - 0.035 - 0.035) / 3
    assert plies["IN2"].thickness_mm == pytest.approx(0.035)
    assert plies["D2"].thickness_mm == pytest.approx((1.6 - 0.1225) / 3)
    assert plies["D2"].dk is None
    assert default_thickness_plies(x) == ("D2",)
    notes = " ".join(x.load_notes)
    assert "no copper weight for IN2" in notes and "solder mask SMB" in notes


def test_inch_copper_weight_is_ounces(tmp_path):
    job = write_job(tmp_path, "INCH")
    (job / "steps/pcb/layers/top/attrlist").write_text("UNITS=INCH\n.copper_weight=0.5\n")
    y = extract_odbpp_project(job)
    from fysa.stackup import OZ_MM
    assert y.stackup[0].copper_thickness_mm == pytest.approx(0.5 * OZ_MM)
    # .layer_dielectric of d1 is inches there: 0.2 mm
    assert y.stackup[0].dielectric_thickness_mm == pytest.approx(0.2, rel=1e-6)


def test_stackup_xml_units_and_refusals():
    xml = ('<StackupFile Version="8.1"><SupplierData CompanyName="f"><Specs><Spec SpecName="a">'
           '<Material MaterialName="m"><Default_Thickness Thickness="4"/></Material>'
           '<Material MaterialName="n"><Default_Thickness Thickness="0.01" Units="INCH"/>'
           '</Material></Spec></Specs><Stackup StackupName="s" StackupThickness="1"><Group '
           'GroupName="g"><Layer LayerName="L1"><SpecRef MaterialSpecName="a"><Material '
           'MaterialName="m"/></SpecRef></Layer><Layer LayerName="L2"><SpecRef '
           'MaterialSpecName="a"><Material MaterialName="n"/></SpecRef></Layer></Group>'
           '</Stackup></SupplierData></StackupFile>')
    got = parse_stackup_xml(xml)
    assert got["l1"][0] == pytest.approx(4 * 0.0254)            # the default unit is the mil
    assert got["l2"][0] == pytest.approx(0.254)
    assert got["l1"][1:] == (None, None)
    assert parse_stackup_xml('<!DOCTYPE a [<!ENTITY b "c">]>' + xml) == {}
    assert parse_stackup_xml("<StackupFile") == {}


def test_the_checklist_asks_only_for_the_thickness_the_job_lacks(job_dir, x):
    from fysa.board import Board
    from fysa.project_file import ProjectFile
    from fysa.readiness import HIGH, find_gaps

    board = Board(path=job_dir, kind=ODBPP, extract=x)
    gap = next(g for g in find_gaps(board, ProjectFile()) if g.id == "stackup-thickness")
    assert gap.priority == HIGH and gap.items == ("D2",)
    board.set_stackup_overrides({"D2": {"thickness_mm": 0.3}})
    assert "stackup-thickness" not in {g.id for g in find_gaps(board, ProjectFile())}


def test_job_with_no_stackup_gets_the_default_and_says_so(tmp_path):
    job = write_job(tmp_path, stackup_xml=False)
    for f in job.glob("steps/pcb/layers/*/attrlist"):
        f.unlink()
    y = extract_odbpp_project(job)
    assert [p.kind for p in y.stack_plies] == ["copper", "dielectric"] * 3 + ["copper"]
    assert default_thickness_plies(y) == ("D1", "D2", "D3")
    assert all(p.thickness_mm == pytest.approx(0.035) for p in y.stack_plies if p.kind == "copper")
    assert sum(p.thickness_mm for p in y.stack_plies) == pytest.approx(1.6)


def test_more_than_32_copper_layers_are_refused(tmp_path):
    with pytest.raises(OdbppError, match="33 copper layers"):
        extract_odbpp_project(write_job(tmp_path, extra_layers=29))


# --- copper ---------------------------------------------------------------------------

def test_lines_and_arcs(x):
    t = next(t for t in x.tracks if t.layer_id == 1 and _net(x, t.net_index) == "SIG1")
    assert (t.a.x, t.a.y, t.b.x, t.b.y) == pytest.approx((2, 2, 6, 2))
    assert t.width_mm == pytest.approx(0.2)
    inner = next(t for t in x.tracks if t.layer_id == 3)
    assert (inner.a.y, inner.b.y, _net(x, inner.net_index)) == (pytest.approx(2), pytest.approx(8),
                                                                "SIG1")
    # a line drawn with a square symbol keeps the symbol's side as its width;
    # its net is $NONE$, which is no net
    sq = next(t for t in x.tracks if t.width_mm == pytest.approx(0.3))
    assert sq.net_index == NO_NET
    (arc,) = x.arcs
    # clockwise from (3, 7) to (5, 7) about (4, 7): the upper half, which
    # counter-clockwise runs from 0 to 180 degrees
    assert (arc.center.x, arc.center.y, arc.radius_mm) == pytest.approx((4, 7, 1))
    assert (arc.start_angle_deg % 360, arc.end_angle_deg % 360) == pytest.approx((0, 180))
    assert arc.width_mm == pytest.approx(0.2) and _net(x, arc.net_index) == "SIG2"


def test_surface_pads(x):
    by_pin = {(x.pcb_components[p.component_index].designator, p.designator): p
              for p in x.pads if p.component_index >= 0}
    u1 = by_pin[("U1", "1")]
    assert (u1.center.x, u1.center.y, u1.layer_id) == (pytest.approx(2), pytest.approx(2), 1)
    assert (u1.shape, u1.width_mm, u1.height_mm) == (2, pytest.approx(1.0), pytest.approx(0.6))
    # orient_def 1 is 90 degrees clockwise: 270 counter-clockwise
    assert u1.rotation_deg == pytest.approx(270) and u1.is_smt and u1.hole_mm == 0
    assert _net(x, u1.net_index) == "SIG1"
    u2 = by_pin[("U1", "2")]
    # rect1000x600xr150: corner radius 0.15 of a half short side 0.3 is 50 %
    assert (u2.shape, u2.corner_radius_pct, u2.rotation_deg) == (4, 50, pytest.approx(270))
    assert _net(x, u2.net_index) == "GND"
    oval = next(p for p in x.pads if p.width_mm == pytest.approx(1.5))
    # an oval is FYSA's round pad with unequal sides; 30 clockwise is 330
    assert (oval.shape, oval.height_mm, oval.rotation_deg) == (1, pytest.approx(0.8),
                                                               pytest.approx(330))
    assert _net(x, oval.net_index) == "SIG2" and oval.component_index == -1


def test_parts_and_pins_bound_by_place_when_nothing_links_them(x):
    # C1's toeprint subnets list no feature: its pads are found by position,
    # and take the net of the TOP record.
    c1 = next(i for i, c in enumerate(x.pcb_components) if c.designator == "C1")
    pins = {p.designator: p for p in x.pads if p.component_index == c1}
    assert set(pins) == {"1", "2"}
    assert (pins["1"].center.x, pins["1"].layer_id) == (pytest.approx(5.5), 32)
    assert (_net(x, pins["1"].net_index), _net(x, pins["2"].net_index)) == ("SIG1", "GND")


def test_parts(x):
    parts = {c.designator: c for c in x.pcb_components}
    assert list(parts) == ["U1", "J1", "C1"]
    u1 = parts["U1"]
    assert (u1.center.x, u1.center.y, u1.layer_name, u1.footprint) == (2, 3, "TOP", "SOT")
    assert u1.rotation_deg == pytest.approx(270)            # 90 clockwise
    assert u1.parameters == {"VALUE": "3V3 reg", "Tolerance": "5%", "PartNumber": "LM1117"}
    assert parts["J1"].footprint == "HDR2" and "PartNumber" not in parts["J1"].parameters
    assert (parts["C1"].layer_name, parts["C1"].footprint) == ("BOTTOM", "C0603")
    assert x.not_fitted_designators == ("C1",)              # .no_pop


def test_surfaces_and_negative_features(x):
    top = [r for r in x.shape_based_regions if r.layer_id == 1 and _net(x, r.net_index) == "GND"]
    (pour,) = top
    # 5 x 5 mm less a 1 mm square hole, less the negative disc of 1 mm diameter
    # (a 64-gon here: its area is n/2 sin(2 pi/n) r^2).
    disc = 64 / 2 * math.sin(2 * math.pi / 64) * 0.5 ** 2
    assert _poly(pour).area == pytest.approx(25 - 1 - disc, rel=1e-9)
    assert len(pour.holes) == 2
    assert any("negative features on TOP" in n for n in x.load_notes)


def test_user_symbol_unknown_symbol_and_text(x):
    tee = next(p for p in x.pads if p.custom_outlines and p.layer_id == 1)
    # the T: bars of 1 x 0.2 at y = 0.4 (0.3..0.5) and 0.2 x 1 at y = -0.1
    # (-0.6..0.4), overlapping in 0.2 x 0.1: area 0.2 + 0.2 - 0.02, placed at (8, 8)
    lid, outline, holes = tee.custom_outlines[0]
    from shapely.geometry import Polygon
    shape = Polygon([(p.x, p.y) for p in outline])
    assert lid == 1 and not holes and shape.area == pytest.approx(0.38)
    assert shape.bounds == pytest.approx((7.5, 7.4, 8.5, 8.5))
    assert (tee.width_mm, tee.height_mm) == pytest.approx((1.0, 1.1))
    notes = " ".join(x.load_notes)
    assert "bogus_sym" in notes and "text and barcodes on copper are not read: TOP (1)" in notes
    # the text counts as a feature: the features after it keep their nets
    assert _net(x, next(p for p in x.pads if p.width_mm == pytest.approx(1.5)).net_index) == "SIG2"


# --- holes ----------------------------------------------------------------------------

def test_vias_keep_their_span_and_back_drill(x):
    a = next(v for v in x.vias if v.center.x == pytest.approx(6))
    assert (a.diameter_mm, a.hole_diameter_mm) == (pytest.approx(0.6), pytest.approx(0.3))
    assert _net(x, a.net_index) == "SIG1"
    # through the board in the drill layer, then back-drilled from the bottom
    # over in2..bot with no stop layer named: the barrel is kept to in2
    assert (a.layer_start, a.layer_end) == (1, 3)
    assert a.unconnected_layer_ids == (2,)                  # in1: in its clearance
    b = next(v for v in x.vias if v.center.x == pytest.approx(9))
    assert (b.layer_start, b.layer_end, _net(x, b.net_index)) == (1, 3, "VCC")   # blind
    assert b.unconnected_layer_ids == (2,)
    assert len(x.vias) == 2
    assert any("1 plated holes are back-drilled" in n for n in x.load_notes)


def test_back_drill_stops_at_the_named_layer(tmp_path):
    y = extract_odbpp_project(write_job(tmp_path, stop_layer="in1"))
    a = next(v for v in y.vias if v.center.x == pytest.approx(6))
    assert (a.layer_start, a.layer_end) == (1, 2)


def test_through_hole_pads(x):
    j1 = next(i for i, c in enumerate(x.pcb_components) if c.designator == "J1")
    pins = {p.designator: p for p in x.pads if p.component_index == j1}
    a1, a2 = pins["A1"], pins["A2"]
    assert (a1.layer_id, a1.is_through_hole, a1.hole_mm) == (MULTI, True, pytest.approx(0.9))
    assert (a1.shape, a1.width_mm, _net(x, a1.net_index)) == (1, pytest.approx(1.6), "VCC")
    # in1 (id 2): in its clearance, no pad; in2 (id 3): a smaller pad
    assert a1.layer_variations == ((2, 1, 0.0, 0.0, 0), (3, 1, pytest.approx(1.4),
                                                         pytest.approx(1.4), 0))
    # A2 is square; it joins in1 through its thermal and in2 through the pour
    # it stands in, where it has no pad of its own
    assert (a2.shape, a2.width_mm, _net(x, a2.net_index)) == (2, pytest.approx(1.6), "GND")
    assert a2.layer_variations == ()


def test_unplated_holes_and_slot(x):
    round_hole = [h for h in x.npth_holes if h.diameter_mm == pytest.approx(3.0)]
    assert [(h.center.x, h.center.y) for h in round_hole] == [(pytest.approx(1), pytest.approx(9))]
    slot = [h for h in x.npth_holes if h.diameter_mm == pytest.approx(0.8)]
    # 2 mm long, stamped every half bore (0.4 mm): 6 stamps from x = 17 to 19
    assert len(slot) == 6
    assert (slot[0].center.x, slot[-1].center.x) == (pytest.approx(17), pytest.approx(19))


def test_negative_plane_layer(x):
    (plane,) = [r for r in x.shape_based_regions if r.layer_id == 2]
    assert _net(x, plane.net_index) == "GND"                # from J1.2, which stands in it
    n = 4 * CIRCLE_QUAD_SEGS
    ngon = n / 2 * math.sin(2 * math.pi / n)                # area of a unit-radius n-gon
    # the outline 20 x 10 less its cut-out (radius 1), two 1 mm discs, one
    # 2 mm disc, and the thermal: a ring 2.0 / 1.6 mm less four 0.3 mm spokes
    cutout = _poly_area_of_circle(1.0, 0.01)
    ring = ngon * (1.0 ** 2 - 0.8 ** 2)
    thermal = standard_symbol("ths2000x1600x45x4x300", 0.001).geometry().area
    assert 0.6 * ring < thermal < ring
    expected = 200 - cutout - 2 * ngon * 0.5 ** 2 - ngon * 1.0 ** 2 - thermal
    assert _poly(plane).area == pytest.approx(expected, rel=1e-6)
    assert any("IN1 is a negative layer" in n for n in x.load_notes)


def _poly_area_of_circle(r: float, tol: float) -> float:
    from shapely.geometry import Polygon
    return Polygon(arc_points(r, 0, r, 0, 0, 0, False, tol)).area


def test_outline_and_cutout(x):
    from shapely.geometry import Polygon
    assert Polygon([(p.x, p.y) for p in x.board_outline]).area == pytest.approx(200)
    (cut,) = x.regions
    assert cut.is_board_cutout
    area = Polygon([(p.x, p.y) for p in cut.outline]).area
    # a polygon inside the circle, its chords within 0.005 mm of it
    assert area == pytest.approx(math.pi, rel=0.02) and area < math.pi


def test_job_without_eda_data_has_no_nets(tmp_path):
    y = extract_odbpp_project(write_job(tmp_path, eda=False))
    assert y.nets == () and all(t.net_index == NO_NET for t in y.tracks)
    assert any("no eda/data" in n for n in y.load_notes)
    # the parts are still there, their pins found by position
    assert {p.designator for p in y.pads if p.component_index == 0} == {"1", "2"}
    # with no net links the hole kinds still come from .drill and the tools file
    assert len(y.vias) == 2 and len(y.npth_holes) == 7


# --- geometry against closed forms ----------------------------------------------------

def test_arc_points_follow_the_circle():
    pts = arc_points(1, 0, 0, 1, 0, 0, False, 0.001)         # a quarter, counter-clockwise
    assert pts[-1] == (0, 1) and all(p[0] >= -1e-12 and p[1] >= 0 for p in pts)
    assert all(math.hypot(*p) == pytest.approx(1) for p in pts)
    # the chord error is within the tolerance: sagitta r (1 - cos(step / 2))
    step = math.pi / 2 / len(pts)
    assert 1 - math.cos(step / 2) <= 0.001
    cw = arc_points(1, 0, 0, 1, 0, 0, True, 0.001)           # the other three quarters
    assert len(cw) > 2 * len(pts) and any(p[1] < -0.9 for p in cw)
    full = arc_points(1, 0, 1, 0, 0, 0, True, 0.001)         # start = end: a full circle
    assert any(p[0] < -0.99 for p in full)


def test_surface_holes_go_to_the_island_that_holds_them():
    # island A (0..10), hole B in A (2..8), island C inside B (4..6), then a
    # hole D of A (0.5..1.5) listed after C: "Surfaces" orders them so.
    def sq(a, b, island):
        return (island, [(a, a), (a, b), (b, b), (b, a), (a, a)])

    f = op.Feature(op.SURFACE, contours=[sq(0, 10, True), sq(2, 8, False), sq(4, 6, True),
                                         sq(0.5, 1.5, False)])
    polys = sorted(surface_polygons(f), key=lambda p: -p.area)
    assert [round(p.area, 6) for p in polys] == [100 - 36 - 1, 4]
    assert len(polys[0].interiors) == 2


N = 4 * CIRCLE_QUAD_SEGS
NGON = N / 2 * math.sin(2 * math.pi / N)          # area of an N-gon of circumradius 1


@pytest.mark.parametrize("name, area", [
    ("r100", NGON * 50 ** 2),
    ("s50", 2500),
    ("rect100x50", 5000),
    ("rect100x50xr10", 5000 - (4 - NGON) * 10 ** 2),            # four rounded corners
    ("rect100x50xr10x13", 5000 - (2 - NGON / 2) * 10 ** 2),     # two of them
    ("rect100x50xc8", 5000 - 4 * 8 * 8 / 2),                    # four chamfers
    ("rect100x50xc8x2", 5000 - 8 * 8 / 2),
    ("oval60x30", 30 * 30 + NGON * 15 ** 2),
    ("di40x60", 40 * 60 / 2),
    ("oct60x40x10", 60 * 40 - 4 * 10 * 10 / 2),
    ("donut_r100x60", NGON * (50 ** 2 - 30 ** 2)),
    ("donut_s100x60", 100 ** 2 - 60 ** 2),
    ("donut_sr100x60", 100 ** 2 - NGON * 30 ** 2),
    ("donut_rc100x60x10", 100 * 60 - 80 * 40),
    ("donut_o100x60x10", (40 * 60 + NGON * 30 ** 2) - (40 * 40 + NGON * 20 ** 2)),
    ("hex_l60x60x20", 60 * 60 - 4 * 20 * 30 / 2),
    ("hex_s60x40x10", 60 * 40 - 4 * 30 * 10 / 2),
    ("bfr60", NGON * 30 ** 2 / 2),
    ("bfs60", 2 * 30 * 30),
    ("tri30x60", 30 * 60 / 2),
    ("oval_h60x30", 45 * 30 + NGON * 15 ** 2 / 2),
    ("el60x30", NGON * 30 * 15),
    ("hole30xpx1x1", NGON * 15 ** 2),
    # square thermals: the frame less four 10-wide spokes. At 0 degrees a
    # spoke crosses one side, 10 x 10; at 45 it crosses a corner.
    ("s_ths60x40x0x4x10", 60 ** 2 - 40 ** 2 - 4 * 10 * 10),
    ("rc_ths100x60x0x2x10x8", 100 * 60 - 84 * 44 - 2 * 10 * 8),
    ("hplate100x50x10", 5000),                                  # drawn as its rectangle
])
def test_standard_symbol_areas(name, area):
    s = standard_symbol(name, 1.0)          # one unit = 1 mm, so sizes read as written
    assert s is not None
    assert s.geometry().area == pytest.approx(area, rel=1e-9)
    if s.pad is not None:
        assert (s.pad[1], s.pad[2]) == (s.width_mm, s.height_mm)


def test_round_thermal_is_the_ring_less_its_spokes():
    # ths: outer 60, inner 40, four spokes of width 10 starting at 45 degrees.
    s = standard_symbol("ths60x40x45x4x10", 1.0)
    g = s.geometry()
    ring = NGON * (30 ** 2 - 20 ** 2)
    # a spoke takes a strip of width 10 across the ring: a little over 10 x 10
    # (the ring's edges are curved), well under 10 x 12
    assert ring - 4 * 10 * 12 < g.area < ring - 4 * 10 * 10
    assert len(g.geoms) == 4 and s.is_thermal and s.pad is None
    from shapely.geometry import Point
    assert not g.contains(Point(25 * math.cos(math.radians(45)), 25 * math.sin(math.radians(45))))
    assert g.contains(Point(25, 0)) and g.contains(Point(0, 25))
    # thr (rounded ends) is drawn the same; documented as an approximation
    assert standard_symbol("thr60x40x45x4x10", 1.0).geometry().area == pytest.approx(g.area)


def test_symbol_names_units_and_resize():
    assert standard_symbol("r100", 0.001).width_mm == pytest.approx(0.1)      # microns
    assert standard_symbol("r100", 0.0254).width_mm == pytest.approx(2.54)    # mils
    assert standard_symbol("R100", 0.001).kind == "r"
    # resized symbols grow by the factor: plain shapes in their sizes, others all round
    assert standard_symbol("rect100x50", 0.001, 0.02).height_mm == pytest.approx(0.07)
    grown = standard_symbol("di40x60", 1.0, 2.0).geometry()
    assert grown.bounds == pytest.approx((-21, -31, 21, 31), abs=0.01)
    # a regular octagon is FYSA's own octagon pad; others keep their outline
    assert standard_symbol(f"oct60x60x{60 * (1 - 1 / math.sqrt(2)):.4f}", 1.0).pad[0] == 3
    assert standard_symbol("oct60x40x10", 1.0).pad is None
    for user in ("tee", "special0.300x0.330", "sc_join0201_hd", "r", "rect10", "r1e400", "sx"):
        assert standard_symbol(user, 0.001) is None, user
    assert standard_symbol("null5", 0.001).geometry() is None
    assert standard_symbol("r0", 0.001).geometry() is None


def test_pad_orientation_codes():
    f = op.parse_features("UNITS=MM\n$0 r100\n"
                          "P 1 2 0 P 4 1;;ID=3948\nP 1 2 0 P 4 8 30.0;;ID=7205\n"
                          "P 1 2 -1 0 0.02 P 4 1;;ID=7421\nP 1 2 -1 0 20 N 4 9 30.0\n"
                          "P 1 2 0 P 0 6\n", 25.4).features
    # the four example records of "P - Pad Records", and a mirrored one
    assert [(p.rotation_cw, p.mirror) for p in f] == [(90, False), (30, False), (90, False),
                                                       (30, True), (180, True)]
    assert f[2].resize_mm == pytest.approx(0.02e-3) and f[3].resize_mm == pytest.approx(0.02)
    assert [p.positive for p in f] == [True, True, True, False, True]
    assert all((p.x1, p.y1, p.symbol, p.dcode) == (1, 2, 0, 4) for p in f[:4])


def test_feature_units_and_symbol_unit_letters():
    f = op.parse_features("UNITS=MM\n$0 r120\n$1 rect20x60 M\n$2 rect3x5 I\n$3 punch_target\n"
                          "L 0 0 25.4 0 0 P 0\n", 25.4)
    # the example of "UNITS - Measurement Units": microns, microns, mils
    assert f.symbols == {0: ("r120", 0.001), 1: ("rect20x60", 0.001), 2: ("rect3x5", 0.0254),
                         3: ("punch_target", 0.001)}
    assert f.features[0].x2 == pytest.approx(25.4)
    inch = op.parse_features("UNITS=INCH\n$0 r10\nL 0 0 1 0 0 P 0\n", 1.0)
    assert inch.features[0].x2 == pytest.approx(25.4) and inch.symbols[0] == ("r10", 0.0254)
    # no UNITS line: the job's default
    assert op.parse_features("$0 r10\nL 0 0 1 0 0 P 0\n", 25.4).features[0].x2 == \
        pytest.approx(25.4)


def test_structured_text_and_attribute_tables():
    fields, arrays = op.parse_structured(
        "UNITS=INCH\n# c\n.out_mirror = no\nTOOLS\n{\n NUM=2\n TYPE=PLATED\n}\n"
        "LAYER {\n  ROW=20\n  NAME=THROUGH_+_HOLE\n}\n")
    assert fields == {"units": "INCH", ".out_mirror": "no"}
    assert arrays == [("tools", {"num": "2", "type": "PLATED"}),
                      ("layer", {"row": "20", "name": "THROUGH_+_HOLE"})]
    f = op.parse_features("UNITS=MM\n$0 r1\n@0 .smd\n@3 .geometry\n@4 .pad_usage\n"
                          "&2 moire\nP -0.198 1.62 0 P 0 3;3=2,4=0;ID=123456\n", 1.0)
    # the example of "@ and & - Feature Attribute Lookup Table"
    attrs = f.attributes(f.features[0])
    assert attrs[".geometry&"] == "moire" and attrs[".pad_usage"] == "0" and ".smd" not in attrs
    assert op.raw_attribute("0,2=1,3=2", 0) == "" and op.raw_attribute("0,2=1", 3) is None


def test_eda_data_example_from_the_specification():
    e = op.parse_eda_data(
        "HDR Mentor Boardstation database\nUNITS=MM\nLYR sst sigt sig2\n"
        "NET /D_CL_TX_CLK ;0,2=1;ID=1030\nSNT TOP T 16 0\nFID C 2 33\nFID C 1 33\n"
        "NET $NONE$\nSNT VIA\nFID C 1 7\nFID H 0 2\n"
        "PKG *PDXC 0.1 -0.25 -0.145 0.25 0.145\nRC -0.25 -0.1 0.5 0.2\n"
        "FGR TEXT\nFID C 1 99\n")
    assert e.nets == ["/D_CL_TX_CLK", "$NONE$"] and e.packages == ["*PDXC"]
    assert e.feature_net == {("sig2", 33): 0, ("sigt", 33): 0, ("sigt", 7): 1, ("sst", 2): 1}
    assert e.toeprints == {("T", 16, 0): (0, [("sig2", 33), ("sigt", 33)])}
    assert e.feature_sub[("sigt", 7)] == "VIA" and ("sigt", 99) not in e.feature_net


# --- a job from someone else ----------------------------------------------------------

def _tar_with(tmp_path: Path, job: Path, extra) -> Path:
    out = tmp_path / "crafted.tgz"
    with tarfile.open(out, "w:gz") as tar:
        extra(tar)
        tar.add(job, arcname="handjob")
    return out


def test_archive_members_outside_the_job_are_never_written(job_dir, x, tmp_path):
    target = tmp_path / "victim.txt"

    def extra(tar):
        for name in ("../victim.txt", str(target), "handjob/../../victim.txt"):
            info = tarfile.TarInfo(name)
            data = b"overwritten"
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        link = tarfile.TarInfo("handjob/steps/pcb/layers/top/attrlist.lnk")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        tar.addfile(link)
        # a member that names a wanted file through "..": not read
        evil = tarfile.TarInfo("handjob/misc/../matrix/../../matrix/matrix")
        evil.size = 4
        tar.addfile(evil, io.BytesIO(b"junk"))

    before = sorted(p.name for p in tmp_path.iterdir())
    y = extract_odbpp_project(_tar_with(tmp_path, job_dir, extra))
    _same_board(x, y)
    assert not target.exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == [*before, "crafted.tgz"]


def test_zip_with_a_path_outside_is_ignored(job_dir, x, tmp_path):
    z = _zip(job_dir, tmp_path / "t.zip")
    with zipfile.ZipFile(z, "a") as zf:
        zf.writestr("../../escape/matrix/matrix", "junk")
        zf.writestr("/abs/matrix/matrix", "junk")
        zf.writestr("C:\\x\\matrix\\matrix", "junk")
    _same_board(x, extract_odbpp_project(z))
    assert not (tmp_path.parent / "escape").exists()


def test_links_in_a_folder_are_not_followed(job_dir, tmp_path):
    job = tmp_path / "linked"
    shutil.copytree(job_dir, job)
    secret = tmp_path / "secret"
    secret.write_text("UNITS=MM\n.copper_weight=999\n")
    attr = job / "steps/pcb/layers/in2/attrlist"
    try:
        attr.symlink_to(secret)
    except OSError:
        pytest.skip("links cannot be made here")
    y = extract_odbpp_project(job)
    assert y.stackup[2].copper_thickness_mm == pytest.approx(0.035)     # the default, not 999


def test_size_caps(job_dir, tmp_path, monkeypatch):
    tgz = _tgz(job_dir, tmp_path / "j.tgz")
    monkeypatch.setattr(odb_job, "MAX_FILE_BYTES", 200)
    with pytest.raises(TooLargeError, match="one file"):
        extract_odbpp_project(tgz)
    with pytest.raises(TooLargeError):
        extract_odbpp_project(job_dir)
    monkeypatch.setattr(odb_job, "MAX_FILE_BYTES", 512 << 20)
    monkeypatch.setattr(odb_job, "MAX_JOB_BYTES", 3000)
    for path in (tgz, job_dir, _zip(job_dir, tmp_path / "j.zip")):
        with pytest.raises(TooLargeError, match="ODB\\+\\+ job"):
            extract_odbpp_project(path)
    monkeypatch.setattr(odb_job, "MAX_JOB_BYTES", 4096 << 20)
    monkeypatch.setattr(odb_job, "MAX_MEMBERS", 5)
    for path in (tgz, job_dir):
        with pytest.raises(TooLargeError, match="more than 5 files"):
            extract_odbpp_project(path)


def test_zip_member_over_the_cap_is_refused(job_dir, tmp_path, monkeypatch):
    z = tmp_path / "bomb.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("job/matrix/matrix", (job_dir / "matrix/matrix").read_text())
        zf.writestr("job/steps/pcb/layers/top/features", "#" * 2_000_000)
    monkeypatch.setattr(odb_job, "MAX_FILE_BYTES", 100_000)
    with pytest.raises(TooLargeError):
        OdbJob.open(z)


def test_damaged_jobs_give_an_error_not_a_crash(job_dir, tmp_path):
    with pytest.raises(FileNotFoundError):
        extract_odbpp_project(tmp_path / "missing")
    empty = tmp_path / "empty"
    (empty / "matrix").mkdir(parents=True)
    with pytest.raises(OdbppError, match="no matrix/matrix"):
        extract_odbpp_project(empty)
    bad = tmp_path / "bad.tgz"
    bad.write_bytes(_tgz(job_dir, tmp_path / "ok.tgz").read_bytes()[:400])
    with pytest.raises(OdbppError):
        extract_odbpp_project(bad)
    job = tmp_path / "nocopper"
    shutil.copytree(job_dir, job)
    m = job / "matrix/matrix"
    m.write_text(m.read_text().replace("TYPE=SIGNAL", "TYPE=DOCUMENT")
                 .replace("TYPE=POWER_GROUND", "TYPE=DOCUMENT").replace("TYPE=MIXED", "TYPE=MASK"))
    with pytest.raises(OdbppError, match="no copper layer"):
        extract_odbpp_project(job)
    job = tmp_path / "badnumber"
    shutil.copytree(job_dir, job)
    f = job / "steps/pcb/layers/in2/features"
    f.write_text(f.read_text() + "L 1 2 nan 4 0 P 0\n")
    with pytest.raises(OdbppError, match="cannot be read"):
        extract_odbpp_project(job)
    f.write_text("UNITS=MM\n$0 r100\nP 1\nL 1 2\nA 1 2 3\nS\nOB 1\nOS 2\nP 1 1 7 P 0 0\n"
                 "P 2 2 0 P 0 8\nL 0 0 1 1 9 P 0\n")           # short and dangling records
    y = extract_odbpp_project(job)
    assert y.tracks is not None


def test_user_symbol_that_uses_itself_ends(job_dir, tmp_path):
    job = tmp_path / "loop"
    shutil.copytree(job_dir, job)
    (job / "symbols/tee/features").write_text("UNITS=MM\n$0 tee\n$1 r100\nP 0 0 0 P 0 0\n"
                                              "P 0 0 1 P 0 0\n")
    y = extract_odbpp_project(job)
    tee = next(p for p in y.pads if p.center.x == pytest.approx(8) and p.layer_id == 1)
    assert tee.custom_outlines            # the r100 inside it is still drawn


# --- the rest of FYSA -----------------------------------------------------------------

def test_load_board_and_cli(job_dir, tmp_path, capsys):
    from fysa.board import load_board
    from fysa.cli import main

    job = tmp_path / "handjob"
    shutil.copytree(job_dir, job)
    board = load_board(job, use_cache=False)
    assert board.kind == ODBPP
    assert set(board.nets) == {"SIG1", "GND", "VCC", "SIG2"}
    assert [c.name for c in board.stackup.copper] == ["TOP", "IN1", "IN2", "BOT"]
    assert board.stackup.copper[0].mask is not None and board.stackup.copper[-1].mask is None
    u1 = board.component("U1")
    assert u1.value_text == "3V3 reg" and [p.net for p in u1.pins] == ["SIG1", "GND"]
    assert not board.component("C1").fitted
    assert ("SIG1", 1) in board.traces and ("SIG1", 3) in board.traces
    assert board.traces[("SIG1", 1)][0].length_mm == pytest.approx(4.0)
    assert main(["summary", str(job / "matrix" / "matrix")]) == 0
    out = capsys.readouterr().out
    assert "handjob (odbpp)" in out and "4 copper layers" in out and "ODB++:" in out
    assert main(["gaps", str(_tgz(job, tmp_path / "j.tgz"))]) == 0
    assert "stackup-thickness" in capsys.readouterr().out


def test_copper_shapes_keep_nets_apart(job_dir):
    # The same check the real jobs get: no copper of two nets overlaps.
    from fysa.board import load_board
    from fysa.viewer.copper import build_copper

    cu = build_copper(load_board(job_dir, use_cache=False))
    assert _overlaps(cu) == []
    assert cu.net_at(1, 4.0, 2.0) == "SIG1" and cu.net_at(2, 12.54, 5.0) == "GND"
    assert cu.net_at(2, 10.0, 5.0) != "GND"                 # J1.1 in its clearance


def _overlaps(cu, min_area: float = 1e-6) -> list:
    from shapely.strtree import STRtree

    out = []
    for lid in {k[0] for k in cu.shapes}:
        items = [(n, g) for (la, n), g in cu.shapes.items() if la == lid and n]
        geoms = [g for _n, g in items]
        a, b = STRtree(geoms).query(geoms, predicate="intersects")
        for i, k in zip(a, b, strict=True):
            if i < k and geoms[i].intersection(geoms[k]).area > min_area:
                out.append((lid, items[i][0], items[k][0]))
    return out


def test_reload_watch_follows_the_jobs_files(job_dir, tmp_path):
    files = design_source_files(job_dir)
    assert job_dir / "matrix" / "matrix" in files
    assert job_dir / "steps/pcb/layers/top/features" in files
    assert all(f.is_file() for f in files)
    tgz = _tgz(job_dir, tmp_path / "j.tgz")
    assert design_source_files(tgz) == [tgz]


def test_window_opens_a_job_by_its_matrix_file(job_dir, tmp_path):
    from PySide6.QtWidgets import QApplication

    from fysa.surface_format import install_default_surface_format
    from fysa.viewer.window import DESIGN_FILTER, FysaWindow

    assert "*.tgz" in DESIGN_FILTER and "matrix" in DESIGN_FILTER
    install_default_surface_format()
    app = QApplication.instance() or QApplication([])
    assert app is not None
    job = tmp_path / "handjob"
    shutil.copytree(job_dir, job)
    w = FysaWindow()
    try:
        w.show()
        w.open_design(job / "matrix" / "matrix")
        assert w.wait_loaded(300000)
        assert w.board is not None, w.canvas.message
        assert w.design == job and w.board.kind == ODBPP
        assert w.windowTitle() == "FYSA -- handjob"
        assert len(w.layers_panel.eyes) == 4
        assert w.stackup_tab.table.rowCount() == len(w.board.stackup.plies)
    finally:
        w.close()


# --- the real jobs (not shipped) ------------------------------------------------------

def _real(name: str) -> Path:
    env = os.environ.get("ODBPP_TESTDATA")
    path = Path(env) / name if env else None
    if path is None or not path.is_file():
        pytest.skip("real ODB++ jobs not downloaded (set ODBPP_TESTDATA to the TEST_DATA "
                    "folder of github.com/nam20485/OdbDesignTestData)")
    return path


@pytest.mark.private
def test_real_job_from_pads(tmp_path):
    """sample_design.tgz: ODB++ 8.1 saved by Valor NPI 11.4 from a PADS
    design; 8 copper layers, inch units."""
    from fysa.board import load_board
    from fysa.viewer.copper import build_copper

    job = _real("sample_design.tgz")
    y = extract_odbpp_project(job)
    assert (len(y.stackup), len(y.nets), len(y.pcb_components)) == (8, 643, 813)
    assert (len(y.tracks), len(y.arcs), len(y.vias), len(y.npth_holes)) == (14409, 32, 1834, 6)
    assert sum(p.is_through_hole for p in y.pads) == 177
    assert sum(p.component_index >= 0 for p in y.pads) == 2838
    # 0.01 inch dielectrics with Dk 4.3 and 1 oz copper are in the layers' attributes
    assert all(s.dielectric_thickness_mm == pytest.approx(0.254) for s in y.stackup[:-1])
    assert all(s.dielectric_dk == 4.3 for s in y.stackup[:-1])
    assert default_thickness_plies(y) == ()
    copy = tmp_path / job.name
    shutil.copyfile(job, copy)
    cu = build_copper(load_board(copy, use_cache=False))
    assert len(cu.shapes) == 1443 and _overlaps(cu) == []


@pytest.mark.private
def test_real_rigid_flex_job(tmp_path):
    """designodb_rigidflex.tgz: ODB++ 8.1 saved by Valor NPI 10.0 from an
    Xpedition design; 10 copper layers, blind and buried vias, user-defined
    symbols, a full stack-up in the layers' attributes."""
    from fysa.board import load_board
    from fysa.viewer.copper import build_copper

    job = _real("designodb_rigidflex.tgz")
    y = extract_odbpp_project(job)
    assert (len(y.stackup), len(y.nets), len(y.pcb_components)) == (10, 676, 692)
    assert (len(y.tracks), len(y.arcs), len(y.vias)) == (44633, 608, 9389)
    spans = {(v.layer_start, v.layer_end) for v in y.vias}
    assert {(1, 2), (2, 3), (3, 8), (8, 9), (9, 32)} <= spans
    assert [p.kind for p in y.stack_plies].count("dielectric") == 11
    assert y.stack_plies[2].thickness_mm == pytest.approx(0.065, abs=1e-4)
    assert (y.stack_plies[2].dk, y.stack_plies[2].df) == (3.4, 0.02)
    assert default_thickness_plies(y) == ()
    copy = tmp_path / job.name
    shutil.copyfile(job, copy)
    cu = build_copper(load_board(copy, use_cache=False))
    shorts = _overlaps(cu)
    # 35 overlaps, all on the top layer; see docs/odbpp-import.md
    assert len(shorts) == 35 and {s[0] for s in shorts} == {1}
