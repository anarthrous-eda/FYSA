"""The sidebar's Physical layers and Board Features controls.

Both follow FYPA's controls (fypa/viewer/panels/layers.py and
overlays.py) and use its widgets (eye, transparency, wire / solid, split,
colour; :mod:`fysa.viewer.fypa_copies.widgets`):

* **Physical layers** - an "All layers" row whose controls apply to every
  layer, then one row per copper layer: eye (show / hide the layer's
  copper), swatch (click it to change the layer's colour), name,
  transparency, wire / solid. Shift+click an eye to
  show only that layer; Shift+click it again to invert. Click a row to make
  that layer the active one (drawn on top, picked first); click it again to
  clear. FYPA's per-layer rail eye has no meaning in FYSA and is left out.
* **Board Features** - FYPA's rows (Components, Pads, Overlay,
  Designators, Vias, Plated TH, Non Plated TH, Board outline):
  ``[signals eye][all eye][colour] label … [split][transparency][fill]``.
  The two eyes are exclusive: hidden / on the selected and tagged signals
  only / everywhere (FYPA's "selected rails only" eye, in FYSA's terms).
  Two-sided rows split into Top and Bottom rows; the Vias row folds out a
  sub-row per via kind when the board has more than one.

Each panel keeps its state as a plain dict (:meth:`state` /
:meth:`set_state`) so the window can save it in the project file.
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fysa.viewer.canvas import FeatureDraw, TextDraw
from fysa.viewer.features import (
    BOTH,
    BOTTOM,
    DEFAULT_BOTTOM_COLOURS,
    DEFAULT_COLOURS,
    DEFAULT_VISIBLE,
    FEATURE_ROWS,
    NO_FILL_ROWS,
    NO_NET_ROWS,
    TOP,
    WIRE_BY_DEFAULT,
    BoardFeatures,
    items_on,
)
from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.fypa_copies.via_kinds import BOARD_VIA_KINDS, VIA_KIND_LABELS
from fysa.viewer.fypa_copies.widgets import (
    EyeButton,
    FillToggleButton,
    OverlayColorButton,
    SplitButton,
    TransparencyButton,
    _transparency_alpha,
)
from fysa.viewer.live_theme import themed_style
from fysa.viewer.plain_text import plain
from fysa.viewer.realistic import RealisticLook
from fysa.viewer.realistic_features import DEFAULT_COLOURS as REALISTIC_COLOURS
from fysa.viewer.realistic_features import ROWS as REALISTIC_ROWS
from fysa.viewer.realistic_features import Artwork, FeatureStyle
from fysa.viewer.viewer_icons import swatch

SIGNALS = "signals"
ALL = "all"


def style_list(lst: QListWidget) -> None:
    """FYPA's sidebar list look (fypa/viewer/ui_build.py): themed background,
    a 1 px border, alternating rows, a hover tint, no selection or focus
    frame."""
    lst.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    themed_style(lst, lambda t: (
        f"QListWidget {{ background-color: {t['bg']}; color: {t['fg']};"
        f"              border: 1px solid {t['border']}; padding: 2px;"
        f"              alternate-background-color: {t['bg_alt']}; }}"
        f"QListWidget::item:hover {{ background-color: {t['bg_hover']}; }}"))
    lst.setAlternatingRowColors(True)


def _row_item(lst: QListWidget, row: QWidget) -> QListWidgetItem:
    item = QListWidgetItem()
    item.setFlags(Qt.ItemFlag.ItemIsEnabled)
    lst.addItem(item)
    item.setSizeHint(row.sizeHint())
    lst.setItemWidget(item, row)
    return item


def _spacer(like: QWidget) -> QLabel:
    s = QLabel()
    s.setFixedSize(like.sizeHint())
    return s


# =====================================================================
# Physical layers
# =====================================================================

class LayersPanel(QWidget):
    """Copper layer visibility, transparency and style."""

    changed = Signal()
    activeChanged = Signal(object)          # layer id or None

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        style_list(self.list)
        self.list.itemClicked.connect(self._on_item_clicked)
        lay.addWidget(self.list)
        self.layers: list[tuple[int, str, str]] = []
        self.colours: dict[int, str] = {}
        self.swatches: dict[int, QToolButton] = {}
        self.eyes: dict[int, EyeButton] = {}
        self.transp: dict[int, TransparencyButton] = {}
        self.fills: dict[int, FillToggleButton] = {}
        self.items: dict[int, QListWidgetItem] = {}
        self.active: int | None = None
        self._isolated_key: object = None
        self._all_eye: EyeButton | None = None
        self._all_transp: TransparencyButton | None = None
        self._all_fill: FillToggleButton | None = None

    def set_layers(self, layers: list[tuple[int, str, str]], active: int | None) -> None:
        """``layers`` = (layer id, name, swatch colour), top to bottom."""
        self.layers = list(layers)
        self.colours = {lid: colour for lid, _name, colour in layers}
        self.swatches.clear()
        self.list.clear()
        self.eyes.clear()
        self.transp.clear()
        self.fills.clear()
        self.items.clear()
        self.active = active
        # "All layers": its controls fan out to every row.
        self._all_eye = EyeButton(visible=True, tip_show="Show copper on every layer",
                                  tip_hide="Hide copper on every layer")
        self._all_eye.toggled_visible.connect(self._on_all_eye)
        self._all_transp = TransparencyButton(step=0)
        self._all_transp.toggled_transparency.connect(self._on_all_transp)
        self._all_fill = FillToggleButton(solid=True)
        self._all_fill.toggled_fill.connect(self._on_all_fill)
        _row_item(self.list, self._row(self._all_eye, None, "All layers", True,
                                       self._all_transp, self._all_fill))
        for lid, name, _colour in layers:
            eye = EyeButton(visible=True, tip_show="Show this layer's copper",
                            tip_hide="Hide this layer's copper", shift_isolatable=True)
            eye.toggled_visible.connect(self._on_eye)
            eye.shift_clicked.connect(lambda lid=lid: self._isolate(lid))
            tr = TransparencyButton(step=0)
            tr.toggled_transparency.connect(lambda _s: self.changed.emit())
            fill = FillToggleButton(solid=True)
            fill.toggled_fill.connect(lambda _s: self._sync_all())
            row = self._row(eye, lid, name, False, tr, fill)
            self.items[lid] = _row_item(self.list, row)
            self.eyes[lid], self.transp[lid], self.fills[lid] = eye, tr, fill
        rows = len(layers) + 1
        self.list.setFixedHeight(min(rows, 18) * (self.list.sizeHintForRow(0) or 24) + 6)
        self._highlight()

    def _row(self, eye: EyeButton, lid: int | None, text: str, bold: bool,
             transp: TransparencyButton, fill: FillToggleButton) -> QWidget:
        w = QWidget()
        w.setObjectName("layerRow")
        w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        h = QHBoxLayout(w)
        h.setContentsMargins(2, 1, 6, 1)
        h.setSpacing(6)
        h.addWidget(eye)
        if lid is None:
            blank = QWidget()
            blank.setFixedSize(14, 14)
            h.addWidget(blank)
        else:
            sw = QToolButton()
            sw.setFixedSize(14, 14)
            sw.setIconSize(QSize(14, 14))
            sw.setCursor(Qt.CursorShape.PointingHandCursor)
            sw.setStyleSheet("QToolButton { border: none; padding: 0; background: transparent; }")
            sw.setAccessibleName(plain(f"{text} layer colour"))
            sw.clicked.connect(lambda: self._pick_colour(lid))
            self.swatches[lid] = sw
            self._set_colour(lid, self.colours[lid])
            h.addWidget(sw)
        name = QLabel(plain(text))
        weight = " font-weight: bold;" if bold else ""
        themed_style(name, lambda t: f"QLabel {{ color: {t['fg']};{weight} }}")
        h.addWidget(name)
        h.addStretch(1)
        h.addWidget(transp)
        h.addWidget(fill)
        return w

    def _default_colour(self, lid: int) -> str:
        return next(colour for k, _name, colour in self.layers if k == lid)

    def _set_colour(self, lid: int, colour: str) -> None:
        self.colours[lid] = colour
        button = self.swatches[lid]
        button.setIcon(QIcon(swatch(colour)))
        button.setToolTip(plain(
            f"Change this layer's colour ({colour}). Shift+click to reset it."))

    def _pick_colour(self, lid: int) -> None:
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
            colour = self._default_colour(lid)
        else:
            chosen = QColorDialog.getColor(QColor(self.colours[lid]), self, "Layer Colour")
            if not chosen.isValid():
                return
            colour = chosen.name()
        if colour != self.colours[lid]:
            self._set_colour(lid, colour)
            self.changed.emit()

    # --- state -------------------------------------------------------------------

    def visible(self) -> set[int]:
        return {lid for lid, e in self.eyes.items() if e.isVisibleState()}

    def opacity(self) -> dict[int, float]:
        return {lid: _transparency_alpha(t.step()) for lid, t in self.transp.items()}

    def solid(self) -> dict[int, bool]:
        return {lid: f.isSolid() for lid, f in self.fills.items()}

    def state(self) -> dict:
        return {"visible": sorted(self.visible()),
                "steps": {str(k): t.step() for k, t in self.transp.items()},
                "solid": {str(k): f.isSolid() for k, f in self.fills.items()},
                "colours": {str(k): c for k, c in self.colours.items()
                            if c != self._default_colour(k)},
                "active": self.active}

    def set_state(self, st: dict) -> None:
        if not st:
            return
        vis = set(st.get("visible", list(self.eyes)))
        for lid, e in self.eyes.items():
            e.setVisibleState(lid in vis, emit=False)
        for k, v in (st.get("steps") or {}).items():
            t = self.transp.get(int(k))
            if t is not None:
                t.setStep(int(v), emit=False)
        for k, v in (st.get("solid") or {}).items():
            f = self.fills.get(int(k))
            if f is not None:
                f.setSolid(bool(v), emit=False)
        for k, v in (st.get("colours") or {}).items():
            if int(k) in self.swatches and QColor(str(v)).isValid():
                self._set_colour(int(k), QColor(str(v)).name())
        act = st.get("active")
        if act in self.eyes:
            self.active = act
        self._sync_all()
        self._highlight()

    # --- handlers ----------------------------------------------------------------

    def _sync_all(self) -> None:
        if self._all_eye is not None:
            self._all_eye.setVisibleState(any(e.isVisibleState() for e in self.eyes.values()),
                                          emit=False)
        if self._all_fill is not None and self.fills:
            self._all_fill.setSolid(all(f.isSolid() for f in self.fills.values()), emit=False)
        self.changed.emit()

    def _on_eye(self, _on: bool) -> None:
        self._isolated_key = None
        self._sync_all()

    def _on_all_eye(self, on: bool) -> None:
        for e in self.eyes.values():
            e.setVisibleState(on, emit=False)
        self.changed.emit()

    def _on_all_transp(self, step: int) -> None:
        for t in self.transp.values():
            t.setStep(step, emit=False)
        self.changed.emit()

    def _on_all_fill(self, solid: bool) -> None:
        for f in self.fills.values():
            f.setSolid(solid, emit=False)
        self.changed.emit()

    def _isolate(self, lid: int) -> None:
        """Show only *lid*; the same Shift+click again inverts (FYPA's
        ``_apply_isolate_or_invert``)."""
        visible = self.visible()
        invert = visible == {lid} and self._isolated_key == lid
        if invert and len(self.eyes) == 1:
            return
        for k, e in self.eyes.items():
            e.setVisibleState((k == lid) != invert, emit=False)
        self._isolated_key = None if invert else lid
        self._sync_all()

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        lid = next((k for k, it in self.items.items() if it is item), None)
        if lid is None:
            return
        self.active = None if self.active == lid else lid
        self._highlight()
        self.activeChanged.emit(self.active)

    def set_active(self, lid: int | None) -> None:
        self.active = lid
        self._highlight()

    def apply_theme(self) -> None:
        self._highlight()

    def _highlight(self) -> None:
        bg = _T()["bg_selection"]
        for lid, item in self.items.items():
            w = self.list.itemWidget(item)
            if w is not None:
                w.setStyleSheet(f"QWidget#layerRow {{ background-color: {bg}; }}"
                                if lid == self.active else "")


# =====================================================================
# Board Features
# =====================================================================

class FeaturesPanel(QWidget):
    """Pads, components, silkscreen, designators, vias, holes, outline."""

    changed = Signal()
    ROWS = FEATURE_ROWS
    NO_NET = NO_NET_ROWS
    NO_FILL = NO_FILL_ROWS

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        style_list(self.list)
        lay.addWidget(self.list)
        self.features: BoardFeatures | Artwork | None = None
        self.st: dict[str, dict] = {}
        self.colours: dict[str, tuple[float, float, float]] = dict(DEFAULT_COLOURS)
        self.bottom_colours: dict[str, tuple[float, float, float]] = dict(DEFAULT_BOTTOM_COLOURS)
        self.kind_colours: dict[str, tuple[float, float, float]] = {}
        self.reset_state()

    @staticmethod
    def _default_row(key: str) -> dict:
        return {"vis": DEFAULT_VISIBLE.get(key), "solid": key not in WIRE_BY_DEFAULT,
                "alpha_step": 0}

    def reset_state(self) -> None:
        self.st = {}
        for key, _label, sides in self.ROWS:
            entry: dict = {"split": False, BOTH: self._default_row(key)}
            if sides:
                entry[TOP] = self._default_row(key)
                entry[BOTTOM] = self._default_row(key)
            if key == "vias":
                entry["kinds"] = {}
                entry["kinds_open"] = False
            self.st[key] = entry

    def set_features(self, features: BoardFeatures | Artwork | None) -> None:
        self.features = features
        self.rebuild()

    # --- persistence -------------------------------------------------------------

    def state(self) -> dict:
        return {"rows": self.st,
                "colours": {k: list(v) for k, v in self.colours.items()},
                "bottom_colours": {k: list(v) for k, v in self.bottom_colours.items()},
                "kind_colours": {k: list(v) for k, v in self.kind_colours.items()}}

    def set_state(self, d: dict) -> None:
        if not d:
            return
        for key, entry in (d.get("rows") or {}).items():
            if key in self.st and isinstance(entry, dict):
                for k, v in entry.items():
                    if isinstance(self.st[key].get(k), dict) and isinstance(v, dict):
                        self.st[key][k].update(v)
                    else:
                        self.st[key][k] = v
        for name, target in (("colours", self.colours), ("bottom_colours", self.bottom_colours),
                             ("kind_colours", self.kind_colours)):
            for k, v in (d.get(name) or {}).items():
                try:
                    target[k] = (float(v[0]), float(v[1]), float(v[2]))
                except (TypeError, ValueError, IndexError):
                    continue
        self.rebuild()

    # --- rows --------------------------------------------------------------------

    def via_kinds(self) -> dict[str, int]:
        counts = self.features.via_kind_counts if self.features is not None else {}
        return {k: counts[k] for k in BOARD_VIA_KINDS if counts.get(k)}

    def rebuild(self) -> None:
        self.list.clear()
        n = 0
        for key, label, sides in self.ROWS:
            if sides and self.st[key]["split"]:
                _row_item(self.list, self._row(key, TOP, f"Top {label}", splittable=True))
                _row_item(self.list, self._row(key, BOTTOM, f"Bottom {label}",
                                               splittable=False))
                n += 2
            else:
                _row_item(self.list, self._row(key, BOTH, label, splittable=sides))
                n += 1
            kinds = self.via_kinds()
            if key == "vias" and len(kinds) > 1 and self.st[key].get("kinds_open"):
                for kind, count in kinds.items():
                    _row_item(self.list, self._kind_row(kind, count))
                    n += 1
        self.list.setFixedHeight(n * (self.list.sizeHintForRow(0) or 24) + 6)

    def _eye_pair(self, current: str | None, has_signals: bool, what: str,
                  on_change: Callable[[str | None], None]) -> tuple[QWidget, EyeButton]:
        all_eye = EyeButton(visible=current == ALL, tip_show=f"Show {what} everywhere",
                            tip_hide=f"Hide {what} (shown everywhere)")
        if not has_signals:
            sig_slot: QWidget = _spacer(all_eye)
            sig_eye = None
        else:
            sig_eye = EyeButton(visible=current == SIGNALS,
                                tip_show=f"Show {what} on the selected and tagged signals only",
                                tip_hide=f"Hide {what} (shown on the selected and tagged "
                                         "signals only)")
            sig_slot = sig_eye

        def flip(scope: str, on: bool) -> None:
            other = sig_eye if scope == ALL else all_eye
            if on:
                if other is not None:
                    other.setVisibleState(False, emit=False)
                on_change(scope)
            else:
                on_change(None)

        all_eye.toggled_visible.connect(lambda on: flip(ALL, on))
        if sig_eye is not None:
            sig_eye.toggled_visible.connect(lambda on: flip(SIGNALS, on))
        return sig_slot, all_eye

    def _row(self, key: str, variant: str, text: str, *, splittable: bool) -> QWidget:
        sub = self.st[key][variant]
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(2, 1, 6, 1)
        h.setSpacing(4)
        kinds = self.via_kinds() if key == "vias" else {}
        mixed = key == "vias" and len({self._kind_vis(k) for k in kinds}) > 1

        def set_vis(v: str | None) -> None:
            sub["vis"] = v
            if key == "vias":
                self.st["vias"]["kinds"] = {}
            self.changed.emit()

        sig_slot, all_eye = self._eye_pair(sub["vis"], key not in self.NO_NET,
                                           text.lower(), set_vis)
        if mixed:
            kv = {self._kind_vis(k) for k in kinds}
            all_eye.setVisibleState(ALL in kv, partial=ALL in kv, emit=False)
            if isinstance(sig_slot, EyeButton):
                sig_slot.setVisibleState(SIGNALS in kv, partial=SIGNALS in kv, emit=False)
        h.addWidget(sig_slot)
        h.addWidget(all_eye)
        colour = self._colour_button(key, variant)
        colour.colorChanged.connect(lambda rgb: self._on_colour(key, variant, rgb))
        h.addWidget(colour)
        name = QLabel(plain(text))
        themed_style(name, lambda t: f"QLabel {{ color: {t['fg']}; }}")
        h.addWidget(name)
        if len(kinds) > 1:
            fold = QToolButton()
            fold.setAutoRaise(True)
            is_open = bool(self.st["vias"].get("kinds_open"))
            fold.setText("▾" if is_open else "▸")
            fold.setToolTip("Hide the via types" if is_open
                            else "List the via types (through, blind, buried, micro)")
            fold.clicked.connect(self._toggle_kinds)
            h.addWidget(fold)
        h.addStretch(1)
        if splittable:
            sp = SplitButton(split=self.st[key]["split"])
            sp.toggled_split.connect(lambda on: self._on_split(key, on))
            h.addWidget(sp)
        else:
            h.addWidget(_spacer(all_eye))
        tr = TransparencyButton(step=int(sub.get("alpha_step", 0) or 0))
        tr.toggled_transparency.connect(lambda s: self._set(sub, "alpha_step", s))
        h.addWidget(tr)
        if key in self.NO_FILL:
            h.addWidget(_spacer(all_eye))
        else:
            fill = FillToggleButton(solid=bool(sub.get("solid", True)))
            fill.toggled_fill.connect(lambda s: self._set(sub, "solid", s))
            h.addWidget(fill)
        return w

    def _colour_button(self, key: str, variant: str) -> OverlayColorButton:
        return OverlayColorButton(rgb=self._swatch(key, variant))

    def _kind_row(self, kind: str, count: int) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(2, 1, 6, 1)
        h.setSpacing(4)
        ind = QLabel()
        ind.setFixedWidth(14)
        h.addWidget(ind)
        label = VIA_KIND_LABELS[kind]

        def set_vis(v: str | None) -> None:
            st = self.st["vias"]
            st["kinds"][kind] = v
            states = {self._kind_vis(k) for k in self.via_kinds()}
            if len(states) == 1:
                st[BOTH]["vis"] = states.pop()
                st["kinds"] = {}
            QTimer.singleShot(0, self, self.rebuild)
            self.changed.emit()

        sig_slot, all_eye = self._eye_pair(self._kind_vis(kind), True,
                                           f"{label.lower()} vias", set_vis)
        h.addWidget(sig_slot)
        h.addWidget(all_eye)
        colour = OverlayColorButton(rgb=self.kind_colours.get(kind, self._swatch("vias", BOTH)))
        colour.colorChanged.connect(lambda rgb: self._on_kind_colour(kind, rgb))
        h.addWidget(colour)
        name = QLabel(plain(f"{label} ({count})"))
        themed_style(name, lambda t: f"QLabel {{ color: {t['fg']}; }}")
        h.addWidget(name)
        h.addStretch(1)
        return w

    def _kind_vis(self, kind: str) -> str | None:
        st = self.st["vias"]
        return st["kinds"].get(kind, st[BOTH]["vis"]) if kind in st["kinds"] \
            else st[BOTH]["vis"]

    def _set(self, sub: dict, k: str, v) -> None:
        sub[k] = v
        self.changed.emit()

    def _toggle_kinds(self) -> None:
        self.st["vias"]["kinds_open"] = not self.st["vias"].get("kinds_open")
        QTimer.singleShot(0, self, self.rebuild)

    def _on_split(self, key: str, split: bool) -> None:
        e = self.st[key]
        if split:
            # Both sides start as the merged row was.
            e[TOP] = dict(e[BOTH])
            e[BOTTOM] = dict(e[BOTH])
        else:
            e[BOTH] = dict(e[TOP])
        e["split"] = split
        QTimer.singleShot(0, self, self.rebuild)
        self.changed.emit()

    def _swatch(self, key: str, variant: str) -> tuple[float, float, float]:
        if variant == BOTTOM:
            return self.bottom_colours.get(key, self.colours[key])
        return self.colours[key]

    def _on_colour(self, key: str, variant: str, rgb) -> None:
        if variant == BOTTOM:
            self.bottom_colours[key] = tuple(rgb)
        else:
            self.colours[key] = tuple(rgb)
        self.changed.emit()

    def _on_kind_colour(self, kind: str, rgb) -> None:
        self.kind_colours[kind] = tuple(rgb)
        self.changed.emit()

    # --- what to draw ------------------------------------------------------------

    def _side_state(self, key: str, side: str) -> dict:
        e = self.st[key]
        if side in (TOP, BOTTOM) and e.get("split"):
            return e[side]
        return e[BOTH]

    def draws(self, signal_nets: frozenset[str]) -> list[FeatureDraw]:
        """The canvas draws for the current state; ``signal_nets`` are the
        nets of the selected and tagged signals (the signals eye)."""
        out: list[FeatureDraw] = []
        if not isinstance(self.features, BoardFeatures):
            return out
        # Bottom side first so the top reads on top in 2D.
        order = {BOTTOM: 0, BOTH: 1, TOP: 2}
        for (key, side, kindkey), mesh in sorted(self.features.meshes.items(),
                                                 key=lambda kv: order[kv[0][1]]):
            if key == "designators":
                continue
            sub = self._side_state(key, side)
            vis = self._kind_vis(mesh.kind) if key == "vias" and mesh.kind else sub["vis"]
            if vis is None or mesh.n_items == 0:
                continue
            items = None
            if vis == SIGNALS:
                items = items_on(mesh, signal_nets)
                if len(items) == 0:
                    continue
            rgb = (self.kind_colours.get(mesh.kind, self.colours["vias"]) if key == "vias"
                   else self._swatch(key, BOTTOM if side == BOTTOM else TOP))
            alpha = _transparency_alpha(int(sub.get("alpha_step", 0) or 0))
            solid = True if key in self.NO_FILL else bool(sub.get("solid", True))
            out.append(FeatureDraw(key=(key, side, kindkey), rgba=(*rgb, alpha),
                                   solid=solid, items=items))
        return out

    def text_draws(self, signal_nets: frozenset[str]) -> list[TextDraw]:
        out: list[TextDraw] = []
        if not isinstance(self.features, BoardFeatures):
            return out
        for t in self.features.texts:
            sub = self._side_state(t.key, t.side)
            vis = sub["vis"]
            if vis is None:
                continue
            if vis == SIGNALS and not any(n in signal_nets for n in t.nets):
                continue
            rgb = self._swatch(t.key, t.side)
            alpha = _transparency_alpha(int(sub.get("alpha_step", 0) or 0))
            out.append(TextDraw(t.text, t.x, t.y, t.height_mm, t.rotation_deg, t.mirrored,
                                (*rgb, alpha)))
        return out


class CopperColourButton(OverlayColorButton):
    """The realistic Copper row's swatch: a menu of bare copper, the pads'
    colour, or one picked."""

    bareChosen = Signal()
    matchChosen = Signal()

    def __init__(self, parent=None, *, rgb: tuple[float, float, float], choice: str) -> None:
        super().__init__(parent, rgb=rgb)
        self.choice = choice                      # "bare" | "match" | "own"
        self.setToolTip("Pick the copper's colour: bare copper, the pads' colour, or your own. "
                        "The solder mask covers most copper; hide it to see the colour.")

    def menu_of_choices(self) -> QMenu:
        menu = QMenu(self)
        for key, text, slot in (("bare", "Bare copper", self.bareChosen.emit),
                                ("match", "Match pads", self.matchChosen.emit),
                                ("own", "Pick a colour…", super()._on_clicked)):
            act = menu.addAction(text)
            act.setCheckable(True)
            act.setChecked(key == self.choice)
            act.triggered.connect(lambda _on=False, s=slot: s())
        return menu

    def _on_clicked(self) -> None:
        menu = self.menu_of_choices()
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.mapToGlobal(self.rect().bottomLeft()))


class RealisticFeaturesPanel(FeaturesPanel):
    """The realistic board's rows, each on every net, in the board's own
    materials until a colour is picked. Copper can instead follow the pads'
    colour (``colour`` in its row's state: bare, match or own)."""

    ROWS = REALISTIC_ROWS
    NO_NET = frozenset(key for key, _label, _sides in REALISTIC_ROWS)
    NO_FILL = NO_NET

    def __init__(self, parent=None) -> None:
        self._look = RealisticLook()
        super().__init__(parent)

    @staticmethod
    def _default_row(key: str) -> dict:
        return {"vis": ALL, "solid": True, "alpha_step": 0}

    def reset_state(self) -> None:
        super().reset_state()
        # Only the colours picked by hand: the rest follow the look.
        self.colours, self.bottom_colours, self.kind_colours = {}, {}, {}

    def set_look(self, look: RealisticLook) -> None:
        self._look = look
        self.rebuild()

    def _colour_button(self, key: str, variant: str) -> OverlayColorButton:
        if key != "copper":
            return super()._colour_button(key, variant)
        button = CopperColourButton(rgb=self._swatch(key, variant),
                                    choice=self._copper_choice(variant))
        button.bareChosen.connect(lambda: self._set_copper(variant, "bare"))
        button.matchChosen.connect(lambda: self._set_copper(variant, "match"))
        return button

    def _copper_choice(self, variant: str) -> str:
        return self._side_state("copper", variant).get("colour", "bare")

    def _set_copper(self, variant: str, choice: str) -> None:
        self._side_state("copper", variant)["colour"] = choice
        self._rebuild_soon()
        self.changed.emit()

    def _on_colour(self, key: str, variant: str, rgb) -> None:
        if key == "copper":
            self._side_state(key, variant)["colour"] = "own"
        super()._on_colour(key, variant, rgb)
        if key in ("copper", "pads"):
            self._rebuild_soon()                  # copper may show the pads' colour

    def _rebuild_soon(self) -> None:
        # Not at once: the button that asked for it is still in use.
        QTimer.singleShot(0, self, self.rebuild)

    def _swatch(self, key: str, variant: str) -> tuple[float, float, float]:
        if key == "copper" and self._copper_choice(variant) != "own":
            if self._copper_choice(variant) == "match":
                return self._swatch("pads", variant)
            return self._look.feature_colour(key, REALISTIC_COLOURS[key])
        own = self.colours.get(key)
        if variant == BOTTOM:
            own = self.bottom_colours.get(key, own)
        return own or self._look.feature_colour(key, REALISTIC_COLOURS[key])

    def styles(self) -> dict[tuple[str, str], FeatureStyle]:
        """How the realistic board draws each row: by (row, side), and by
        (row, via type) for the vias."""
        out: dict[tuple[str, str], FeatureStyle] = {}
        for key, _label, sides in self.ROWS:
            for side in (TOP, BOTTOM) if sides else ("",):
                sub = self._side_state(key, side)
                out[key, side] = FeatureStyle(
                    sub["vis"], self._swatch(key, side),
                    _transparency_alpha(int(sub.get("alpha_step", 0) or 0)))
        vias = out.pop(("vias", ""))
        for kind in BOARD_VIA_KINDS:
            out["vias", kind] = FeatureStyle(self._kind_vis(kind),
                                             self.kind_colours.get(kind, vias.rgb), vias.alpha)
        return out
