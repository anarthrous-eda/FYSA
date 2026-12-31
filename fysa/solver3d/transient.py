"""One driven openEMS run, recording the E and H fields and virtual probes.

This is independent of the de-embedded S-parameter solve. In particular a
finite coupon ends at its real edges and has lumped source and load ports.
An ordinary board cutout retains the 3D solver's matched feed extensions.
"""
from __future__ import annotations

import math
import tempfile
import threading
import xml.etree.ElementTree as ET
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from shapely.geometry import Point, box

from fysa.solver3d._vtr import read_vtr
from fysa.solver3d.mesh import Grid, MeshSettings, build_grid
from fysa.solver3d.model import Barrel, LinePort, LumpedPort, Model3D, Sheet, Slab
from fysa.solver3d.openems import Cancelled, SolverError, model_xml, read_probe, run_openems
from fysa.solver3d.solve import QUALITY

if TYPE_CHECKING:
    from fysa.transient import Transition

#: Both fields together, float32, excluding the probes and coordinate axes.
_MAX_BYTES = 192 * 1024**2
#: openEMS's f0=0 Gaussian is exp(-(2*pi*fc*t/3 - 3)^2). Choose fc by
#: setting the time from 10% to 90% on its leading edge.
_GAUSSIAN = 3 / (2 * math.pi) * (math.sqrt(math.log(10)) - math.sqrt(math.log(10 / 9)))


@dataclass(frozen=True)
class ProbeHistory:
    """Probe records before decimation to field frames."""
    times_s: np.ndarray
    volts: dict[str, np.ndarray]
    amps: dict[str, np.ndarray]


@dataclass(frozen=True)
class FieldMovie:
    """Vectors in V/m and A/m as (time, z, y, x, component), and voltages
    on the same time axis. Coordinates are in the model frame, in mm."""
    times_s: np.ndarray
    x_mm: np.ndarray
    y_mm: np.ndarray
    z_mm: np.ndarray
    e: np.ndarray
    h: np.ndarray
    probes: dict[str, np.ndarray]
    notes: tuple[str, ...] = ()
    currents: dict[str, np.ndarray] = field(default_factory=dict)
    history: ProbeHistory | None = None
    # One-sided PEC reconstruction coefficients keyed by (adjacent z index,
    # outward normal). Nodal dumps have no such cell-centre stencil.
    surface_weights: dict[tuple[int, int], float] = field(default_factory=dict)


@dataclass(frozen=True)
class _Fixture(Model3D):
    caps: tuple[tuple[float, float, float, float, float], ...] = ()


def build_fixture(transition: Transition) -> Model3D:
    """Four layers, two inner planes and an L1-to-L4 via. Coordinates are
    from the lower left of the bottom layer. Traces are LinePorts, as for a
    via extracted from Board. Return posts connect only the inner planes."""
    t = transition
    t.validate()
    w, h, x, y = t.width_mm, t.height_mm, t.x_mm, t.y_mm
    clearance = max(t.antipad_mm, t.pad_mm, t.trace_mm) / 2
    if not (clearance < x < w - clearance and clearance < y < h - clearance):
        raise SolverError("The signal via, pads and trace must fit inside the coupon.")
    for sx, sy in t.stitches:
        r = t.drill_mm / 2
        if not (r < sx < w - r and r < sy < h - r
                and math.hypot(sx - x, sy - y) > t.antipad_mm / 2 + r):
            raise SolverError("Each return via needs clearance from the antipad and board edges.")
    zb = t.bottom_mm
    za = zb + t.gap_mm
    top = za + t.top_mm
    pad = Point(x, y).buffer(t.pad_mm / 2)
    plane = box(0, 0, w, h).difference(Point(x, y).buffer(t.antipad_mm / 2))
    sheets = (Sheet(1, "Top", top, pad), Sheet(2, f"L2 {t.ref_a}", za, plane),
              Sheet(3, f"L3 {t.ref_b}", zb, plane), Sheet(4, "Bottom", 0., pad))
    slabs = tuple(Slab(a, b, t.dk, t.tan_d) for a, b in ((0., zb), (zb, za), (za, top)))
    posts = [Barrel(x, y, t.drill_mm / 2, 0., top, True)]
    posts += [Barrel(sx, sy, t.drill_mm / 2, zb, za) for sx, sy in t.stitches]
    ports = (LinePort("Top", "Signal", 1, x, y, 0, -1, t.trace_mm, top, (za,)),
             LinePort("Bottom", "Signal", 4, x, y, 0, 1, t.trace_mm, 0., (zb,)))
    ref = min(1.5, 0.5 * min(x, w - x))
    return _Fixture("Via transition", (0., 0., w, h), slabs, sheets, tuple(posts), ports,
                    ref_mm=ref, focus=((x, y, clearance + 0.1),), caps=tuple(t.caps))


