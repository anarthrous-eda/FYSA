"""Cross-check FYSA's 2D line parameters against independent 2D field solvers.

    uv run python scripts/crosscheck_2d.py                  # FYSA against the stored references
    uv run python scripts/crosscheck_2d.py --js2d DIR       # re-run js-2d-fields, store its output
    uv run python scripts/crosscheck_2d.py --mmtl DIR       # re-run MMTL's bem, store its output

The reference solvers are third-party programs. They are NOT part of FYSA,
are not FYSA dependencies and are never copied into this repository: this
script only calls them where they are installed, and keeps the numbers they
print in ``tests/data/crosscheck/2d_<tool>.json``. Without the options it
compares FYSA with those stored numbers and prints the Markdown tables of
``docs/validation-crosscheck.md``.

* **js-2d-fields** (H. Forsten, GPL-3.0-or-later,
  https://github.com/Ttl/js_2d_fields): ``npm install js-2d-fields`` in an
  empty directory, then ``--js2d <that dir>/node_modules/js-2d-fields``. It
  has two solvers of its own, a quasi-static finite-difference one and a
  full-wave finite-element one that also solves the current inside the
  conductors; both are run.
* **MMTL / TNT** (Mayo Clinic SPPDG, GPL-2.0, https://mmtl.sourceforge.net):
  ``--mmtl`` is the directory holding the built ``bem`` program (boundary
  elements; lossless L and C only here).
What FYSA's numbers are: ``fysa_case`` asks FYSA for exactly what its
simulations use (``fysa.solver2d.board_xsec`` for Z0, effective Dk, L and C;
``fysa.sim.netcircuit.line_fns`` for R(f), the internal inductance and
G(f)), with copper roughness set to 0 so that only the smooth-conductor
loss is compared (the reference solvers use other roughness models).
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fysa.importers.altium.extract import (  # noqa: E402
    STACK_PLY_COPPER,
    STACK_PLY_DIELECTRIC,
    STACK_PLY_SOLDERMASK,
    RawStackPly,
    RawStackupLayer,
)
from fysa.sim.netcircuit import line_fns  # noqa: E402
from fysa.sim.settings import SimSettings  # noqa: E402
from fysa.solver2d.board_xsec import (  # noqa: E402
    build_trace_section,
    pair_impedance,
    trace_impedance,
)
from fysa.solver2d.lines import solve_lines  # noqa: E402
from fysa.stackup import Stackup, build_stackup  # noqa: E402

DATA = ROOT / "tests" / "data" / "crosscheck"
FREQS_HZ = (1e8, 1e9, 5e9, 1e10)
SIGMA_COPPER = 5.8e7           # S/m, as fysa.sim.loss.SIGMA_COPPER
PLANE_MM = 0.035               # reference plane copper

# Cross-sections, lengths in mm. ``h`` is the dielectric under the trace,
# ``h_top`` the dielectric over an inner trace (trace top to the upper plane);
# ``gap`` (edge to edge) makes it a pair. ``mask`` is (thickness, Dk, Df).
CASES: dict[str, dict] = {
    "ms_thin": {"kind": "microstrip", "w": 0.30, "t": 0.018, "h": 0.16, "dk": 4.2,
                 "df": 0.02, "note": "outer layer, 0.5 oz, t/h = 0.11"},
    "ms_thick": {"kind": "microstrip", "w": 0.15, "t": 0.035, "h": 0.10, "dk": 4.2,
                  "df": 0.02, "note": "outer layer, 1 oz on thin prepreg, t/h = 0.35"},
    "ms_wide": {"kind": "microstrip", "w": 1.50, "t": 0.035, "h": 0.80, "dk": 4.4,
                 "df": 0.02, "note": "two-layer board style, 0.8 mm core"},
    "ms_mask": {"kind": "microstrip", "w": 0.15, "t": 0.035, "h": 0.10, "dk": 4.2,
                 "df": 0.02, "mask": (0.020, 3.5, 0.025),
                 "note": "ms_thick under 20 um soldermask"},
    "sl_centred": {"kind": "stripline", "w": 0.15, "t": 0.018, "h": 0.20, "h_top": 0.20,
                    "dk": 4.2, "df": 0.02, "dk_top": 4.2, "df_top": 0.02,
                    "note": "inner layer midway between planes"},
    "sl_offset": {"kind": "stripline", "w": 0.12, "t": 0.035, "h": 0.10, "h_top": 0.40,
                   "dk": 4.5, "df": 0.015, "dk_top": 3.9, "df_top": 0.022,
                   "note": "inner layer 4x nearer one plane, core Dk 4.5 below, prepreg 3.9 above"},
    "ms_pair": {"kind": "microstrip", "w": 0.15, "t": 0.035, "h": 0.10, "dk": 4.2,
                 "df": 0.02, "gap": 0.15, "note": "edge-coupled outer pair"},
    "sl_pair": {"kind": "stripline", "w": 0.12, "t": 0.018, "h": 0.15, "h_top": 0.15,
                 "dk": 4.2, "df": 0.02, "dk_top": 4.2, "df_top": 0.02, "gap": 0.15,
                 "note": "edge-coupled inner pair, centred"},
}


# --- FYSA ------------------------------------------------------------------------------

def _row(lid: int, name: str, nxt: int, t: float, gap: float, dk: float | None,
         df: float | None) -> RawStackupLayer:
    return RawStackupLayer(layer_id=lid, name=name, copper_thickness_mm=t,
                           dielectric_thickness_mm=gap, next_layer_id=nxt, is_plane=False,
                           plane_net_name=None, mech_enabled=True, dielectric_dk=dk,
                           dielectric_df=df)


def case_stackup(case: dict) -> tuple[Stackup, int]:
    """FYSA's stackup for *case* and the id of the copper layer its trace is on."""
    from tests.design_builder import DesignBuilder
    cu, di = STACK_PLY_COPPER, STACK_PLY_DIELECTRIC
    if case["kind"] == "microstrip":
        rows = (_row(1, "Top", 32, case["t"], case["h"], case["dk"], case["df"]),
                _row(32, "Bottom", 0, PLANE_MM, 0.0, None, None))
        plies = [RawStackPly("Top", cu, case["t"], layer_id=1),
                 RawStackPly("Core", di, case["h"], case["dk"], case["df"]),
                 RawStackPly("Bottom", cu, PLANE_MM, layer_id=32)]
        if case.get("mask"):
            tm, dkm, dfm = case["mask"]
            plies.insert(0, RawStackPly("Top mask", STACK_PLY_SOLDERMASK, tm, dkm, dfm))
        lid = 1
    else:
        rows = (_row(1, "Top", 2, PLANE_MM, case["h_top"], case["dk_top"], case["df_top"]),
                _row(2, "Inner", 32, case["t"], case["h"], case["dk"], case["df"]),
                _row(32, "Bottom", 0, PLANE_MM, 0.0, None, None))
        plies = [RawStackPly("Top", cu, PLANE_MM, layer_id=1),
                 RawStackPly("Prepreg", di, case["h_top"], case["dk_top"], case["df_top"]),
                 RawStackPly("Inner", cu, case["t"], layer_id=2),
                 RawStackPly("Core", di, case["h"], case["dk"], case["df"]),
                 RawStackPly("Bottom", cu, PLANE_MM, layer_id=32)]
        lid = 2
    b = DesignBuilder(stackup=rows, plies=tuple(plies))
    return build_stackup(b.project()), lid


