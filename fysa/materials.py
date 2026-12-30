"""The library of dielectrics offered in the stackup: a Dk and Df to pick
instead of typing them.

Every value here is **at 1 GHz**, the frequency the fast models take a
stackup's Dk and Df at (:func:`fysa.sim.loss.djordjevic_sarkar`'s default
``f_ref``). Picking a material is the same as typing its two numbers, for
Solve in 3D too, which takes them as they are at its own frequency. A value known only
at another frequency must be converted to 1 GHz before it is added.

The entries are generic: estimates, not a maker's data. No maker's figures
are included, as that needs the maker's permission.

A glass style such as 1080 is a weave, not a material. Its Dk depends on the
resin and on how much of it there is, so each entry names the resin content
it is for. :func:`fr4_dk` gives those Dk values. Df is 0.02 throughout, the
value FYSA already uses for a standard FR-4 that states none (commonly quoted
range 0.018 to 0.025).

The loss classes stand for the better laminates, to see what a move to one
would bring. Each Df is a round figure inside the range commonly quoted for
its class (at 10 GHz, where FYSA's model gives almost the same Df as at
1 GHz); there is no standard for the ranges. Each Dk is a typical value
chosen here, as the classes set none.
"""
from __future__ import annotations

from dataclasses import dataclass

#: Dk of E-glass and of standard FR-4 epoxy, and their densities (g/cm3).
#: Typical values; laminates differ.
GLASS_DK, RESIN_DK = 6.1, 3.2
GLASS_DENSITY, RESIN_DENSITY = 2.54, 1.35


def fr4_dk(resin_weight: float) -> float:
    """Estimated Dk of standard FR-4 with *resin_weight* (0 to 1) of its
    weight resin: the mean of glass and resin by volume."""
    resin = resin_weight / RESIN_DENSITY
    share = resin / (resin + (1.0 - resin_weight) / GLASS_DENSITY)
    return share * RESIN_DK + (1.0 - share) * GLASS_DK


@dataclass(frozen=True, slots=True)
class Material:
    """A dielectric of the library, with its Dk and Df at 1 GHz."""
    name: str
    dk: float
    df: float
    note: str


def _fr4(style: str, resin_percent: int) -> Material:
    return Material(f"FR-4 {style}, {resin_percent} % resin",
                    round(fr4_dk(resin_percent / 100), 1), 0.02,
                    f"Estimate for standard FR-4 on {style} glass with {resin_percent} % resin "
                    "by weight")


def _loss_class(name: str, dk: float, df: float, df_range: str) -> Material:
    return Material(f"{name}, generic", dk, df,
                    f"Typical of the class (Df {df_range}), not of any one product. "
                    "Use the datasheet's values once you have chosen a laminate")


LIBRARY: tuple[Material, ...] = (
    Material("FR-4, general", 4.5, 0.02,
             "Typical standard FR-4, when the glass style is not known"),
    _fr4("106", 72),
    _fr4("1080", 62),
    _fr4("2116", 53),
    _fr4("7628", 43),
    _loss_class("Mid loss", 3.8, 0.012, "0.010 to 0.015"),
    _loss_class("Low loss", 3.6, 0.007, "0.005 to 0.010"),
    _loss_class("Very low loss", 3.3, 0.003, "0.002 to 0.005"),
    _loss_class("Ultra low loss", 3.0, 0.0015, "under 0.002"),
)


def find(dk: float | None, df: float | None) -> Material | None:
    """The library's material with exactly this Dk and Df, if any."""
    return next((m for m in LIBRARY if m.dk == dk and m.df == df), None)
