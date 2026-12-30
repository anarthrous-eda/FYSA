"""The dielectric library as entries of a menu."""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable

from PySide6.QtWidgets import QMenu

from fysa.materials import EMC, GENERIC, LIBRARY, Material, series_of
from fysa.viewer.plain_text import plain


def add_library(menu: QMenu, pick: Callable[[Material], None],
                shown: Collection[Material] | None = None) -> None:
    """Add each material of the library to *menu*, with its Dk and Df; a
    maker's are in a submenu, by product family. *pick* is called with the
    one chosen. Those of *shown* are ticked; None: the menu has no ticks."""
    def add(to: QMenu, materials: Iterable[Material]) -> None:
        to.setToolTipsVisible(True)
        for m in materials:
            text = f"{m.product}, {m.detail}"
            act = to.addAction(f"{text}\t{m.dk:.2f} / {m.df:g}")
            act.setToolTip(plain(m.note))
            if shown is not None:
                act.setCheckable(True)
                act.setChecked(m in shown)
            act.triggered.connect(lambda _on=False, m=m: pick(m))

    menu.addSeparator()
    menu.addAction("Library\tDk / Df at 1 GHz").setEnabled(False)
    add(menu, GENERIC)
    menu.addSeparator()
    maker = menu.addMenu("EMC (Elite Material Co.)")
    for series, materials in series_of(m for m in LIBRARY if m.maker == EMC).items():
        add(maker.addMenu(series), materials)
