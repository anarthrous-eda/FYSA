"""Write openEMS's model file, run the program and follow it.

The file format is openEMS's own XML ("openEMS <FDTD_XML_FILE>", its usage
line); the element names and attributes were read off files written by
openEMS's Python interface and off CSXCAD's reader. Only what release
v0.37.0 understands is used. openEMS is started as a separate program; no
part of it is loaded into FYSA.
"""
from __future__ import annotations

import math
import os
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import quoteattr

import numpy as np
import shapely
from shapely.geometry import Polygon, box
from shapely.geometry.polygon import orient

from fysa.solver3d.mesh import SQUARE, Grid
from fysa.solver3d.model import LinePort, LumpedPort, Model3D, Port

EPS0 = 8.8541878128e-12
#: Frequency the dielectric loss is right at: openEMS's plain material has a
#: fixed conductivity, so its loss tangent falls as 1/f from there.
F_LOSS_HZ = 5e9
MODEL_FILE = "model.xml"
LOG_FILE = "openems.log"


class SolverError(RuntimeError):
    """The solver could not be run, or did not finish properly."""


class Cancelled(SolverError):
    """Stopped by the user."""


# --- the model file ----------------------------------------------------------------

def _p(tag: str, x: float, y: float, z: float) -> str:
    return f'<{tag} X="{x:.7g}" Y="{y:.7g}" Z="{z:.7g}"/>'


def _box(a, b, priority: int = 0) -> str:
    return f'<Box Priority="{priority}">{_p("P1", *a)}{_p("P2", *b)}</Box>'


def _polygon(ring, z: float, priority: int) -> str:
    pts = list(ring.coords)[:-1]
    vs = "".join(f'<Vertex X1="{x:.7g}" X2="{y:.7g}"/>' for x, y in pts)
    return (f'<Polygon Priority="{priority}" Elevation="{z:.7g}" NormDir="2" '
            f'QtyVertices="{len(pts)}">{vs}</Polygon>')


def _polygons(geom) -> list[Polygon]:
    return [orient(q) for q in getattr(geom, "geoms", [geom])
            if isinstance(q, Polygon) and not q.is_empty and q.area > 1e-8]


def _prop(tag: str, i: int, name: str, attrs: str, prims: list[str], tail: str = "") -> str:
    return (f'<{tag} ID="{i}" Name={quoteattr(name)} {attrs}>'
            f'<Primitives>{"".join(prims)}</Primitives>{tail}</{tag}>')


def _material(i: int, name: str, dk: float, kappa: float, prims: list[str]) -> str:
    return _prop("Material", i, name, 'Isotropy="1"', prims,
                 f'<Property Epsilon="{dk:.7g}" Mue="1" Kappa="{kappa:.7g}" Sigma="0"/>')


def port_probes(m: Model3D, g: Grid, p: Port) -> dict:
    """Where port *p*'s probes sit: grid lines and the heights between."""
    if isinstance(p, LumpedPort):
        return {"z": (p.z, p.z_ref)}
    lines = (g.x, g.y)[p.axis]
    at = (p.x, p.y)[p.axis] + p.sign * m.ref_mm
    i = int(np.argmin(np.abs(lines - at)))
    # Travelling into the structure: from the outer line inwards.
    u = [float(lines[i + p.sign * k]) for k in (1, 0, -1)]
    return {"u": u, "i": [(u[0] + u[1]) / 2, (u[1] + u[2]) / 2]}


def drawn_shape(shape, m: Model3D, g: Grid):
    """A sheet's copper as it is drawn on the grid. The field at a sheet's
    edge makes the copper act about a third of a cell larger than the cells
    it fills. Trace and slot edges get grid lines that allow for it
    (:mod:`fysa.solver3d.mesh`); round pads and openings can't, so their
    copper is drawn a third of a cell smaller instead."""
    d = g.fine_mm / 3
    small = shape.buffer(-d)
    x0, y0, x1, y1 = shape.bounds if not shape.is_empty else (0.0,) * 4
    keep = [box(p - 1.01 * d, y0, p + 1.01 * d, y1) if a == 0 else
            box(x0, p - 1.01 * d, x1, p + 1.01 * d) for a, p, _side in m.edges]
    if not keep:
        return small
    return shapely.union_all([small, shapely.union_all(keep).intersection(shape)])


