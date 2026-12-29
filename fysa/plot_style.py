"""Shared drawing conventions for the Qt workbench and headless exports."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.image import AxesImage
from matplotlib.ticker import MaxNLocator
from matplotlib.transforms import Affine2D
from scipy.ndimage import maximum_filter

from fysa.sim.eye import view_density


@dataclass(frozen=True)
class Palette:
    paper: str
    text: str
    label: str
    grid: str
    colours: tuple[str, ...]


DARK = Palette("#191c21", "#ecf1f6", "#b7c4d2", "#424e60",
               ("#68bbff", "#ffae57", "#c99cff", "#5ad5ac", "#ff8da0", "#e5d368", "#55dce5"))
LIGHT = Palette("#ffffff", "#202c39", "#485d71", "#bccbd9",
                ("#1469bc", "#ab4c07", "#813dc0", "#087966", "#b93855", "#826100", "#008399"))
STYLES = ("-", "--", ":", "-.")
EYE_MAP = LinearSegmentedColormap.from_list(
    "eye_density", ["#0b1422", "#173372", "#2467ad", "#15b1d1", "#47e3c1", "#f6e875", "#fff8ce"])
#: The logo's colours (fysa.viewer.logo.RAMP, repeated here: this module has no Qt).
_LOGO = ((0.0, "#8f0da4"), (0.4, "#e16462"), (0.75, "#fca636"), (1.0, "#f0f921"))
#: The field plot's colours by the name the preference keeps, the default first.
FIELD_MAPS = {
    "purple_yellow": LinearSegmentedColormap.from_list("purple_yellow", _LOGO),
    "dark_yellow": LinearSegmentedColormap.from_list(
        "dark_yellow", [(0.0, "#0d0a1c"), (0.12, "#2a0a52"),
                        *((0.27 + 0.73 * at, c) for at, c in _LOGO)]),
    "blue_orange": LinearSegmentedColormap.from_list(
        "blue_orange", ["#0a1531", "#213e83", "#116d9e", "#01a7ad", "#8fd490", "#ffe58a",
                        "#ff9657"]),
}
FIELD_MAP_NAMES = {"purple_yellow": "Purple to yellow", "dark_yellow": "Dark to yellow",
                   "blue_orange": "Blue to orange"}


def style_axes(ax, palette: Palette, *, image: bool = False, field: bool = False) -> None:
    """Apply the same scales and typography in the app and on paper."""
    ax.figure.set_facecolor(palette.paper)
    ax.set_facecolor(palette.paper)
    ax.set_axisbelow(not image)
    for side, spine in ax.spines.items():
        spine.set_visible(side in ("left", "bottom"))
        spine.set_color(palette.grid)
        spine.set_linewidth(0.7)
    ax.tick_params(colors=palette.label, which="both", labelsize=8.5, length=0, pad=5)
    for axis in (ax.xaxis, ax.yaxis):
        axis.label.set_color(palette.label)
        axis.label.set_fontsize(9)
        axis.get_offset_text().set_color(palette.label)
    ax.title.set_color(palette.text)
    ax.title.set_fontsize(10)
    if field:
        ax.grid(False)
    else:
        ax.grid(True, color="#c1d9f5" if image else palette.grid,
                linewidth=0.6, alpha=0.17 if image else 0.60)
    if ax.get_yscale() == "linear":
        ax.yaxis.set_major_locator(MaxNLocator(nbins="auto", min_n_ticks=3, steps=[1, 2, 2.5, 5, 10]))


class EyeImage(AxesImage):
    """An eye's density, drawn from its folds at the resolution of the screen
    or page each time the view changes. A picture of the bins shows them as
    steps along every edge, and larger ones the further it is zoomed in."""

    #: Width of a trace, in points.
    LINE = 1.15
    #: Drawn finer than the output by this factor and averaged, which smooths
    #: the edges; by the second one where the output is large.
    FINE, FINE_LARGE, LARGE = 3, 2, 1_500_000

    def __init__(self, ax, eye) -> None:
        super().__init__(ax, cmap=EYE_MAP, origin="lower", extent=eye.extent)
        self._eye = eye
        self._drawn: tuple | None = None
        self.set_data(np.log1p(eye.counts))
        self.set_clip_path(ax.patch)

    def make_image(self, renderer, magnification=1.0, unsampled=False):
        box = self.axes.bbox
        width = max(1, round(box.width * magnification))
        height = max(1, round(box.height * magnification))
        key = (width, height, self.axes.get_xlim(), self.axes.get_ylim(),
               renderer.points_to_pixels(1.0) * magnification)
        if self._drawn is None or self._drawn[0] != key:
            self._drawn = (key, self._render(*key))
        return self._drawn[1], box.x0, box.y0, Affine2D()

    def _render(self, width, height, xlim, ylim, point) -> np.ndarray:
        fine = self.FINE if width * height <= self.LARGE else self.FINE_LARGE
        hits = view_density(self._eye, xlim, ylim, width * fine, height * fine)
        # A round pen, near enough: two crossed bars, each the densest trace
        # under it, so a line keeps its own colour across its width.
        pen = max(1, round(self.LINE * point * fine))
        short = max(1, round(pen * 0.45))
        hits = np.maximum(maximum_filter(hits, (pen, short), mode="constant"),
                          maximum_filter(hits, (short, pen), mode="constant"))
        top = int(hits.max())
        levels = np.log1p(np.arange(top + 1)) / np.log1p(max(top, 1))
        table = self.get_cmap()(levels, bytes=True)[:, :3].astype(np.uint16)
        out = np.empty((height, width, 4), np.uint8)
        for c in range(3):
            cells = table[:, c][hits].reshape(height, fine, width, fine)
            out[..., c] = cells.sum(axis=(1, 3)) // (fine * fine)
        out[..., 3] = 255
        return out


def draw_eye(ax, eye, thresholds=()):
    """Colour shows occupancy. Raw bin counts stay in *eye* for probing and export."""
    image = EyeImage(ax, eye)
    ax.add_image(image)
    ax.set_xlim(*eye.extent[:2])
    ax.set_ylim(*eye.extent[2:])
    levels = [ax.axhline(y, color="#ffdb92", lw=0.9, ls="--") for y in thresholds
              if np.isfinite(y)]
    return image, levels


#: A mask's outline by its result (fysa.sim.eye_mask); dashed when not judged.
MASK_COLOURS = {"PASS": "#58d68d", "WARN": "#f5b041", "FAIL": "#ff5a4f"}


def draw_mask(ax, result) -> list:
    """The mask of *result* (:class:`fysa.sim.eye_mask.MaskResult`) over an eye:
    its shape, its outer limits, and a cross where a bit comes nearest or gets
    furthest in. The view grows to show the limits."""
    from matplotlib.patches import Polygon
    colour = MASK_COLOURS.get(result.status, "#ffffff")
    style = "-" if result.judged else "--"
    shape = Polygon(result.polygon(), closed=True, facecolor=(1.0, 0.85, 0.3, 0.32),
                    edgecolor=colour, lw=1.4, ls=style, zorder=4)
    ax.add_patch(shape)
    artists: list = [shape]
    if result.outline is not None:             # the eye at a bit error ratio
        artists += ax.plot(*result.outline.T, color="#ffffff", lw=1.2, ls=":", zorder=4)
    levels = result.outer_levels()
    artists += [ax.axhline(y, color=colour, lw=1.4, ls=style, zorder=4) for y in levels]
    lo, hi = ax.get_ylim()
    if levels:
        room = 0.05 * (max(hi, *levels) - min(lo, *levels))
        ax.set_ylim(min(lo, min(levels) - room), max(hi, max(levels) + room))
    if result.judged:
        x = result.x0_ui + result.at_ui - 0.5
        artists += ax.plot([x], [result.at_v], ls="", marker="x", ms=7, mew=1.6, color=colour,
                           zorder=5)
    return artists


def print_style(ax, *, eye: bool = False) -> None:
    """Keep identities outside the data, including when the plot is printed."""
    style_axes(ax, LIGHT, image=eye)
    if eye:
        return
    handles, names = ax.get_legend_handles_labels()
    for i, curve in enumerate(handles):
        curve.set_color(LIGHT.colours[i % len(LIGHT.colours)])
        curve.set_linestyle(STYLES[i % len(STYLES)])
        curve.set_linewidth(1.25)
    if handles:
        # A large sweep needs room for its key without squeezing the trace.
        cols = min(3, max(1, int(95 / max(map(len, names)))))
        ax.figure.legend(ncols=cols, frameon=False, fontsize=7.5, labelcolor=LIGHT.text,
                         loc="upper center", bbox_to_anchor=(0.5, 0))
