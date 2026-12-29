"""The calculator's field view: the 2D field solver's own solution drawn
over its cross-section.

Colour is the field strength ``|E|`` (log scale); thin lines are
equipotentials and the lines with arrows follow E from the positive
conductor. Dashed lines are dielectric interfaces; copper is the traces and
the reference planes. Everything comes from :func:`fysa.solver2d.fem.solve_field`
on the mesh the impedance solve converged to: this is the field the
impedance was computed from, not a sketch of it.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from fysa.plot_style import FIELD_MAPS
from fysa.solver2d.board_xsec import STRIPLINE, TraceSection
from fysa.solver2d.fem import CrossSection, FieldSolution
from fysa.viewer.plot_data import Grid

COPPER = "#e8955a"
COPPER_EDGE = "#3a1a08"
PLANE = "#c87533"
#: Grid columns across :func:`view_window` the solution is sampled on for the
#: colour and field lines; the rest of :func:`drawn_region` has the same spacing.
GRID_NX = 600
#: Panel shapes (width / height) the drawn field fills, while the solve reaches.
WIDEST, NARROWEST = 6.5, 0.75
#: Field lines started from each conductor at a positive voltage.
FIELD_LINES = 40


Window = tuple[float, float, float, float]


def view_window(ts: TraceSection) -> Window:
    """x0, x1, y0, y1 (mm) around the traces: a stripline between its planes;
    a microstrip up to a few trace heights above the board."""
    xs = ts.section
    x0 = min(s.x0 for s in xs.strips)
    x1 = max(s.x1 for s in xs.strips)
    span = x1 - x0
    ytop = max(max(s.y0, s.y1) for s in xs.strips)
    if ts.kind == STRIPLINE:
        y1 = xs.top
        margin = max(1.5 * xs.top, 0.6 * span)
    else:
        margin = max(3.0 * ytop, 0.6 * span)
        y1 = min(xs.top, ytop + 1.3 * margin)
    cx = 0.5 * (x0 + x1)
    half = min(xs.half_width, span / 2 + margin)
    return cx - half, cx + half, 0.0, y1


def drawn_region(ts: TraceSection) -> Window:
    """x0, x1, y0, y1 (mm) the field is drawn over: :func:`view_window` with
    enough more of the solved area around it to fill a wide or a tall panel."""
    xs = ts.section
    x0, x1, y0, y1 = view_window(ts)
    cx, half = 0.5 * (x0 + x1), 0.5 * (x1 - x0)
    wide = max(half, min(xs.half_width - abs(cx), 0.5 * WIDEST * (y1 - y0)))
    high = y1 if ts.kind == STRIPLINE else max(y1, min(xs.top, y0 + 2 * half / NARROWEST))
    return cx - wide, cx + wide, y0, high


def fit_window(view: Window, region: Window, shape: float) -> Window:
    """*view* made wider about its centre, or higher from its foot, to the
    *shape* (width / height) of the panel at equal scales, inside *region*."""
    x0, x1, y0, y1 = view
    w, h = x1 - x0, y1 - y0
    if shape > w / h:
        cx = 0.5 * (x0 + x1)
        half = min(0.5 * h * shape, cx - region[0], region[1] - cx)
        return cx - half, cx + half, y0, y1
    return x0, x1, y0, max(y1, min(y0 + w / shape, region[3]))


class FillPanel:
    """Keeps the whole view of a field plot in the shape of its panel. As the
    axes' locator it runs in every draw, once the layout has placed the axes, so
    a resize only moves the limits. A view the user zoomed or panned stays."""

    def __init__(self, view: Window, region: Window) -> None:
        self.view, self.region = view, region
        self.window = view                      # the whole view at the present size
        self._fits = {view}                     # every whole view shown: Home returns to one

    def __call__(self, ax, _renderer):
        pos = ax.get_position(original=True)
        fig = ax.figure.bbox
        w, h = pos.width * fig.width, pos.height * fig.height
        if w > 0 and h > 0:
            self.window = fit_window(self.view, self.region, w / h)
            shown = (*ax.get_xlim(), *ax.get_ylim())
            if shown in self._fits and shown != self.window:
                self._fits.add(self.window)
                ax.set_xlim(self.window[:2])
                ax.set_ylim(self.window[2:])
        return pos


def _where(mask: np.ndarray) -> list[tuple[int, int]]:
    return [(int(r), int(c)) for r, c in np.argwhere(mask)]


def interfaces(xs: CrossSection) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """The straight pieces ((x, x), (y, y)) where one dielectric meets another."""
    hw = xs.half_width
    xc = sorted({-hw, hw, *(v for s in xs.slabs for v in (s.x0, s.x1) if v is not None)})
    yc = sorted({0.0, xs.top, *(v for s in xs.slabs for v in (s.y0, s.y1))})
    xm = np.array([(a + b) / 2 for a, b in zip(xc, xc[1:], strict=False)])
    ym = np.array([(a + b) / 2 for a, b in zip(yc, yc[1:], strict=False)])
    X, Y = np.meshgrid(xm, ym)
    er = xs.er_at(X.ravel(), Y.ravel())[0].reshape(X.shape)
    out = [((xc[i], xc[i + 1]), (yc[j + 1], yc[j + 1]))
           for j, i in _where(np.diff(er, axis=0) != 0)]
    return out + [((xc[i + 1], xc[i + 1]), (yc[j], yc[j + 1]))
                  for j, i in _where(np.diff(er, axis=1) != 0)]


def _spread(pts: np.ndarray, w: np.ndarray, n: int) -> np.ndarray:
    """*n* of *pts*, spaced so that each takes an equal share of *w*."""
    if n <= 0 or not len(pts) or w.sum() <= 0:
        return np.empty((0, 2))
    cdf = np.cumsum(w) / w.sum()
    pick = np.searchsorted(cdf, (np.arange(n) + 0.5) / n)
    return pts[np.minimum(pick, len(pts) - 1)]


def field_line_seeds(ts: TraceSection, sol: FieldSolution, gx: np.ndarray, gy: np.ndarray,
                     Ex: np.ndarray, Ey: np.ndarray, per_strip: int = FIELD_LINES
                     ) -> np.ndarray:
    """Start points for the field lines, which leave positive charge: just
    outside every conductor at a positive voltage, and along a plane where
    the field leaves it (under a negative trace). Each positive conductor
    gets *per_strip* lines and a plane its share by charge (the field's flux
    out of it), so no line is drawn twice. Along an outline the lines are
    spaced by |E| ** 0.4, denser where the surface charge is: by |E| itself
    the edge singularity would take nearly every line."""
    xs = ts.section
    E = np.hypot(Ex, Ey)
    dx, dy = gx[1] - gx[0], gy[1] - gy[0]
    off = 2.0 * max(dx, dy)

    def sample(a: np.ndarray, pts: np.ndarray) -> np.ndarray:
        ix = np.clip(np.rint((pts[:, 0] - gx[0]) / dx).astype(int), 0, len(gx) - 1)
        iy = np.clip(np.rint((pts[:, 1] - gy[0]) / dy).astype(int), 0, len(gy) - 1)
        return np.nan_to_num(a[iy, ix], nan=0.0)

    out: list[np.ndarray] = []
    flux: list[float] = []
    for s, v in zip(xs.strips, sol.volts, strict=True):
        if v <= 0:
            continue
        xa, xb = s.x0 - off, s.x1 + off
        ya, yb = max(s.y0 - off, gy[0] + dy), max(s.y1, s.y0) + off
        # The outline, anticlockwise from the bottom-left corner, finely.
        corners = np.array([[xa, ya], [xb, ya], [xb, yb], [xa, yb], [xa, ya]])
        seg = np.hypot(*np.diff(corners, axis=0).T)
        t = np.linspace(0.0, seg.sum(), 800, endpoint=False)
        k = np.minimum(np.searchsorted(np.cumsum(seg), t, side="right"), 3)
        frac = (t - np.r_[0.0, np.cumsum(seg)][k]) / seg[k]
        pts = corners[k] + (corners[k + 1] - corners[k]) * frac[:, None]
        inside = ((pts[:, 0] > gx[0]) & (pts[:, 0] < gx[-1])
                  & (pts[:, 1] > gy[0]) & (pts[:, 1] < gy[-1]))
        pts = pts[inside]
        e = sample(E, pts)
        flux.append(float(e.sum() * seg.sum() / 800))
        out.append(_spread(pts, e ** 0.4, per_strip))
    if flux and max(flux) > 0:
        per_flux = per_strip / float(np.mean(flux))
        # The planes: a row of points just off each one, with the field's
        # component out of the plane (positive charge on it).
        rows = [(gy[0] + off, Ey)]
        if xs.ground_top and gy[-1] >= xs.top - 1e-12:
            rows.append((gy[-1] - off, -Ey))
        for y, e_out in rows:
            pts = np.column_stack([gx[1:-1], np.full(len(gx) - 2, y)])
            leave = np.clip(sample(e_out, pts), 0.0, None)
            n = int(round(per_flux * leave.sum() * dx))
            out.append(_spread(pts, leave ** 0.4, n))
    out = [o for o in out if len(o)]
    return np.concatenate(out) if out else np.empty((0, 2))


@dataclass
class FieldLayers:
    grids: list[Grid] = field(default_factory=list)
    contours: list = field(default_factory=list)
    streamlines: list = field(default_factory=list)
    fill: FillPanel | None = None


def colour_field(img, streamlines: list, colours: str) -> None:
    """Show the field in *colours* (a name in FIELD_MAPS). White field lines get
    a thin dark edge where the strongest field is bright yellow."""
    from matplotlib.patheffects import Normal, withStroke
    img.set_cmap(FIELD_MAPS[colours])
    edge = ([] if colours == "blue_orange"
            else [withStroke(linewidth=1.4, foreground=(0.16, 0.02, 0.22, 0.28)), Normal()])
    for artist in streamlines:
        artist.set_path_effects(edge)


def draw_field(ax, ts: TraceSection, sol: FieldSolution, title: str = "",
               *, layers: FieldLayers | None = None, colours: str = "purple_yellow"):
    """Draw *sol* on *ax*; returns the colour mappable (for a colour bar)."""
    import matplotlib.tri as mtri
    from matplotlib.colors import LogNorm
    from matplotlib.patches import Rectangle

    xs = ts.section
    view = view_window(ts)
    x0, x1, y0, y1 = drawn_region(ts)
    tri = mtri.Triangulation(sol.xy[:, 0], sol.xy[:, 1], sol.tris)

    # Sample the field (recovered at the nodes, so it is continuous) on a
    # regular grid; points inside thick copper, which the mesh leaves out,
    # come back as NaN. The grid is the view's own, carried on into the region.
    nx = GRID_NX
    ny = max(40, int(round(nx * (view[3] - view[2]) / (view[1] - view[0]))))
    dx, dy = (view[1] - view[0]) / (nx - 1), (view[3] - view[2]) / (ny - 1)
    side = int((view[0] - x0) / dx + 1e-6)
    over = int((y1 - view[3]) / dy + 1e-6)
    gx = view[0] + dx * np.arange(-side, nx + side)
    gy = np.minimum(view[2] + dy * np.arange(ny + over), y1)     # rounding: not past a plane
    x0, x1, y1 = float(gx[0]), float(gx[-1]), float(gy[-1])
    X, Y = np.meshgrid(gx, gy)
    # Which triangle each point is in is the slow part: find it once for all.
    where: np.ndarray = np.asarray(tri.get_trifinder()(X, Y))

    def sample(z: np.ndarray) -> np.ndarray:
        a, b, c = np.moveaxis(tri.calculate_plane_coefficients(z)[where], -1, 0)
        return np.where(where >= 0, a * X + b * Y + c, np.nan)

    Ex, Ey = (sample(e) for e in sol.node_field())
    E = np.hypot(Ex, Ey)
    if layers is not None:
        # Probe the solution before applying the colour limits or filling masked copper.
        layers.grids.extend([Grid("|E|", gx, gy, E, "V/mm"),
                             Grid("Potential", gx, gy, sample(sol.phi), "V")])

    # The colour scale comes from the view alone, whatever is drawn around it.
    core = slice(0, ny), slice(side, side + nx)
    near = E[core]
    finite = near[np.isfinite(near) & (near > 0)]
    vmax = float(np.percentile(finite, 99.7)) if finite.size else 1.0
    norm = LogNorm(vmin=vmax * 2e-3, vmax=vmax)
    # Inside thick copper (no mesh there) take the top of the scale: the
    # copper is drawn over it, and smoothing against masked pixels would
    # leave a dark fringe along the copper's faces.
    shade = np.clip(np.where(np.isfinite(E), E, vmax), vmax * 2e-3, None)
    img = ax.imshow(shade, origin="lower",
                    extent=(x0, x1, y0, y1), cmap=FIELD_MAPS[colours], norm=norm,
                    interpolation="bilinear", aspect="equal", zorder=0,
                    interpolation_stage="data")     # colours only the screen's pixels

    lo = min(0.0, *sol.volts)
    hi = max(0.0, *sol.volts)
    if hi > lo:
        levels = np.linspace(lo, hi, 15)[1:-1]
        contours = ax.tricontour(tri, sol.phi, levels=levels, colors="white", linewidths=0.6,
                                 alpha=0.32, zorder=2)
        if layers is not None:
            layers.contours.append(contours)
    lines: list = []
    ok = np.isfinite(Ex) & np.isfinite(Ey)
    # Started inside the view, the lines there do not depend on the region.
    seeds = field_line_seeds(ts, sol, gx[core[1]], gy[core[0]], Ex[core], Ey[core])
    if ok.any() and len(seeds):
        before = set(ax.get_children())
        # Streamplot measures its steps and shortest line against the grid's size.
        wider, higher = len(gx) / nx, len(gy) / ny
        ax.streamplot(gx, gy, np.ma.masked_where(~ok, Ex), np.ma.masked_where(~ok, Ey),
                      start_points=seeds, integration_direction="forward",
                      broken_streamlines=False, color=(1, 1, 1, 0.5), linewidth=0.6,
                      arrowsize=0.5, zorder=3, density=(2 * wider, 2 * higher),
                      minlength=0.1 / max(wider, higher))
        # Matplotlib attaches the arrow patches separately from the streamlines.
        lines = [a for a in ax.get_children() if a not in before]
        if layers is not None:
            layers.streamlines.extend(lines)
    colour_field(img, lines, colours)

    # Dielectric interfaces inside the window (not the planes themselves).
    for xa, ya in interfaces(xs):
        ax.plot(xa, ya, color="white", alpha=0.35, lw=1, ls=(0, (5, 4)), zorder=4)

    pad = 0.025 * (view[3] - view[2])
    ax.add_patch(Rectangle((x0, y0 - pad), x1 - x0, pad, color=PLANE, zorder=5))
    if xs.ground_top and y1 >= xs.top - 1e-12:
        ax.add_patch(Rectangle((x0, xs.top), x1 - x0, pad, color=PLANE, zorder=5))
    for s in xs.metal:
        if s.thin:
            ax.plot([s.x0, s.x1], [s.y0, s.y0], color=COPPER, lw=2.5, zorder=6)
        else:
            ax.add_patch(Rectangle((s.x0, s.y0), s.x1 - s.x0, s.y1 - s.y0, facecolor=COPPER,
                                   edgecolor=COPPER_EDGE, lw=1, zorder=6))

    top = pad if xs.ground_top else 0.0
    shown = (view[0], view[1], view[2] - pad, view[3] + top)
    ax.set_xlim(shown[:2])
    ax.set_ylim(shown[2:])
    if layers is not None:
        layers.fill = FillPanel(shown, (x0, x1, y0 - pad, y1 + top))
    ax.set_aspect("equal")
    ax.grid(False)
    ax.set_xlabel("x (mm)")
    ax.set_ylabel(f"Height over {ts.refs[-1]} (mm)")
    if title:
        ax.set_title(title)
    return img


__all__ = ["FillPanel", "colour_field", "draw_field", "drawn_region", "fit_window", "view_window"]