def model_xml(m: Model3D, g: Grid, excite: int, *, end_db: float = 40.0,
              max_steps: int = 300_000) -> str:
    """openEMS's input for *m* driven at port number *excite*."""
    x0, x1, y0, y1 = g.x[0], g.x[-1], g.y[0], g.y[-1]
    props: list[str] = []

    def add(fn, *a) -> None:
        props.append(fn(a[0], len(props), *a[1:]) if fn is _prop else fn(len(props), *a))

    for k, s in enumerate(m.slabs):
        kappa = 2 * math.pi * F_LOSS_HZ * EPS0 * s.dk * s.df if m.losses else 0.0
        add(_material, f"dielectric{k}", s.dk, kappa,
            [_box((x0, y0, s.z0), (x1, y1, s.z1))])
    # Openings are drawn as dielectric of higher priority, islands in them as
    # copper of higher priority still: openEMS polygons have no holes.
    solid = list(m.barrels)
    add(_prop, "Metal", "barrels", "", [
        _box((b.x - a, b.y - a, b.z0), (b.x + a, b.y + a, b.z1), 60)
        for b in solid for a in [SQUARE * b.radius + 1e-6]])
    for sh in m.sheets:
        copper: list[str] = []
        holes: list[str] = []
        polys = sorted(_polygons(drawn_shape(sh.shape, m, g)),
                       key=lambda q: -Polygon(q.exterior).area)
        for q in polys:
            depth = sum(1 for o in polys if o is not q
                        and Polygon(o.exterior).area > Polygon(q.exterior).area
                        and Polygon(o.exterior).contains(q.representative_point()))
            copper.append(_polygon(q.exterior, sh.z, 10 + 2 * depth))
            holes += [_polygon(h, sh.z, 11 + 2 * depth) for h in q.interiors]
        for p in m.ports:
            if isinstance(p, LinePort) and p.layer_id == sh.layer_id:
                end = (x0, x1)[p.sign > 0] if p.axis == 0 else (y0, y1)[p.sign > 0]
                a = [p.x, p.y, sh.z]
                b = [p.x, p.y, sh.z]
                b[p.axis] = end
                a[1 - p.axis] -= p.width / 2
                b[1 - p.axis] += p.width / 2
                copper.append(_box(a, b, 50))
        if copper:
            if m.losses:
                add(_prop, "ConductingSheet", f"copper_{sh.name}",
                    f'Conductivity="{m.sigma:.7g}" Thickness="{sh.thickness_mm * 1e-3:.7g}"',
                    copper)
            else:
                add(_prop, "Metal", f"copper_{sh.name}", "", copper)
        if holes:
            dk = next((s.dk for s in m.slabs if s.z0 - 1e-9 <= sh.z <= s.z1 + 1e-9), 1.0)
            add(_material, f"opening_{sh.name}", dk, 0.0, holes)

    def probe(name: str, kind: int, weight: float, normal: int, a, b) -> None:
        add(_prop, "ProbeBox", name, f'Number="0" Type="{kind}" Weight="{weight:g}" '
            f'NormDir="{normal}" StartTime="0" StopTime="0"', [_box(a, b)])

    for n, p in enumerate(m.ports):
        pr = port_probes(m, g, p)
        if isinstance(p, LumpedPort):
            zm = (p.z + p.z_ref) / 2
            top, bot = (p.x, p.y, p.z), (p.x, p.y, p.z_ref)
            add(_prop, "LumpedElement", f"r{n}",
                f'Direction="2" Caps="1" R="{p.r_ohm:g}"', [_box(bot, top, 5)])
            probe(f"u{n}", 0, 1.0, -1, top, bot)
            probe(f"i{n}", 1, 1.0 if p.z > p.z_ref else -1.0, 2, (p.x, p.y, zm), (p.x, p.y, zm))
            if n == excite:
                add(_prop, "Excitation", "drive", 'Number="0" Enabled="1" Frequency="0" '
                    'Delay="0" Type="0" Excite="0,0,1" PropDir="0,0,0"', [_box(bot, top, 5)],
                    '<Weight X="1" Y="1" Z="1"/>')
            continue
        for k, at in enumerate(pr["u"]):
            for r, zr in enumerate(p.refs):
                a = [p.x, p.y, p.z]
                b = [p.x, p.y, zr]
                a[p.axis] = b[p.axis] = at
                probe(f"u{n}_{k}_{r}", 0, 1.0, -1, a, b)
        for k, at in enumerate(pr["i"]):
            a = [p.x, p.y, p.z]
            b = [p.x, p.y, p.z]
            a[p.axis] = b[p.axis] = at
            a[1 - p.axis] -= p.width / 2
            b[1 - p.axis] += p.width / 2
            probe(f"i{n}_{k}", 1, float(-p.sign), p.axis, a, b)
        if n == excite:
            lines = (g.x, g.y)[p.axis]
            feed = float(lines[9] if p.sign < 0 else lines[-10])
            for zr in p.refs:
                a = [p.x, p.y, p.z]
                b = [p.x, p.y, zr]
                a[p.axis] = b[p.axis] = feed
                a[1 - p.axis] -= p.width / 2
                b[1 - p.axis] += p.width / 2
                add(_prop, "Excitation", f"drive{zr:.4g}",
                    'Number="0" Enabled="1" Frequency="0" Delay="0" Type="0" '
                    f'Excite="0,0,{1 if zr > p.z else -1}" PropDir="0,0,0"', [_box(a, b, 5)],
                    '<Weight X="1" Y="1" Z="1"/>')

    def axis(tag: str, a: np.ndarray) -> str:
        return f'<{tag} Qty="{len(a)}">' + ",".join(f"{v:.9g}" for v in a) + f"</{tag}>"

    f = m.f_max_hz / 2
    pml = " ".join(f'{k}="PML_8"' for k in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax"))
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<openEMS>'
        f'<FDTD NumberOfTimesteps="{max_steps}" endCriteria="{10 ** (-end_db / 10):.4g}" '
        'OverSampling="4" TimeStepMethod="3">'
        f'<Excitation Type="0" f0="{f:.7g}" fc="{f:.7g}"/><BoundaryCond {pml}/></FDTD>\n'
        '<ContinuousStructure CoordSystem="0">'
        '<RectilinearGrid DeltaUnit="0.001" CoordSystem="0">'
        f'{axis("XLines", g.x)}{axis("YLines", g.y)}{axis("ZLines", g.z)}</RectilinearGrid>'
        '<BackgroundMaterial Epsilon="1" Mue="1" Kappa="0" Sigma="0"/><ParameterSet/>\n'
        '<Properties>' + "\n".join(props) +
        '</Properties></ContinuousStructure></openEMS>\n')


