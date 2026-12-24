"""Shared drawing conventions for the Qt workbench and headless exports."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.ticker import MaxNLocator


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
FIELD_MAP = LinearSegmentedColormap.from_list(
    "electric_field", ["#0a1531", "#213e83", "#116d9e", "#01a7ad", "#8fd490", "#ffe58a", "#ff9657"])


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


def draw_eye(ax, eye, thresholds=()):
    """Colour shows occupancy. Keep raw bin counts for probing and export."""
    image = ax.imshow(np.log1p(eye.counts.astype(float)), origin="lower", aspect="auto",
                      extent=eye.extent, cmap=EYE_MAP, interpolation="nearest")
    levels = [ax.axhline(y, color="#ffdb92", lw=0.9, ls="--") for y in thresholds
              if np.isfinite(y)]
    return image, levels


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