def _bounded(m: Model3D, g: Grid) -> Model3D:
    """Replace the feeds into the absorbing layer by copper ending on 50 Ω
    ports inside the coupon. Leave a cell of trace beyond each terminal."""
    bounds = box(*m.box)
    copper = {s.layer_id: s.shape.intersection(bounds) for s in m.sheets}
    terminals = []
    for p in m.ports:
        if isinstance(p, LumpedPort):
            terminals.append(p)
            continue
        centre = [p.x, p.y]
        end = m.box[p.axis + (2 if p.sign > 0 else 0)]
        axis = (g.x, g.y)[p.axis]
        candidates = axis[((end - axis) * p.sign > g.fine_mm)
                          & ((axis - centre[p.axis]) * p.sign > 0)]
        if not candidates.size:
            raise SolverError("A finite coupon needs room for the feed and its terminal.")
        centre[p.axis] = float(candidates[-1] if p.sign > 0 else candidates[0])
        ref = min(p.refs, key=lambda z: abs(z - p.z))
        if not any(s.z == ref and copper[s.layer_id].covers(Point(*centre)) for s in m.sheets):
            raise SolverError("There is no reference copper at a finite feed terminal.")
        terminals.append(LumpedPort(p.name, p.net, p.layer_id, centre[0], centre[1], p.z, ref))
        a, b = [p.x, p.y], [p.x, p.y]
        b[p.axis] = end
        a[1 - p.axis] -= p.width / 2
        b[1 - p.axis] += p.width / 2
        copper[p.layer_id] = copper[p.layer_id].union(box(*a, *b))
    return replace(m, ports=tuple(terminals), sheets=tuple(
        replace(s, shape=copper[s.layer_id]) for s in m.sheets))


def _prepare(model: Model3D, finite: bool, quality: str, fc: float) -> tuple[Model3D, Grid]:
    if quality not in QUALITY:
        raise SolverError("Choose quick, normal or fine mesh.")
    mesh = MeshSettings(cells=QUALITY[quality])
    m = replace(model, f_max_hz=max(model.f_max_hz, fc))
    x0, y0, x1, y1 = m.box
    if finite:
        # Air outside all four edges, *then* the ordinary absorbing boundary.
        air = max(1.5, m.z_top - m.z_bottom)
        region = (x0 - air, y0 - air, x1 + air, y1 + air)
        g = build_grid(replace(m, box=region), mesh)
        m = _bounded(m, g)
    else:
        g = build_grid(m, mesh)
        if isinstance(m, _Fixture):
            # Match the continuation of the feeds for the endless reference.
            rim = box(g.x[0] - 1, g.y[0] - 1, g.x[-1] + 1, g.y[-1] + 1).difference(box(*m.box))
            m = replace(m, sheets=tuple(replace(s, shape=s.shape.union(rim))
                                        if s.layer_id in (2, 3) else s for s in m.sheets))
    if g.cells > mesh.max_cells:
        raise SolverError(f"The {g.cells / 1e6:.1f} million cell transient mesh exceeds "
                          f"the {mesh.max_cells / 1e6:.0f} million limit. Reduce its area.")
    return m, g