# --- running it --------------------------------------------------------------------

@dataclass
class RunStats:
    wall_s: float
    timestep_s: float = 0.0
    steps: int = 0
    speed_mcells: float = 0.0
    final_db: float = 0.0
    converged: bool = True


_STEP = re.compile(r"Timestep:\s*(\d+).*?Speed:\s*([\d.eE+-]+)\s*MC/s.*?\(-?\s*([\d.]+)\s*dB\)")


#: A run is over when every port's voltage has stayed below this share of the
#: largest one for ``QUIET_S``. openEMS's own test, the energy left in the box,
#: can hang: charge left on a plane that nothing discharges is energy that
#: never decays, though no port sees it.
QUIET = 1e-3
QUIET_S = 60e-12


def ports_quiet(folder: Path) -> bool:
    """Whether the voltage records written so far have died away."""
    peak, late, t_end = 0.0, 0.0, 0.0
    for p in folder.glob("u*"):
        try:
            a = np.loadtxt(p, comments="%", ndmin=2)
        except (OSError, ValueError):               # being written just now
            return False
        if a.shape[0] < 20 or a.shape[1] < 2:
            return False
        t, v = a[:, 0], np.abs(a[:, 1])
        k = int(np.argmax(v))
        if v[k] > peak:
            peak, t_end = float(v[k]), float(t[k])
        if t[-1] - t[0] < 3 * QUIET_S:
            return False
        late = max(late, float(np.max(v[t > t[-1] - QUIET_S])))
        if t[-1] < t_end + 2 * QUIET_S:
            return False
    return peak > 0 and late < QUIET * peak


def spawn_kwargs() -> dict:
    if sys.platform == "win32":                     # no console window, below normal priority
        return {"creationflags": 0x08000000 | 0x00004000}
    return {"start_new_session": True}