def alpha_db_per_m(f: float, r: float, l: float, g: float, c: float) -> float:
    """Attenuation of a line with these per-unit-length values: 8.686 Re(gamma),
    gamma = sqrt((R + jwL)(G + jwC)) (Pozar, Microwave Engineering, eq. 2.5)."""
    w = 2.0 * math.pi * f
    return float(8.685889638 * np.sqrt((r + 1j * w * l) * (g + 1j * w * c)).real)


def fysa_case(case: dict, freqs=FREQS_HZ, *, dispersion: bool = True) -> dict:
    """What FYSA's simulations use for *case*: lossless Z0, effective Dk, L
    and C, then R, L, G, C and the attenuation at each frequency (smooth
    copper), and for a pair the even / odd impedances and kL, kC (a pair is
    simulated without *dispersion*)."""
    st, lid = case_stackup(case)
    ti = trace_impedance(st, lid, case["w"])
    c = ti.c_pf_per_mm * 1e-9
    l = ti.z0 * ti.z0 * c
    out: dict = {"z0": ti.z0, "eps_eff": ti.eps_eff, "c": c, "l": l, "freqs": {}}
    # The field solver's own dielectric conductance at 1 GHz (each slab's Df
    # weighted by the field in it). The simulations do not use it: they take
    # the layer's Df times the whole capacitance (netcircuit._loss_fns).
    lp = solve_lines(build_trace_section(st, lid, (round(case["w"], 5),)).section)
    out["g_solver_1ghz"] = float(lp.G_per_omega[0, 0]) * 2.0 * math.pi * 1e9
    rf, gf = line_fns(st, lid, case["w"], l, c, ti.eps_eff,
                      SimSettings(roughness_um=0.0, dispersion=dispersion and not case.get("gap")))
    for f in freqs:
        w = 2.0 * math.pi * f
        r = complex(rf(np.array([f]))[0])
        g = complex(gf(np.array([f]))[0])
        lf, cf = l + r.imag / w, c + g.imag / w
        out["freqs"][f"{f:g}"] = {
            "r": r.real, "l": lf, "g": g.real, "c": cf,
            "alpha_db_m": alpha_db_per_m(f, r.real, lf, g.real, cf),
            "alpha_c_db_m": alpha_db_per_m(f, r.real, lf, 0.0, cf),
            "alpha_d_db_m": alpha_db_per_m(f, 0.0, lf, g.real, cf)}
    if case.get("gap"):
        p = pair_impedance(st, lid, case["w"], case["gap"])
        out.update(z_even=p.z_even, z_odd=p.z_odd, k_l=p.k_l, k_c=p.k_c)
    return out