def _probe_points(m: Model3D, requested: Sequence[tuple[float, float]] | None
                  ) -> list[tuple[float, float, float, float]]:
    """Probe the closest reference plane of each trace, top to bottom.
    A single reference has no plane-pair voltage to measure."""
    refs = {min(p.refs, key=lambda z, p=p: abs(z - p.z)) if isinstance(p, LinePort)
            else p.z_ref for p in m.ports}
    if len(refs) < 2:
        return []
    za, zb = max(refs), min(refs)
    x0, y0, x1, y1 = m.box
    if requested is None:
        requested = [(x0 + (x1 - x0) * f, y0 + (y1 - y0) * f) for f in (0.25, 0.75)]
    result = []
    planes = [s.shape for s in m.sheets if s.z in (za, zb)]
    for x, y in requested:
        if (x0 <= x <= x1 and y0 <= y <= y1
                and all(s.covers(Point(x, y)) for s in planes)):
            result.append((x, y, za, zb))
    return result


def _subsampling(g: Grid, start, stop, count: int) -> str:
    """Thin the display mesh before writing any dumps. Keep z resolution
    wherever possible so there are samples between the planes."""
    n = [int(np.count_nonzero((axis >= a) & (axis <= b))) + 2
         for axis, a, b in zip((g.x, g.y, g.z), start, stop, strict=True)]
    step = [1, 1, 1]
    shape = n.copy()
    while math.prod(shape) * count * 24 > _MAX_BYTES:
        candidates = [i for i in range(3) if shape[i] > 5]
        if not candidates:
            raise SolverError("Recording too large. Shorten the window or use a slower pulse.")
        k = max(candidates, key=lambda i: shape[i] * (0.3 if i == 2 else 1))
        step[k] += 1
        shape[k] = math.ceil(n[k] / step[k]) + 1
    return ",".join(str(s) for s in step)


def _field_xml(m: Model3D, g: Grid, excite: int, duration: float, fc: float, frames: int,
               finite: bool, probes: Sequence[tuple[float, float, float, float]]) -> str:
    """Extend the solver's own geometry with recording properties. The
    sampling period is set in units of the solver's Nyquist interval."""
    steps = math.ceil(duration / g.time_step_s * 2)
    if steps > 2_000_000:
        raise SolverError("Very long transient. Reduce the duration or use a coarser mesh.")
    root = ET.fromstring(model_xml(m, g, excite, max_steps=steps))
    fdtd = root.find("FDTD")
    props = root.find("./ContinuousStructure/Properties")
    assert fdtd is not None and props is not None
    stimulus = fdtd.find("Excitation")
    assert stimulus is not None
    stimulus.attrib.update(f0="0", fc=f"{fc:.10g}")
    oversample = max(2, min(64, math.ceil(frames / (2 * fc * duration))))
    fdtd.attrib.update(MaxTime=f"{duration:.10g}", endCriteria="0", OverSampling=str(oversample))
    x0, y0, x1, y1 = m.box
    if finite:
        # The ordinary port model fills the surrounding PML with dielectric.
        # For a coupon, stop the material at the board edges.
        for material in props.findall("Material"):
            if material.attrib["Name"].startswith("dielectric"):
                for pt, (x, y) in zip(("P1", "P2"), ((x0, y0), (x1, y1)), strict=True):
                    node = material.find(f"./Primitives/Box/{pt}")
                    assert node is not None
                    node.attrib.update(X=f"{x:.9g}", Y=f"{y:.9g}")

    def add(kind: str, name: str, a, b, **attrs: str) -> None:
        elem = ET.SubElement(props, kind, {"ID": str(len(props)), "Name": name, **attrs})
        primitive = ET.SubElement(ET.SubElement(elem, "Primitives"), "Box", Priority="0")
        for tag, (x, y, z) in (("P1", a), ("P2", b)):
            ET.SubElement(primitive, tag, X=f"{x:.9g}", Y=f"{y:.9g}", Z=f"{z:.9g}")

    if isinstance(m, _Fixture):
        for i, (x, y, c, r, l) in enumerate(m.caps):
            components = {k: f"{v:.10g}" for k, v in (("R", r), ("L", l), ("C", c)) if v > 0}
            add("LumpedElement", f"Cap{i}", (x, y, m.sheets[2].z), (x, y, m.sheets[1].z),
                Direction="2", Caps="1", LEtype="1", **components)
    for i, (x, y, za, zb) in enumerate(probes):
        add("ProbeBox", f"plane{i}", (x, y, za), (x, y, zb),
            Type="0", Weight="1", Number="0", NormDir="-1", StartTime="0", StopTime="0")
    start = (x0, y0, m.z_bottom)
    stop = (x1, y1, m.z_top)
    budget = math.ceil(2 * fc * duration * oversample * 1.15) + 2
    if budget > 5000:
        raise SolverError("More than 5,000 field frames. Shorten the window or use a slower pulse.")
    sampling = _subsampling(g, start, stop, budget)
    for k, name in enumerate(("Et", "Ht")):
        add("DumpBox", name, start, stop, DumpMode="1", DumpType=str(k), FileType="0",
            SubSampling=sampling, StartTime="0", StopTime="0", Number="0", Type="0",
            Weight="1", NormDir="-1", MultiGridLevel="0")
    return ET.tostring(root, encoding="unicode")