def run_openems(exe: Path, folder: Path, xml: str, *, threads: int = 0, end_db: float = 40.0,
                progress: Callable[[float], None] | None = None,
                cancel: threading.Event | None = None, timeout_s: float = 3600.0,
                expected_s: float = 0.0, stepping: threading.Event | None = None,
                field_run: bool = False) -> RunStats:
    """Run *xml* in *folder*. *progress* gets 0..1, from how far the energy
    in the box has decayed towards *end_db*, and from the time gone by when
    *expected_s* is given: openEMS itself reports only every few seconds. The
    two are not in order; the caller keeps the larger. *stepping* is set when
    the set-up is over. A field run needs all its dumps, even after waves
    leave the ports."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ABORT").unlink(missing_ok=True)
    (folder / MODEL_FILE).write_text(xml, encoding="utf-8")
    cmd = [str(exe), MODEL_FILE]
    if not field_run:
        cmd.append("--disable-dumps")
    cmd += ["--engine=multithreaded", "--exact-endcriteria"]
    if threads:
        cmd.append(f"--numThreads={threads}")
    t0 = time.monotonic()
    try:
        proc = subprocess.Popen(cmd, cwd=folder, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                                encoding="utf-8", errors="replace", env=program_env(exe),
                                **spawn_kwargs())
    except OSError as e:
        raise SolverError(f"openEMS could not be started ({exe}): {e}") from e
    done = threading.Event()
    stop_reason: list[str] = []

    def watch() -> None:
        looked = time.monotonic()
        told = False
        while not done.wait(0.2):
            if stepping is not None and not stepping.is_set() and any(folder.glob("u*")):
                stepping.set()                       # the first record is there
            if progress is not None and expected_s > 0:
                # Slows down as it nears the end, so a run that takes longer
                # than expected still moves and never reads as finished.
                gone = time.monotonic() - t0
                progress(0.95 * (1.0 - math.exp(-1.5 * gone / expected_s)))
            if not field_run and not told and time.monotonic() - looked > 1.0:
                looked = time.monotonic()
                if ports_quiet(folder):
                    # openEMS ends a run in good order when it finds this file.
                    (folder / "ABORT").write_text("", encoding="utf-8")
                    told = True
            if cancel is not None and cancel.is_set():
                stop_reason.append("cancel")
            elif time.monotonic() - t0 > timeout_s:
                stop_reason.append("timeout")
            else:
                continue
            proc.kill()
            return
    threading.Thread(target=watch, daemon=True).start()
    st = RunStats(0.0)
    log: list[str] = []
    try:
        assert proc.stdout is not None
        with proc.stdout:
            for line in proc.stdout:
                log.append(line)
                if (k := _STEP.search(line)):
                    st.steps, st.speed_mcells = int(k[1]), float(k[2])
                    st.final_db = float(k[3])
                    if progress is not None:
                        progress(min(st.final_db / end_db, 0.99))
        code = proc.wait()
    finally:
        done.set()
    text = "".join(log)
    (folder / LOG_FILE).write_text(text, encoding="utf-8")
    if stop_reason:
        if stop_reason[0] == "cancel":
            raise Cancelled("The 3D solve was stopped.")
        raise SolverError(f"The 3D solve took longer than {timeout_s / 60:.0f} minutes.")
    if code != 0:
        raise SolverError(f"openEMS stopped with code {code}: {_last_words(text)}")
    if (k := re.search(r"timestep is:\s*([\d.eE+-]+)\s*s", text)):
        st.timestep_s = float(k[1])
    if (k := re.search(r"Time for (\d+) iterations", text)):
        st.steps = int(k[1])
    if (k := re.search(r"Speed:\s*([\d.eE+-]+)\s*MCells/s", text)):
        st.speed_mcells = float(k[1])
    st.converged = "Max. number of timesteps was reached" not in text or 'file "ABORT"' in text
    st.wall_s = time.monotonic() - t0
    if progress is not None:
        progress(1.0)
    return st


def program_env(exe: Path) -> dict[str, str]:
    """The program's own folder first on the search path (its DLLs)."""
    env = dict(os.environ)
    env["PATH"] = str(exe.parent) + os.pathsep + env.get("PATH", "")
    return env


def _last_words(text: str) -> str:
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    return " / ".join(lines[-3:])[-400:] or "no output"


def read_probe(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """``(time s, value)`` of a probe file openEMS wrote."""
    if not path.is_file():
        raise SolverError(f"openEMS left no record {path.name}.")
    a = np.loadtxt(path, comments="%", ndmin=2)
    if a.shape[0] < 2 or a.shape[1] < 2:
        raise SolverError(f"openEMS's record {path.name} is empty.")
    return a[:, 0], a[:, 1]