# --- js-2d-fields ----------------------------------------------------------------------

JS2D_SETTINGS = {"tolerance": 0.002, "maxIterations": 16, "maxNodes": 200000}


def js2d_params(case: dict) -> dict:
    """The case in js-2d-fields' parameters (SI units; docs/package.md of
    that package). Its stripline height ``stripline_top_h`` runs from the
    trace's lower face to the upper plane, so it holds the trace thickness."""
    mm = 1e-3
    pair = bool(case.get("gap"))
    p: dict = {"w": case["w"] * mm, "h": case["h"] * mm, "t": case["t"] * mm,
               "er": case["dk"], "tand": case["df"], "sigma": SIGMA_COPPER, "rq": 0.0,
               "gnd_thickness": PLANE_MM * mm}
    if case["kind"] == "microstrip":
        p["type"] = "diff_microstrip" if pair else "microstrip"
        if case.get("mask"):
            tm, dkm, dfm = case["mask"]
            # FYSA's mask: mask Dk from the board surface to the mask's top
            # over the trace, right across the section (board_xsec.py).
            p.update(use_sm=True, sm_t_sub=(case["t"] + tm) * mm, sm_t_trace=tm * mm,
                     sm_t_side=tm * mm, sm_er=dkm, sm_tand=dfm)
    else:
        p["type"] = "diff_stripline" if pair else "stripline"
        p.update(stripline_top_h=(case["h_top"] + case["t"]) * mm, er_top=case["dk_top"],
                 tand_top=case["df_top"])
    if pair:
        p["trace_spacing"] = case["gap"] * mm
    return p