def _voltages(m: Model3D, folder: Path, probes: Sequence[tuple[float, float, float, float]]
              ) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Read all voltages on the common openEMS sampling clock."""
    files = {f"Port {i + 1}": [f"u{i}_1_{j}" for j in range(len(p.refs))]
             if isinstance(p, LinePort) else [f"u{i}"] for i, p in enumerate(m.ports)}
    files.update({f"Planes {i + 1}": [f"plane{i}"] for i in range(len(probes))})
    clock = None
    out: dict[str, np.ndarray] = {}
    for name, paths in files.items():
        for path in paths:
            t, voltage = read_probe(folder / path)
            if clock is None:
                clock = t
            if not np.array_equal(t, clock) or not np.isfinite(voltage).all():
                raise SolverError("Inconsistent openEMS transient probe records.")
            out[name] = out.get(name, 0.) + voltage / len(paths)
    if clock is None or not np.isfinite(clock).all() or np.any(np.diff(clock) <= 0):
        raise SolverError("Invalid openEMS transient clock.")
    return clock, out


def _read_movie(m: Model3D, folder: Path, excite: int, frames: int, duration: float,
                probes: Sequence[tuple[float, float, float, float]],
                report: Callable[[str], None], notes: list[str]) -> FieldMovie:
    """Port probes and dumps share the same OverSampling. Use the probe
    clock directly instead of assuming the solver's actual time step."""
    t, vs = _voltages(m, folder, probes)
    driven = vs[f"Port {excite + 1}"]
    scale = float(driven[np.argmax(np.abs(driven))])
    if abs(scale) < 1e-20:
        raise SolverError("No pulse was recorded at the driven port.")
    es = sorted(folder.glob("Et*.vtr"))
    hs = sorted(folder.glob("Ht*.vtr"))
    if not es or not hs:
        raise SolverError("openEMS wrote no E/H .vtr files. Check field dump support.")
    if [p.name[2:] for p in es] != [p.name[2:] for p in hs] or abs(len(es) - len(t)) > 1:
        raise SolverError("The openEMS field dumps do not match the probe records.")
    n = min(len(t), len(es))
    if n < 2 or t[n - 1] < duration - 2.1 * (t[1] - t[0]):
        raise SolverError("The openEMS field run stopped before the requested duration.")
    idx = np.linspace(0, n - 1, min(frames, n)).round().astype(int)
    axes = None
    e = h = None
    for i, k in enumerate(idx):
        report(f"Reading field frame {i + 1} of {len(idx)}")
        for is_h, path in ((False, es[k]), (True, hs[k])):
            x, y, z, field = read_vtr(path)
            if axes is None:
                axes = (x, y, z)
                if min(field.shape[:3]) < 2:
                    raise SolverError("A field axis is too short to display. Use a finer mesh.")
                if field.nbytes * 2 * len(idx) > _MAX_BYTES:
                    raise SolverError("Field recording too large. Reduce the number of frames.")
                e = np.empty((len(idx), *field.shape), np.float32)
                h = np.empty_like(e)
            elif any(not np.array_equal(a, b) for a, b in zip(axes, (x, y, z), strict=True)):
                raise SolverError("The E/H dumps do not use the same grid.")
            assert e is not None and h is not None
            target = (h if is_h else e)[i]
            np.divide(field, scale, out=target)
            if not np.isfinite(target).all():
                raise SolverError("The normalised openEMS field is out of range.")
    assert axes is not None and e is not None and h is not None
    # VTK can hold either model lengths or metres (openEMS native units).
    # Compare the span to the requested box, allowing for sub-sampling.
    unit = 1000 if np.ptp(axes[0]) < 0.05 * (m.box[2] - m.box[0]) else 1
    x, y, z = (a * unit for a in axes)
    history = ProbeHistory(t[:n], {k: v[:n] / scale for k, v in vs.items()}, {})
    return FieldMovie(t[idx], x, y, z, e, h, {k: v[idx] for k, v in history.volts.items()},
                      tuple(notes), history=history)


