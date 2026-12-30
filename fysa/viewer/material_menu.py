"""The dielectric library as entries of a menu."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QMenu

from fysa.materials import LIBRARY, Material
from fysa.viewer.plain_text import plain


def add_library(menu: QMenu, pick: Callable[[Material], None],
                shown: Material | None = None) -> None:
    """Add each material of the library to *menu*, with its Dk and Df. *pick*
    is called with the one chosen; *shown* is ticked."""
    menu.setToolTipsVisible(True)
    menu.addSeparator()
    menu.addAction("Library\tDk / Df at 1 GHz").setEnabled(False)
    for m in LIBRARY:
        act = menu.addAction(f"{m.name}\t{m.dk:.2f} / {m.df:g}")
        act.setCheckable(True)
        act.setChecked(m is shown)
        act.setToolTip(plain(m.note))
        act.triggered.connect(lambda _on=False, m=m: pick(m))