def run_js2d(lib: Path, cases: dict[str, dict], extra: dict[str, dict] | None = None) -> dict:
    node = shutil.which("node")
    if node is None:
        raise SystemExit("node is not on PATH")
    jobs = [{"name": n, "params": js2d_params(c), "freqs_hz": list(FREQS_HZ)}
            for n, c in cases.items()]
    for n, params in (extra or {}).items():
        jobs.append({"name": n, "params": params, "freqs_hz": list(FREQS_HZ)})
    with tempfile.TemporaryDirectory() as tmp:
        job = Path(tmp) / "job.json"
        job.write_text(json.dumps({"lib": str(lib), "cases": jobs, "settings": JS2D_SETTINGS}))
        res = subprocess.run([node, str(ROOT / "scripts" / "crosscheck_2d_js2d_runner.mjs"),
                              str(job)], capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


def js2d_extra_cases() -> dict[str, dict]:
    """Variants FYSA cannot draw, to size what its model leaves out: the
    ``ms_mask`` trace under a truly conformal mask (20 um on the board, on the
    trace top and on its sides) instead of FYSA's flat-topped fill."""
    p = js2d_params(CASES["ms_mask"])
    tm = CASES["ms_mask"]["mask"][0] * 1e-3
    return {"ms_mask_conformal": {**p, "sm_t_sub": tm, "sm_t_trace": tm, "sm_t_side": tm}}


def _sig(x, n: int = 6):
    if isinstance(x, float):
        return float(f"{x:.{n}g}")
    if isinstance(x, dict):
        return {k: _sig(v, n) for k, v in x.items()}
    if isinstance(x, list):
        return [_sig(v, n) for v in x]
    return x


def js2d_reference(raw: dict) -> dict:
    """The stored reference: per case and backend, the same quantities as
    :func:`fysa_case`. js-2d-fields reports the two modes of a pair; the
    pair's L and C matrices follow from them (even = L11 + L12, odd =
    L11 - L12, the lossless external inductance; C likewise)."""
    out: dict = {"tool": raw["tool"], "version": raw["version"], "settings": raw["settings"],
                 "source": "https://github.com/Ttl/js_2d_fields (GPL-3.0-or-later)",
                 "cases": {}}
    for name, backends in raw["cases"].items():
        entry: dict = {}
        for backend, b in backends.items():
            e: dict = {"mesh": b["mesh"], "passes": b["passes"], "stop": b["stop"],
                       "certificate_error": b["certificate_error"], "seconds": b["seconds"],
                       "warnings": b["warnings"], "freqs": {}}
            for fkey, r in b["freqs"].items():
                f = float(fkey)
                modes = r["modes"]
                if len(modes) == 1:
                    m = modes[0]
                    if f == 1e9:
                        e.update(z0=math.sqrt(m["l_external"] / m["c"]),
                                 eps_eff=m["c"] / m["c0"], c=m["c"], l=m["l_external"])
                    e["freqs"][f"{f:g}"] = {
                        "r": m["r"], "l": m["l"], "g": m["g"], "c": m["c"],
                        "alpha_db_m": alpha_db_per_m(f, m["r"], m["l"], m["g"], m["c"]),
                        "alpha_c_db_m": m["alpha_c_db_m"], "alpha_d_db_m": m["alpha_d_db_m"]}
                else:
                    ev = next(m for m in modes if m["mode"] == "even")
                    od = next(m for m in modes if m["mode"] == "odd")
                    mat = r["matrix"]
                    if f == 1e9:
                        l11 = (ev["l_external"] + od["l_external"]) / 2
                        l12 = (ev["l_external"] - od["l_external"]) / 2
                        c11 = (ev["c"] + od["c"]) / 2
                        c12 = (od["c"] - ev["c"]) / 2
                        e.update(z_even=math.sqrt(ev["l_external"] / ev["c"]),
                                 z_odd=math.sqrt(od["l_external"] / od["c"]),
                                 k_l=l12 / l11, k_c=c12 / c11)
                    e["freqs"][f"{f:g}"] = {
                        "r11": mat["R"][0][0], "r12": mat["R"][0][1],
                        "r_even": ev["r"], "r_odd": od["r"],
                        "alpha_even_db_m": ev["alpha_c_db_m"] + ev["alpha_d_db_m"],
                        "alpha_odd_db_m": od["alpha_c_db_m"] + od["alpha_d_db_m"]}
            entry[backend] = e
        out["cases"][name] = entry
    return _sig(out)


# --- MMTL bem --------------------------------------------------------------------------

MMTL_SEGMENTS = 160            # boundary elements per conductor contour / plane


def mmtl_xsctn(case: dict) -> str:
    """The case as an MMTL cross-section file (lengths in mm), one attribute
    per line as its reader wants. MMTL stacks layers upward from a ground
    plane; rectangle conductors sit on the stack built so far, inside the
    dielectric layer that follows them."""
    pair = bool(case.get("gap"))
    w, t = case["w"], case["t"]
    out = ["package require csdl", "", 'set _title "FYSA cross-check"',
           'set ::Stackup::couplingLength "0.0254"', 'set ::Stackup::riseTime "25"',
           'set ::Stackup::frequency "1e9"', 'set ::Stackup::defaultLengthUnits "mm"',
           f"set CSEG {MMTL_SEGMENTS}", f"set DSEG {MMTL_SEGMENTS}", ""]

    def item(kind: str, name: str, **attrs: object) -> None:
        out.append(f"{kind} {name}  \\")
        out.append(" \\\n".join(f"\t -{k} {v}" for k, v in attrs.items()))

    def layer(name: str, thickness: float, dk: float) -> None:
        item("DielectricLayer", name, thickness=thickness, lossTangent=0.0, permittivity=dk,
             permeability=1.0, yOffset=0.0, xOffset=0.0)

    item("GroundPlane", "ground", thickness=PLANE_MM, yOffset=0.0, xOffset=0.0)
    layer("core", case["h"], case["dk"])
    item("RectangleConductors", "c", width=w, pitch=w + case.get("gap", 0.0),
         conductivity="5.8e7S/m", height=t, number=2 if pair else 1, yOffset=0, xOffset=0)
    if case["kind"] == "stripline":
        layer("prepreg", case["h_top"] + t, case["dk_top"])
        item("GroundPlane", "top", thickness=PLANE_MM, yOffset=0.0, xOffset=0.0)
    elif case.get("mask"):
        tm, dkm, _dfm = case["mask"]
        layer("mask", t + tm, dkm)
    return "\n".join(out) + "\n"


def parse_mmtl(text: str) -> dict:
    """B (capacitance) and L matrices from a bem ``.result`` file."""
    def block(title: str) -> dict[tuple[str, str], float]:
        vals: dict[tuple[str, str], float] = {}
        seen = False
        for line in text.splitlines():
            if line.strip().startswith(title):
                seen = True
                continue
            if seen:
                s = line.strip()
                if s.startswith(("B(", "L(")) and "=" in s:
                    key, val = s.split("=")
                    a, b = key[key.index("(") + 1:key.index(")")].split(",")
                    vals[(a.strip().lstrip(":"), b.strip().lstrip(":"))] = float(val.split()[0])
                elif vals and not s:
                    break
        return vals
    return {"B": block("Mutual and Self Electrostatic Induction"),
            "L": block("Mutual and Self Inductance")}


def _mmtl_once(bem: Path, case: dict, segments: int) -> dict:
    global MMTL_SEGMENTS
    keep, MMTL_SEGMENTS = MMTL_SEGMENTS, segments
    try:
        text = mmtl_xsctn(case)
    finally:
        MMTL_SEGMENTS = keep
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "case.xsctn").write_text(text)
        subprocess.run([str(bem), "case", str(segments), str(segments)], cwd=tmp,
                       capture_output=True, text=True, check=True, timeout=600)
        m = parse_mmtl((Path(tmp) / "case.result").read_text())
    names = sorted({k[0] for k in m["L"]})
    cm = np.array([[m["B"][(a, b)] for b in names] for a in names])
    lm = np.array([[m["L"][(a, b)] for b in names] for a in names])
    e: dict = {"c": float(cm[0, 0]), "l": float(lm[0, 0])}
    if len(names) == 1:
        e.update(z0=math.sqrt(lm[0, 0] / cm[0, 0]),
                 eps_eff=float(lm[0, 0] * cm[0, 0]) * 299792458.0 ** 2)
    else:
        e.update(z_even=math.sqrt((lm[0, 0] + lm[0, 1]) / (cm[0, 0] + cm[0, 1])),
                 z_odd=math.sqrt((lm[0, 0] - lm[0, 1]) / (cm[0, 0] - cm[0, 1])),
                 k_l=float(lm[0, 1] / lm[0, 0]), k_c=float(abs(cm[0, 1]) / cm[0, 0]))
    return e