def capture(model: Model3D, exe: Path, *, duration_ps: float = 500., rise_ps: float = 35.,
            excite: int = 0, quality: str = "quick", progress: Callable[[str], None] | None = None,
            cancel: threading.Event | None = None, frames: int = 120, finite: bool = False,
            probes_mm: Sequence[tuple[float, float]] | None = None) -> FieldMovie:
    """Drive one port with a Gaussian pulse and record an E/H volume.

    Set finite for a physical rectangular coupon. Without it the cut faces
    continue into absorbers as in Solve in 3D. Plane probes are (x,y) in mm
    in the model frame. Return all values scaled to 1 V peak at the driven
    measuring point. Samples use node interpolation. H is staggered by half
    one *solver* step, normally much smaller than the display interval.
    """
    stop = cancel if cancel is not None else threading.Event()

    def report(message: str) -> None:
        if stop.is_set():
            raise Cancelled("The transient solve was stopped.")
        if progress is not None:
            progress(message)

    report("Preparing the transient mesh")
    if not 0 <= excite < len(model.ports):
        raise SolverError("Select an input port on the model.")
    if not (math.isfinite(rise_ps) and math.isfinite(duration_ps)
            and 0.1 <= rise_ps and rise_ps < duration_ps <= 1e6 and 2 <= frames <= 1000):
        raise SolverError("Check the pulse rise time, recording duration and number of frames.")
    fc = _GAUSSIAN / (rise_ps * 1e-12)
    duration = duration_ps * 1e-12
    if duration < 9 / (2 * math.pi * fc):
        raise SolverError("Record at least 2.52 rise times to include the peak of the pulse.")
    m, g = _prepare(model, finite, quality, fc)
    probes = _probe_points(m, probes_mm)
    xml = _field_xml(m, g, excite, duration, fc, frames, finite, probes)
    notes = [*m.notes,
             f"openEMS 3D, {g.cells:,} cells. Gaussian pulse with {rise_ps:g} ps rise, "
             f"normalised to 1 V peak at port {excite + 1}.",
             "Finite coupon with 50 Ω terminals." if finite else
             "Local cutout with matched feeds. Copper at the cut extends to absorbers.",
             "E and H interpolated to nodes. H is offset by half a solver time step."]
    if isinstance(m, _Fixture) and m.caps:
        notes.append("Capacitors use series RLC elements directly between the two planes. "
                     "Package and mounting geometry are omitted.")
    notes.extend(f"Planes {i + 1} at ({x:.3g}, {y:.3g}) mm between z={za:.3g} and {zb:.3g} mm."
                 for i, (x, y, za, zb) in enumerate(probes))
    if probes_mm is not None and len(probes) != len(probes_mm):
        notes.append("Skipped probe positions without two reference planes.")
    report(f"Starting openEMS on {g.cells:,} cells")
    with tempfile.TemporaryDirectory(prefix="fysa_fields_") as tmp:
        folder = Path(tmp)
        # Progress may be called on the process watcher. Propagate a GUI
        # cancellation through the solver event, not out of the watcher.
        interrupted = threading.Event()

        def update(_fraction: float) -> None:
            if progress is None or stop.is_set():
                return
            try:
                progress(f"Solving in openEMS · {sum(1 for _ in folder.glob('Et*.vtr'))} frames")
            except InterruptedError:
                interrupted.set()
                stop.set()

        try:
            run_openems(Path(exe), folder, xml, field_run=True, cancel=stop, progress=update,
                        expected_s=2 + duration / g.time_step_s * g.cells / 60e6)
        except Cancelled:
            if not interrupted.is_set():
                raise
        if interrupted.is_set():
            raise InterruptedError("The transient solve was stopped.")
        report("Reading transient probes")
        return _read_movie(m, folder, excite, frames, duration, probes, report, notes)
