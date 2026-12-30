"""The library of dielectrics offered in the stackup: a Dk and Df to pick
instead of typing them.

Every value here is **at 1 GHz**, the frequency the fast models take a
stackup's Dk and Df at (:func:`fysa.sim.loss.djordjevic_sarkar`'s default
``f_ref``). Picking a material is the same as typing its two numbers, for
Solve in 3D too, which takes them as they are at its own frequency. A value
known only at another frequency is converted by :func:`dk_at_1ghz`.

**Generic entries** are estimates, not a maker's data. A glass style such as
1080 is a weave, not a material: its Dk depends on the resin and on how much
of it there is, so each entry names the resin content it is for.
:func:`fr4_dk` gives those Dk values. Df is 0.02 throughout, the value FYSA
already uses for a standard FR-4 that states none (commonly quoted range
0.018 to 0.025). The loss classes stand for the better laminates, to see what
a move to one would bring. Each Df is a round figure inside the range commonly
quoted for its class (at 10 GHz, where FYSA's model gives almost the same Df
as at 1 GHz); there is no standard for the ranges. Each Dk is a typical value
chosen here, as the classes set none.

**EMC entries** are the typical Dk and Df printed in the datasheets that
Elite Material Co., Ltd. publishes at https://www.emctw.com, read on
2026-12-30. Only those numbers are taken. FYSA is not connected with the
company, and the product names are its own. Panasonic's figures are left out:
its site's terms ask for written permission first.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

#: Dk of E-glass and of standard FR-4 epoxy, and their densities (g/cm3).
#: Typical values; laminates differ.
GLASS_DK, RESIN_DK = 6.1, 3.2
GLASS_DENSITY, RESIN_DENSITY = 2.54, 1.35

EMC = "EMC"


def fr4_dk(resin_weight: float) -> float:
    """Estimated Dk of standard FR-4 with *resin_weight* (0 to 1) of its
    weight resin: the mean of glass and resin by volume."""
    resin = resin_weight / RESIN_DENSITY
    share = resin / (resin + (1.0 - resin_weight) / GLASS_DENSITY)
    return share * RESIN_DK + (1.0 - share) * GLASS_DK


def dk_at_1ghz(dk: float, df: float, ghz: float) -> float:
    """The Dk at 1 GHz of a material quoted at *ghz*, as the website's page on
    Dk and Df gives it: the fall that :func:`fysa.sim.loss.djordjevic_sarkar`
    ties to the loss. Its Df changes too little to convert."""
    return dk * (1.0 + 1.47 * df * math.log10(ghz))


@dataclass(frozen=True, slots=True)
class Material:
    """A dielectric of the library, with its Dk and Df at 1 GHz."""
    product: str
    #: What tells it from others of the product, such as its resin content.
    detail: str
    dk: float
    df: float
    note: str
    maker: str = ""
    #: The maker's product family, which groups a long list.
    series: str = ""

    @property
    def name(self) -> str:
        return f"{self.maker} {self.product}, {self.detail}".strip()


def _fr4(style: str, resin_percent: int) -> Material:
    return Material(f"FR-4 {style}", f"{resin_percent} % resin",
                    round(fr4_dk(resin_percent / 100), 1), 0.02,
                    f"Estimate for standard FR-4 on {style} glass with {resin_percent} % resin "
                    "by weight")


def _loss_class(name: str, dk: float, df: float, df_range: str) -> Material:
    return Material(name, "generic", dk, df,
                    f"Typical of the class (Df {df_range}), not of any one product. "
                    "Use the datasheet's values once you have chosen a laminate")


GENERIC: tuple[Material, ...] = (
    Material("FR-4", "general", 4.5, 0.02,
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

_S23, _S56, _S8 = "EM-2xx and EM-3xx", "EM-5xx and EM-6xx", "EM-8xx"
_SA, _SS = "EM-A", "EM-S"
#: EMC's datasheets: series, product, the GHz the values are quoted at, then
#: resin content by weight (%), Dk and Df. 0 % where the sheet gives none.
_EMC_SHEETS: tuple[tuple[str, str, float, tuple[tuple[int, float, float], ...]], ...] = (
    (_S23, "EM-285", 1, ((50, 4.2, 0.011),)),
    (_S23, "EM-355(D)", 2, ((70, 3.4, 0.013),)),
    (_S23, "EM-370(5)", 1, ((50, 4.3, 0.013),)),
    (_S23, "EM-370(D)", 1, ((50, 4.1, 0.011),)),
    (_S23, "EM-370(D)-15", 1, ((50, 4.1, 0.011),)),
    (_S23, "EM-370(Z)", 1, ((50, 4.4, 0.012), (70, 4.0, 0.014))),
    (_S23, "EM-370(Z)-15", 1, ((50, 4.4, 0.012), (70, 4.0, 0.014))),
    (_S23, "EM-390", 1, ((50, 4.0, 0.007), (70, 3.5, 0.008))),
    (_S56, "EM-526", 1, ((50, 4.0, 0.005), (70, 3.5, 0.006))),
    (_S56, "EM-528", 1, ((50, 4.0, 0.0047), (70, 3.6, 0.0044))),
    (_S56, "EM-528K", 1, ((50, 3.5, 0.0031), (70, 3.3, 0.0032))),
    (_S56, "EM-626", 1, ((55, 3.6, 0.0034), (70, 3.2, 0.0029))),
    (_S56, "EM-626K", 1, ((55, 3.2, 0.0020), (70, 3.0, 0.0019))),
    (_S8, "EM-825", 1, ((50, 4.4, 0.016),)),
    (_S8, "EM-825(I)", 1, ((50, 4.4, 0.016),)),
    (_S8, "EM-827", 1, ((50, 4.3, 0.019),)),
    (_S8, "EM-827(I)", 1, ((50, 4.3, 0.019),)),
    (_S8, "EM-828G", 1, ((50, 3.9, 0.008),)),
    (_S8, "EM-888", 1, ((50, 3.8, 0.0055),)),
    (_S8, "EM-888(S)", 1, ((50, 3.8, 0.0055),)),
    (_S8, "EM-888(S)(A)", 1, ((50, 3.8, 0.0055),)),
    (_S8, "EM-888K", 1, ((50, 3.3, 0.0047),)),
    (_S8, "EM-890", 1, ((55, 3.5, 0.0033), (70, 3.1, 0.0027))),
    (_S8, "EM-890K", 1, ((55, 3.1, 0.0019), (70, 2.9, 0.0018))),
    (_S8, "EM-890K(A)", 1, ((55, 3.1, 0.0019), (70, 2.9, 0.0018))),
    (_S8, "EM-891", 1, ((55, 3.8, 0.0041), (70, 3.3, 0.0035))),
    (_S8, "EM-891K", 1, ((55, 3.2, 0.0024), (70, 3.0, 0.0025))),
    (_S8, "EM-892K", 1, ((55, 3.11, 0.0014), (70, 2.93, 0.0012))),
    (_S8, "EM-892K(A)", 1, ((55, 3.11, 0.0014), (70, 2.93, 0.0012))),
    (_S8, "EM-892K2", 1, ((55, 3.00, 0.0010), (70, 2.85, 0.0010))),
    (_S8, "EM-892K2(A)", 1, ((55, 3.00, 0.0010), (70, 2.85, 0.0010))),
    (_SA, "EM-A30", 1, ((50, 4.3, 0.010), (70, 3.8, 0.011))),
    (_SA, "EM-A50", 10, ((50, 3.9, 0.007), (70, 3.4, 0.008))),
    (_SA, "EM-A56", 10, ((50, 3.7, 0.005), (70, 3.2, 0.004))),
    (_SA, "EM-A56K", 10, ((50, 3.2, 0.0029), (70, 3.0, 0.0027))),
    (_SA, "EM-A70K", 10, ((0, 3.1, 0.0018),)),
    (_SS, "EM-S370(Z)", 1, ((50, 4.4, 0.012), (70, 4.0, 0.014))),
    (_SS, "EM-S376", 1, ((50, 4.0, 0.005), (70, 3.5, 0.006))),
    (_SS, "EM-S526", 1, ((50, 4.0, 0.005), (70, 3.5, 0.006))),
    (_SS, "EM-S530", 1, ((50, 3.78, 0.0039), (70, 3.26, 0.0032))),
    (_SS, "EM-S530K", 1, ((50, 3.36, 0.0021), (70, 3.05, 0.0021))),
    (_SS, "EM-S532K", 1, ((55, 3.11, 0.0014), (70, 2.93, 0.0012))),
    (_SS, "EM-S570", 1, ((50, 4.5, 0.006),)),
)
_EMC_PRELIMINARY = frozenset({"EM-626", "EM-626K", "EM-A70K", "EM-S532K", "EM-S570"})


def _emc(series: str, product: str, ghz: float, resin: int, dk: float, df: float) -> Material:
    sheet = "preliminary datasheet" if product in _EMC_PRELIMINARY else "datasheet"
    note = f"Typical value from Elite Material Co.'s {sheet}, read in December 2026"
    if ghz != 1:
        note += (f". Quoted at {ghz:g} GHz (Dk {dk:g}, Df {df:g}); the Dk is converted to 1 GHz "
                 "and the Df kept, so it can read high against the others")
    return Material(product, f"{resin} % resin" if resin else "5 mil",
                    round(dk_at_1ghz(dk, df, ghz), 2), df, note, EMC, series)


LIBRARY: tuple[Material, ...] = GENERIC + tuple(
    _emc(series, product, ghz, *row) for series, product, ghz, rows in _EMC_SHEETS for row in rows)


def matches(dk: float | None, df: float | None) -> tuple[Material, ...]:
    """The library's materials with exactly this Dk and Df: often several, as
    products of one resin share their figures."""
    return tuple(m for m in LIBRARY if m.dk == dk and m.df == df)


def material_label(materials: Sequence[Material]) -> str:
    """One name for materials of the same values, naming each."""
    first = materials[0]
    if all((m.maker, m.detail) == (first.maker, first.detail) for m in materials):
        products = " / ".join(m.product for m in materials)
        return f"{first.maker} {products}, {first.detail}".strip()
    return " / ".join(m.name for m in materials)


def series_of(materials: Iterable[Material]) -> dict[str, list[Material]]:
    """*materials* by product family, in order."""
    out: dict[str, list[Material]] = {}
    for m in materials:
        out.setdefault(m.series, []).append(m)
    return out