def run_mmtl(bem_dir: Path, cases: dict[str, dict]) -> dict:
    """Each case at :data:`MMTL_SEGMENTS` boundary elements, and at half
    that many under ``half_segments`` (the change between the two shows how
    far the result has settled)."""
    bem = bem_dir / "bem"
    if not bem.exists():
        raise SystemExit(f"{bem} not found")
    out: dict = {"tool": "MMTL bem", "source": "https://mmtl.sourceforge.net (GPL-2.0-or-later)",
                 "settings": {"cseg": MMTL_SEGMENTS, "dseg": MMTL_SEGMENTS}, "cases": {}}
    for name, case in cases.items():
        e = _mmtl_once(bem, case, MMTL_SEGMENTS)
        e["half_segments"] = _mmtl_once(bem, case, MMTL_SEGMENTS // 2)
        out["cases"][name] = e
    return _sig(out)


# --- report ----------------------------------------------------------------------------

def _pct(a: float, b: float) -> str:
    return f"{100.0 * (a / b - 1.0):+.1f} %"


def load(tool: str) -> dict | None:
    p = DATA / f"2d_{tool}.json"
    return json.loads(p.read_text()) if p.exists() else None


def report(full: bool = False) -> str:
    js = load("js2d")
    mm = load("mmtl")
    fy = {n: fysa_case(c) for n, c in CASES.items()}
    rows: list[str] = []
    rows.append("| Case | Quantity | FYSA | js-2d-fields QS | js-2d-fields full-wave | MMTL bem "
                "| FYSA vs QS | FYSA vs full-wave | FYSA vs MMTL |")
    rows.append("|---|---|---|---|---|---|---|---|---|")
    quantities = (("z0", "Z0 (ohm)", "{:.2f}"), ("eps_eff", "eff. Dk", "{:.3f}"),
                  ("z_even", "Z even (ohm)", "{:.2f}"), ("z_odd", "Z odd (ohm)", "{:.2f}"),
                  ("k_l", "kL", "{:.4f}"), ("k_c", "kC", "{:.4f}"))
    for name, f in fy.items():
        for key, label, fmt in quantities:
            if key not in f or (key in ("z0", "eps_eff") and "z_even" in f):
                continue
            cells, diffs = [], []
            for ref in (js and js["cases"][name]["quasistatic"],
                        js and js["cases"][name]["fullwave"],
                        mm and mm["cases"].get(name)):
                if ref and key in ref:
                    cells.append(fmt.format(ref[key]))
                    diffs.append(_pct(f[key], ref[key]))
                else:
                    cells.append("-")
                    diffs.append("-")
            rows.append(f"| {name} | {label} | {fmt.format(f[key])} | " + " | ".join(cells)
                        + " | " + " | ".join(diffs) + " |")
    out = ["### Lossless values", "", *rows, ""]
    if js:
        rows = ["| Case | f (GHz) | Quantity | FYSA | js-2d-fields QS | js-2d-fields full-wave "
                "| FYSA vs QS | FYSA vs full-wave |", "|---|---|---|---|---|---|---|---|"]
        for name, f in fy.items():
            if "z_even" in f:
                continue
            for fk, fv in f["freqs"].items():
                q = js["cases"][name]["quasistatic"]["freqs"][fk]
                w = js["cases"][name]["fullwave"]["freqs"][fk]
                for key, label, fmt, scale in (
                        ("r", "R (ohm/m)", "{:.2f}", 1.0), ("g", "G (mS/m)", "{:.3f}", 1e3),
                        ("l", "L (nH/m)", "{:.1f}", 1e9), ("c", "C (pF/m)", "{:.2f}", 1e12),
                        ("alpha_db_m", "loss (dB/m)", "{:.2f}", 1.0)):
                    rows.append(
                        f"| {name} | {float(fk) / 1e9:g} | {label} | "
                        f"{fmt.format(fv[key] * scale)} | {fmt.format(q[key] * scale)} | "
                        f"{fmt.format(w[key] * scale)} | {_pct(fv[key], q[key])} | "
                        f"{_pct(fv[key], w[key])} |")
        if full:
            out += ["### Frequency-dependent values (smooth copper), every quantity", "",
                    *rows, ""]
        rows = ["| Case | f (GHz) | R FYSA (ohm/m) | R full-wave | R diff | loss FYSA (dB/m) "
                "| loss full-wave | loss diff | loss QS | loss diff to QS |",
                "|---|---|---|---|---|---|---|---|---|---|"]
        for name, f in fy.items():
            if "z_even" in f:
                continue
            for fk, fv in f["freqs"].items():
                q = js["cases"][name]["quasistatic"]["freqs"][fk]
                w = js["cases"][name]["fullwave"]["freqs"][fk]
                rows.append(
                    f"| {name} | {float(fk) / 1e9:g} | {fv['r']:.2f} | {w['r']:.2f} | "
                    f"{_pct(fv['r'], w['r'])} | {fv['alpha_db_m']:.2f} | {w['alpha_db_m']:.2f} | "
                    f"{_pct(fv['alpha_db_m'], w['alpha_db_m'])} | {q['alpha_db_m']:.2f} | "
                    f"{_pct(fv['alpha_db_m'], q['alpha_db_m'])} |")
        out += ["### Resistance and loss (smooth copper)", "", *rows, ""]
        rows = ["| Case | G used by FYSA's simulations (mS/m) | G from FYSA's field solver "
                "| js-2d-fields QS | simulations vs QS | field solver vs QS |",
                "|---|---|---|---|---|---|"]
        for name, f in fy.items():
            if "z_even" in f:
                continue
            q = js["cases"][name]["quasistatic"]["freqs"]["1e+09"]["g"]
            used = f["freqs"]["1e+09"]["g"]
            rows.append(f"| {name} | {used * 1e3:.3f} | {f['g_solver_1ghz'] * 1e3:.3f} | "
                        f"{q * 1e3:.3f} | {_pct(used, q)} | {_pct(f['g_solver_1ghz'], q)} |")
        out += ["### Dielectric conductance at 1 GHz, two ways", "", *rows, ""]
        rows = ["| Pair | f (GHz) | FYSA R per line (ohm/m) | full-wave R11 | R odd | R even "
                "| FYSA vs R odd | FYSA vs R even |", "|---|---|---|---|---|---|---|---|"]
        for name, f in fy.items():
            if "z_even" not in f:
                continue
            for fk, fv in f["freqs"].items():
                w = js["cases"][name]["fullwave"]["freqs"][fk]
                rows.append(f"| {name} | {float(fk) / 1e9:g} | {fv['r']:.2f} | {w['r11']:.2f} | "
                            f"{w['r_odd']:.2f} | {w['r_even']:.2f} | "
                            f"{_pct(fv['r'], w['r_odd'])} | {_pct(fv['r'], w['r_even'])} |")
        out += ["### Resistance of a coupled pair (proximity effect)", "", *rows, ""]
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--js2d", type=Path, help="installed js-2d-fields package directory")
    ap.add_argument("--mmtl", type=Path, help="directory holding MMTL's built bem program")
    ap.add_argument("--full", action="store_true",
                    help="also print R, L, G and C at every frequency")
    args = ap.parse_args()
    DATA.mkdir(parents=True, exist_ok=True)
    if args.js2d:
        raw = run_js2d(args.js2d, CASES, js2d_extra_cases())
        (DATA / "2d_js2d.json").write_text(json.dumps(js2d_reference(raw), indent=1) + "\n")
    if args.mmtl:
        (DATA / "2d_mmtl.json").write_text(
            json.dumps(run_mmtl(args.mmtl, CASES), indent=1) + "\n")
    print(report(args.full))


if __name__ == "__main__":
    main()
