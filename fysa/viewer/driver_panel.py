"""One signal's driver, in Simulation > Drivers and receivers: what it sends, a
clock or data at its own frequency (:mod:`fysa.sim.stimulus`), and how it is
modelled, which is one of:

* **Default**: the simulation settings;
* **IBIS file**: the file of its part, and which of the file's models where it
  offers the pin several. Where it offers none, as when it doesn't list the
  pin, any of its models can be picked (:func:`pick_ibis_model`);
* **My own values**: the pin, or the pair it is a leg of, described as an SI
  Lab ideal driver (:mod:`fysa.sim.driver_setup`);
* **Default, with own R or C**: the settings with the pin's own resistance or
  capacitance (``models.pins``). It is offered only where the pin has such
  values, which come before an IBIS file.

The choice is not stored by itself: it is what the project's models make of
the pin (:meth:`DriverPanel.mode`), so an older project shows what it is
simulated with. Choosing another one keeps the values of the last in
``models.unused``, and choosing it again brings them back.

All of it is used by the Noise and Signal Integrity tabs, the All pairs page
and SI Lab."""
from __future__ import annotations

import logging
import math
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from fysa.project_file import PIN_DRIVER
from fysa.sim.driver_setup import DriverSetup
from fysa.sim.models import DRIVER, NO_IBIS, ModelSet, PinModel
from fysa.sim.settings import SimSettings
from fysa.sim.stimulus import CLOCK, DATA, MIN_RATE_HZ, DriverStimulus
from fysa.viewer.plain_text import plain

log = logging.getLogger(__name__)

#: key, label, which drivers have it (None: all), tooltip.
FIELDS: tuple[tuple[str, str, bool | None, str], ...] = (
    ("v_low_v", "Low level (V)", False, "The output's low voltage with no load."),
    ("v_high_v", "High level (V)", False, "The output's high voltage with no load."),
    ("vod_v", "Open-circuit swing (V)", True,
     "|Vp - Vn| with no load. Into a load R across the pair it is this times R / (R + 2 Rout): "
     "0.7 V and 50 ohm per leg into 100 ohm gives 0.35 V."),
    ("vcm_v", "Common mode (V)", True,
     "The voltage both legs swing about. Signal Integrity and SI Lab use it. All pairs and "
     "Noise work with the swing alone, so it does not change their results."),
    ("r_out_ohm", "Resistance (Ω)", None, "Output resistance; of each leg of a pair."),
    ("rise_ps", "Rise time (ps)", None, "10-90 %."),
    ("fall_ps", "Fall time (ps)", None, "10-90 %."),
    ("skew_ps", "N after P (ps)", True, "The N leg switches this much later than the P leg."),
)

PATTERN_NAMES = (("", "As in the settings"), (CLOCK, "Clock"), (DATA, "Random data"))
PATTERN_TIP = (
    "As in the settings: Noise uses the Activity setting and the Signal Integrity eye is random data at one "
    "bit per clock cycle. Clock: this driver toggles all the time, and the Signal Integrity eye is that "
    "clock. Random data: at the bit rate typed below.")
RATE_TIP = ("This driver's own frequency. Blank: the Clock frequency setting (Simulation > "
            "Settings > Aggressor drive). For random data it is the bit rate.")
IBIS_TIP = ("The part's IBIS file offers this pin these models, such as drive strengths. The "
            "first is the file's default.")
IBIS_PICK_TIP = ("The file does not say which model this pin has. Pick any model of the file: "
                 "you can search them by name, type or pin.")

#: How a driver is modelled (see the module's docstring).
DEFAULT, IBIS, OWN, OWN_RC = "default", "ibis", "own", "own_rc"
MODEL_NAMES = ((DEFAULT, "Default"), (IBIS, "IBIS file"), (OWN, "My own values"))
OWN_RC_NAME = "Default, with own R or C"
MODEL_TIP = (
    "Default: the simulation settings (Simulation > Settings > Aggressor drive). IBIS file: the "
    "file of the driver's part. My own values: levels, resistance and edges typed here, as for "
    "an ideal driver in SI Lab. What you typed is kept when you choose another.")

#: key in ``models.pins``, label, units of the box per stored unit, tooltip.
PIN_FIELDS: tuple[tuple[str, str, float, str], ...] = (
    ("r", "Resistance (Ω)", 1.0,
     "This pin's output resistance, in series with the output. Blank: the settings."),
    ("c", "C to ground (pF)", 1e12, "This pin's capacitance to ground. Blank: none is added."),
    ("rise_s", "Edge (ns)", 1e9,
     "10-90 % edge of this pin. Blank: the edge of its part (Simulation > Parts and power), "
     "else the IBIS file's, else the settings'."),
)


class DriverPanel(QWidget):
    #: Shows the pin *choose* gives, ``((part, pin), net)`` or None. *browse*
    #: asks for the IBIS file and component of a part; None: none was picked.
    def __init__(self, window, parent=None, *,
                 choose: Callable[[], tuple[tuple[str, str], str] | None],
                 browse: Callable[[str], tuple[str, str] | None]) -> None:
        super().__init__(parent)
        self.main = window
        self._choose = choose
        self._browse = browse
        self._loading = False
        self._labels: list[QLabel] = []
        #: The pin shown and its net.
        self.pin: tuple[str, str] | None = None
        self.net: str | None = None
        self._pairs_of: tuple[object, dict[str, tuple[str, str]]] | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.head = QLabel("")
        self.head.setWordWrap(True)
        lay.addWidget(self.head)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        self.pattern = QComboBox()
        for key, name in PATTERN_NAMES:
            self.pattern.addItem(name, key)
        self.rate = QLineEdit()
        self.rate_label = QLabel()
        self.model = QComboBox()
        for key, name in MODEL_NAMES:
            self.model.addItem(name, key)
        self._row(form, QLabel("Pattern"), self.pattern, PATTERN_TIP)
        self._row(form, self.rate_label, self.rate, RATE_TIP)
        self._row(form, QLabel("Driver model"), self.model, MODEL_TIP)
        self.pattern.currentIndexChanged.connect(self._on_sends)
        self.rate.editingFinished.connect(self._on_sends)
        self.model.currentIndexChanged.connect(self._on_model)
        lay.addLayout(form)

        self.file_body = QWidget()
        self.file_form = QFormLayout(self.file_body)
        self.file_form.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.file = QLabel()
        self.file.setWordWrap(True)
        self.file_change = QPushButton("Change…")
        self.file_change.setToolTip("Another IBIS file for this part. To take the file away from "
                                    "the part, use Simulation > Parts and power.")
        self.file_change.clicked.connect(self._on_browse)
        row.addWidget(self.file, 1)
        row.addWidget(self.file_change)
        self._labels.append(QLabel("File"))
        self.file_form.addRow(self._labels[-1], row)
        self.ibis = QComboBox()
        self.ibis.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.ibis.currentIndexChanged.connect(self._on_ibis)
        self._row(self.file_form, QLabel("IBIS model"), self.ibis, IBIS_TIP)
        # In its place where the file offers the pin none.
        self.ibis_pick = QPushButton()
        self.ibis_pick.setStyleSheet("text-align: left;")
        # As in SI Lab: a long name must not widen the panel.
        self.ibis_pick.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.ibis_pick.clicked.connect(self._on_ibis_pick)
        self._row(self.file_form, QLabel("IBIS model"), self.ibis_pick, IBIS_PICK_TIP)
        lay.addWidget(self.file_body)

        self.diff = QCheckBox("Differential")
        self.diff.toggled.connect(self._on_diff)
        lay.addWidget(self.diff)
        self.body = QWidget()
        self.form = QFormLayout(self.body)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.edits: dict[str, QLineEdit] = {}
        for key, label, _for, tip in FIELDS:
            e = self.edits[key] = QLineEdit()
            e.editingFinished.connect(self._on_edit)
            self._row(self.form, QLabel(label), e, tip)
        lay.addWidget(self.body)

        self.pin_body = QWidget()
        self.pin_form = QFormLayout(self.pin_body)
        self.pin_form.setContentsMargins(0, 0, 0, 0)
        self.pin_edits: dict[str, QLineEdit] = {}
        for key, label, _scale, tip in PIN_FIELDS:
            e = self.pin_edits[key] = QLineEdit()
            e.editingFinished.connect(self._on_pin_edit)
            self._row(self.pin_form, QLabel(label), e, tip)
        lay.addWidget(self.pin_body)

        self.used = QLabel("")
        self.used.setWordWrap(True)
        lay.addWidget(self.used)
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        lay.addWidget(self.problem)
        # The forms change with the driver model: one width keeps the boxes in line.
        wide = max(lab.sizeHint().width() for lab in self._labels)
        for lab in self._labels:
            lab.setMinimumWidth(wide)
        self.refresh()

    def _row(self, form: QFormLayout, label: QLabel, w: QWidget, tip: str) -> None:
        self._labels.append(label)
        label.setToolTip(plain(tip))
        w.setToolTip(plain(tip))
        form.addRow(label, w)

    # --- what is shown ----------------------------------------------------------

    def _models(self) -> ModelSet:
        return ModelSet.from_dict(self.main.project.models if self.main.project else None)

    def _found(self) -> tuple[str, DriverSetup, bool] | None:
        return self._models().driver_setup(*self.pin) if self.pin else None

    def mode(self) -> str:
        """How the pin is modelled, from what the project holds for it."""
        assert self.pin is not None
        ms = self._models()
        ov = ms.pins.get(".".join(self.pin)) or {}
        if ms.driver_setup(*self.pin) is not None:
            return OWN
        if ov.get("r") is not None or ov.get("c") is not None:
            return OWN_RC
        return IBIS if ms.part(self.pin[0]).get("ibis") and not ms.ibis_off(*self.pin) else DEFAULT

    def _mate(self) -> tuple[str, str] | None:
        """``(positive pin, negative pin)`` of the pair the pin is a leg of,
        both on its part; None if it is not one."""
        board = self.main.board
        if board is None or self.pin is None or self.net is None:
            return None
        if self._pairs_of is None or self._pairs_of[0] is not board:
            from fysa.importers.netclasses import design_classes
            by_net = {n: (p.positive, p.negative) for p in design_classes(board).diff_pairs
                      for n in (p.positive, p.negative)}
            self._pairs_of = (board, by_net)
        nets = self._pairs_of[1].get(self.net)
        if nets is None:
            return None
        des, pin = self.pin
        other = nets[1] if self.net == nets[0] else nets[0]
        comp = next((c for c in board.components if c.designator == des), None)
        mate = next((p.designator for p in comp.pins if p.net == other), None) if comp else None
        if mate is None:
            return None
        mine, its = f"{des}.{pin}", f"{des}.{mate}"
        return (mine, its) if self.net == nets[0] else (its, mine)

    def refresh(self) -> None:
        got = self._choose()
        self.pin, self.net = got if got is not None else (None, None)
        if self.pin is None:
            return
        self._loading = True
        try:
            ms, mode, found = self._models(), self.mode(), self._found()
            mate = self._mate()
            self.head.setText(plain(self._title(found, mate)))
            self._say("")
            self._show_sends(ms)
            self._show_mode(ms, mode)
            is_diff = found[1].diff if found else mate is not None
            self.diff.setVisible(found is not None)
            self.diff.setEnabled(mate is not None or is_diff)
            self.diff.setChecked(is_diff)
            self.diff.setToolTip("One driver for both legs of the pair" if mate or is_diff else
                                 "This pin's net is not a leg of a differential pair with "
                                 "both legs on this part")
            self.body.setVisible(found is not None)
            if found is not None:
                self._show(found[1])
        finally:
            self._loading = False

    def _title(self, found, mate) -> str:
        assert self.pin is not None
        if found is not None and found[1].diff:
            return f"{found[0]} / {found[1].n_pin} (P / N)"
        if found is None and mate is not None:
            return f"{mate[0]} / {mate[1]} (P / N): what you set here goes to both"
        return f"{self.pin[0]}.{self.pin[1]} on {self.net}"

    def _show(self, s: DriverSetup) -> None:
        for key, _label, for_diff, _tip in FIELDS:
            self.form.setRowVisible(self.edits[key], for_diff is None or for_diff == s.diff)
            self.edits[key].setText(f"{getattr(s, key):.6g}")

    def _show_sends(self, ms: ModelSet) -> None:
        assert self.pin is not None
        s = SimSettings.from_dict(self.main.project.sim_settings)
        st = ms.stimulus(*self.pin) or DriverStimulus()
        act = ms.activity(*self.pin, s)
        self.pattern.setCurrentIndex(self.pattern.findData(st.pattern))
        self.rate_label.setText("Data rate (Mb/s)" if st.pattern == DATA else "Frequency (MHz)")
        self.rate.setText(f"{st.rate_hz / 1e6:.9g}" if st.rate_hz else "")
        self.rate.setPlaceholderText(f"{s.clock_hz / 1e6:g} (from the settings)")
        m = ms.pin_model(*self.pin, DRIVER, s)
        rise = m.rise_s or s.rise_s
        if act.own and act.too_slow(rise, m.drive.fall_s if m.drive else rise):
            self._say(f"The edges are too slow for a {act.describe()}: the driver never reaches "
                      "its levels.")

    def _show_mode(self, ms: ModelSet, mode: str) -> None:
        """The driver model and the fields it has."""
        assert self.pin is not None
        s = SimSettings.from_dict(self.main.project.sim_settings)
        key = ".".join(self.pin)
        parked = ms.unused.get(key) or {}
        offered = mode == OWN_RC or "r" in parked or "c" in parked
        at = self.model.findData(OWN_RC)
        if offered and at < 0:
            self.model.addItem(OWN_RC_NAME, OWN_RC)
        elif not offered and at >= 0:
            self.model.removeItem(at)
        self.model.setCurrentIndex(self.model.findData(mode))

        self.file_body.setVisible(mode == IBIS)
        spec = ms.part(self.pin[0])
        path, comp = str(spec.get("ibis") or ""), str(spec.get("component") or "")
        self.file.setText(plain(Path(path).name + (f", {comp}" if comp else "")))
        self.file.setToolTip(plain(f"{path}\nUsed for the other pins of {self.pin[0]} too."))
        choices = ms.ibis_choices(*self.pin) if mode == IBIS else []
        self.ibis.clear()
        for i, (name, text) in enumerate(choices):
            self.ibis.addItem(name + (f" ({text})" if text else ""), name if i else "")
        self.ibis.setCurrentIndex(max(self.ibis.findData(ms.ibis_choice(*self.pin)), 0))
        self.ibis.setEnabled(len(choices) > 1)
        self.file_form.setRowVisible(self.ibis, bool(choices))
        unmatched = ms.ibis_unmatched(*self.pin) if mode == IBIS else ""
        picked = ms.ibis_picked(*self.pin)
        # "&&" shows as "&": a single one would mark a shortcut letter.
        self.ibis_pick.setText(picked.replace("&", "&&") or "Choose IBIS Model…")
        self.ibis_pick.setAccessibleName(f"IBIS model: {picked or 'none chosen'}")
        self.file_form.setRowVisible(self.ibis_pick, bool(unmatched))

        ov = ms.pins.get(key) or {}
        for k, _label, scale, _tip in PIN_FIELDS:
            e = self.pin_edits[k]
            e.setText(pin_text(ov.get(k), scale))
            # An R or C would switch the IBIS file off, and a setup has an R
            # and edges of its own.
            self.pin_form.setRowVisible(e, {"r": mode in (DEFAULT, OWN_RC), "c": mode != IBIS,
                                            "rise_s": mode != OWN}[k])
        blank = replace(ms, pins={**ms.pins, key: {k: v for k, v in ov.items() if k != "rise_s"}})
        edge = blank.pin_model(*self.pin, DRIVER, s)
        origin = (f"from {self.pin[0]}" if blank.rise_s(*self.pin) else
                  "from the IBIS file" if edge.source.startswith("IBIS") and edge.rise_s else
                  "from the settings")
        self.pin_edits["r"].setPlaceholderText(f"{s.driver_r_ohm:g} (from the settings)")
        self.pin_edits["c"].setPlaceholderText("none")
        self.pin_edits["rise_s"].setPlaceholderText(
            f"{(edge.rise_s or s.rise_s) * 1e9:.4g} ({origin})")

        m = ms.pin_model(*self.pin, DRIVER, s)
        self.used.setVisible(mode != OWN)
        self.used.setText(plain(
            f"Simulated as {describe(m)}, {(m.rise_s or s.rise_s) * 1e9:.4g} ns edges"))
        if mode == IBIS and not (m.kind == DRIVER and m.source.startswith("IBIS")):
            self._say("The file has no output model for this pin, so it can't drive the signal "
                      "with it." if m.source.startswith("IBIS") else
                      f"{unmatched} The settings are used until you choose an IBIS model above."
                      if unmatched else
                      "The file could not be used for this pin: the settings are used.")

    def _say(self, text: str) -> None:
        self.problem.setText(plain(text))
        self.problem.setVisible(bool(text))

    # --- changes ----------------------------------------------------------------

    def _legs(self) -> list[str]:
        """The pins one driver here covers: both legs of a pair."""
        assert self.pin is not None
        found = self._found()
        if found is not None:
            return [k for k in (found[0], found[1].n_pin) if k]
        return list(self._mate() or (".".join(self.pin),))

    def _on_browse(self) -> None:
        """Another file for the driver's part."""
        got = self._browse(self.pin[0]) if self.pin is not None else None
        if got is None or self.pin is None:
            return
        for p in self._legs():                  # else the new file can move the assumed driver
            self._make_driver(*p.split(".", 1))
        self._keep("parts", with_ibis(self.main.project.models.get("parts"), self.pin[0], *got))

    def _on_model(self, *_a) -> None:
        """Another driver model was chosen. Qt is let finish with the list
        first: :meth:`set_mode` fills it again."""
        if not self._loading and self.pin is not None:
            pin, mode = self.pin, self.model.currentData()
            QTimer.singleShot(0, self, lambda: self.set_mode(mode) if self.pin == pin else None)

    def set_mode(self, mode: str) -> None:
        """Model the driver as *mode*. What the last one had is kept in
        ``models.unused``; what this one had before comes back."""
        if self.pin is None or mode == self.mode():
            return
        file = None
        if mode == IBIS and not self._models().part(self.pin[0]).get("ibis"):
            file = self._browse(self.pin[0])
            if file is None:
                self.refresh()                  # no file: as it was
                return
        if mode == OWN:
            pair = self._mate()
            key, setup = self._parked_setup() or (
                pair[0] if pair else ".".join(self.pin), self._seed(pair))
            self._store(key, setup)
            return
        legs, found = self._legs(), self._found()
        models = deepcopy(self.main.project.models)
        if file is not None:
            models["parts"] = with_ibis(models.get("parts"), self.pin[0], *file)
        drivers, pins, chosen, unused = (models.setdefault(k, {}) for k in (
            "drivers", "pins", "pin_ibis", "unused"))
        if found is not None:
            drivers.pop(found[0], None)
            unused.setdefault(found[0], {})["setup"] = found[1].to_dict()
        for p in legs:
            spec, kept = pins.setdefault(p, {}), unused.setdefault(p, {})
            if mode == OWN_RC:
                spec.update({k: kept.pop(k) for k in ("r", "c") if k in kept})
            else:
                rc = {k: v for k in ("r", "c") if (v := spec.pop(k, None)) is not None}
                if rc:
                    for k in ("r", "c"):
                        kept.pop(k, None)
                    kept.update(rc)
            has_file = bool(self._models().part(p.split(".", 1)[0]).get("ibis"))
            if mode == DEFAULT and has_file and chosen.get(p) != NO_IBIS:
                if chosen.get(p):
                    kept["ibis"] = chosen[p]
                chosen[p] = NO_IBIS
            elif mode == IBIS and chosen.get(p) == NO_IBIS:
                del chosen[p]
                if name := kept.pop("ibis", None):
                    chosen[p] = name
            for d in (pins, unused):
                if not d[p]:
                    del d[p]
            self._make_driver(*p.split(".", 1))
        self._save({k: v for k, v in models.items() if v or k not in (
            "drivers", "pins", "pin_ibis", "unused")})

    def _parked_setup(self) -> tuple[str, DriverSetup] | None:
        """The pin's own values from before another model was chosen."""
        assert self.pin is not None
        pin = ".".join(self.pin)
        for key, d in self._models().unused.items():
            s = DriverSetup.from_dict(d.get("setup")) if isinstance(d, dict) else None
            if s is not None and pin in (key, s.n_pin):
                return key, s
        return None

    def _on_pin_edit(self) -> None:
        """A resistance, capacitance or edge of the pin's own was typed."""
        if self._loading or self.pin is None:
            return
        old = self._models().pins.get(".".join(self.pin)) or {}
        change: dict[str, float | None] = {}
        for k, label, scale, _tip in PIN_FIELDS:
            text = self.pin_edits[k].text().strip()
            if text == pin_text(old.get(k), scale):
                continue
            v = pin_value(k, text, scale)
            if v is None and text:
                self._say(f"Not saved. {label}: type a number"
                          f"{' of 0 or more' if k == 'c' else ' above 0'}.")
                return
            change[k] = v
        if not change:
            return
        models = deepcopy(self.main.project.models)
        pins, unused = models.setdefault("pins", {}), models.get("unused") or {}
        for p in self._legs():
            spec = pins.setdefault(p, {})
            for k, v in change.items():
                spec.pop(k, None)
                if v is not None:
                    spec[k] = v
                    if k in ("r", "c") and p in unused:
                        # In place of the ones switched off.
                        unused[p] = {i: x for i, x in unused[p].items() if i not in ("r", "c")}
                        if not unused[p]:
                            del unused[p]
            if not spec:
                del pins[p]
            if any(v is not None for v in change.values()):
                self._make_driver(*p.split(".", 1))
        self._save({k: v for k, v in models.items() if v or k not in ("pins", "unused")})

    def _on_sends(self, *_a) -> None:
        """The pattern or the frequency was changed."""
        if self._loading or self.pin is None:
            return
        text = self.rate.text().strip()
        try:
            rate = float(text) * 1e6 if text else 0.0
        except ValueError:
            rate = math.nan
        if text and not (math.isfinite(rate) and rate >= MIN_RATE_HZ):
            self._say(f"Not saved. {self.rate_label.text()}: type a number above 0.")
            return
        old = self._models().stimulus(*self.pin) or DriverStimulus()
        if abs(rate - old.rate_hz) <= 1e-8 * rate:
            rate = old.rate_hz                  # unchanged (the display rounds)
        new = DriverStimulus(rate, self.pattern.currentData())
        if new == old:
            self._say("")
            return
        w, legs = self.main, self._legs()
        stimuli = {k: d for k, d in (w.project.models.get("stimuli") or {}).items()
                   if k not in legs}
        if new != DriverStimulus():
            for p in legs:
                stimuli[p] = new.to_dict()
                self._make_driver(*p.split(".", 1))
        self._keep("stimuli", stimuli)

    def _on_ibis(self, *_a) -> None:
        if self._loading or self.pin is None:
            return
        name = self.ibis.currentData() or ""
        ms = self._models()
        chosen = dict(self.main.project.models.get("pin_ibis") or {})
        for p in self._legs():
            chosen.pop(p, None)
            if name and name in dict(ms.ibis_choices(*p.split(".", 1))):
                chosen[p] = name
        self._keep("pin_ibis", chosen)

    def _on_ibis_pick(self) -> None:
        """Pick any model of the file, for the legs it offers none."""
        if self.pin is None:
            return
        pin, ms = self.pin, self._models()
        name = pick_ibis_model(self, ms, *pin, driver=True)
        if name is None or self.pin != pin:
            return
        chosen = dict(self.main.project.models.get("pin_ibis") or {})
        for p in self._legs():
            q = p.split(".", 1)
            if ms.ibis_unmatched(*q):
                chosen[p] = name
            self._make_driver(*q)
        self._keep("pin_ibis", chosen)

    def _keep(self, key: str, values: dict) -> None:
        """Put *values* in the project's models as *key* (none: without it)."""
        models = {k: v for k, v in self.main.project.models.items() if k != key}
        if values:
            models[key] = values
        self._save(models)

    def _save(self, models: dict) -> None:
        w = self.main
        parts = models.get("parts") != w.project.models.get("parts")
        w.project.models = models
        if parts:
            w.sim_setup.show_models()
        w.driver_setup_changed()

    def _seed(self, pair: tuple[str, str] | None) -> DriverSetup:
        """A setup that says what the pin is simulated with now."""
        assert self.pin is not None
        w = self.main
        s = SimSettings.from_dict(w.project.sim_settings)
        if pair is not None:
            swing, r, rise = s.tx_swing_v, s.tx_r_ohm, s.tx_rise_s
            try:
                from fysa import profiles
                from fysa.targets import net_targets
                t = net_targets(w.board, w.project).get(self.net)
                p = profiles.get(t.profile) if t is not None and t.diff else None
                if p is not None and p.has_channel:
                    swing, rise, r = p.tx_swing_v or swing, p.tx_rise_s or rise, p.z_ohm / 2
            except Exception as e:  # noqa: BLE001 - the settings' values then
                log.debug("No profile for %s: %s", self.net, e)
            ps = round(rise * 1e12, 4)
            return DriverSetup(diff=True, vod_v=round(2 * swing, 6), r_out_ohm=r, rise_ps=ps,
                               fall_ps=ps, n_pin=pair[1])
        m = self._models().pin_model(*self.pin, DRIVER, s)
        ps = round((m.rise_s or s.rise_s) * 1e12, 4)
        return DriverSetup(v_high_v=round(m.v_swing or s.v_io, 6) or 3.3,
                           r_out_ohm=round(m.r_ohm or s.driver_r_ohm, 4) or 40.0,
                           rise_ps=ps, fall_ps=ps)

    def _on_diff(self, on: bool) -> None:
        found = self._found()
        if self._loading or found is None or self.pin is None:
            return
        s = found[1]
        pair = self._mate()
        if on and pair is not None:
            self._store(pair[0], replace(
                s, diff=True, n_pin=pair[1], vod_v=round(s.v_high_v - s.v_low_v, 6),
                vcm_v=round((s.v_high_v + s.v_low_v) / 2, 6)))
        elif not on:
            leg = s.leg()
            self._store(".".join(self.pin), replace(
                s, diff=False, n_pin="", skew_ps=0.0, v_low_v=round(leg.v_low, 6),
                v_high_v=round(leg.v_high, 6)))

    def _on_edit(self) -> None:
        found = self._found()
        if self._loading or found is None:
            return
        key, s, _neg = found
        values: dict[str, float] = {}
        problem = ""
        for name, label, for_diff, _tip in FIELDS:
            if for_diff is not None and for_diff != s.diff:
                continue
            text = self.edits[name].text().strip()
            if text == f"{getattr(s, name):.6g}":
                continue                        # unchanged (the display rounds)
            try:
                values[name] = float(text)
            except ValueError:
                problem = f"{label}: type a number."
                break
        if not problem:
            new = replace(s, **values)
            problem = new.problem()
            if not problem and new != s:
                self._store(key, new)
                return
        self._say(f"Not saved. {problem}" if problem else "")

    def _store(self, key: str, setup: DriverSetup) -> None:
        """Keep *setup* under *key* in place of any that covers its pins."""
        w = self.main
        assert w.project is not None and self.pin is not None
        pins = {".".join(self.pin), key, setup.n_pin}
        old = self._found()
        if old is not None:
            pins |= {old[0], old[1].n_pin}
        pins.discard("")

        def others(setups: dict) -> dict:
            return {k: d for k, d in setups.items()
                    if k not in pins and not (d.get("diff") and d.get("n_pin") in pins)}
        for p in filter(None, (key, setup.n_pin)):
            self._make_driver(*p.split(".", 1))
        models = {k: v for k, v in w.project.models.items() if k not in ("drivers", "unused")}
        models["drivers"] = {**others(w.project.models.get("drivers") or {}),
                             key: setup.to_dict()}
        # The setups switched off for these pins are now this one.
        unused = {k: dict(d) for k, d in (w.project.models.get("unused") or {}).items()}
        off = {k: d["setup"] for k, d in unused.items() if isinstance(d.get("setup"), dict)}
        for k in off.keys() - others(off).keys():
            del unused[k]["setup"]
        if unused := {k: d for k, d in unused.items() if d}:
            models["unused"] = unused
        self._save(models)

    def _make_driver(self, designator: str, pin: str) -> None:
        make_driver(self.main, designator, pin)


def describe(m: PinModel) -> str:
    """A pin's model in the words of this page (results say "override")."""
    return m.describe().replace("(override)", "(own R or C)")


def pin_text(v: float | None, scale: float) -> str:
    """A value of ``models.pins`` as its box shows it."""
    return "" if v is None else f"{v * scale:.6g}"


def pin_value(key: str, text: str, scale: float) -> float | None:
    """What was typed for *key* of ``models.pins``; None if it can't be used."""
    try:
        v = float(text) / scale
    except ValueError:
        return None
    return v if 0 <= v < math.inf and (v > 0 or key == "c") else None


def pick_ibis_model(parent: QWidget, ms: ModelSet, part: str, pin: str, *,
                    driver: bool) -> str | None:
    """Ask for any model of the part's IBIS file, in SI Lab's list. None: none
    was picked."""
    from fysa.viewer.prelayout.ibis_picker import IbisPicker
    dlg = IbisPicker(parent, file=str(ms.part(part).get("ibis") or ""),
                     model=ms.ibis_choice(part, pin), drivers_only=driver, fixed=True)
    return dlg.model if dlg.exec() else None


def with_ibis(parts: dict | None, part: str, path: str | None, component: str = "") -> dict:
    """*parts* of the project's models with an IBIS file for *part*, or with
    None without the one it has."""
    out = {k: dict(v) for k, v in (parts or {}).items()}
    spec = {k: v for k, v in out.pop(part, {}).items() if k not in ("ibis", "component")}
    if path:
        spec.update(ibis=path, **({"component": component} if component else {}))
    if spec:
        out[part] = spec
    return out


def make_driver(w, designator: str, pin: str) -> None:
    """Mark the pin as its signal's one driver."""
    from fysa.sim.netcircuit import active_pins
    comp = next((c for c in w.board.components if c.designator == designator), None)
    net = next((p.net for p in comp.pins if p.designator == pin), None) if comp else None
    try:
        nets = w.xnets.of(net).nets if net else ()
    except KeyError:
        nets = (net,) if net else ()
    for n in nets:
        for d, q in active_pins(w.board, n):
            if (d, q) != (designator, pin) and w.project.pin_role(d, q) == PIN_DRIVER:
                w.project.set_pin_role(d, q, None)
    w.project.set_pin_role(designator, pin, PIN_DRIVER)
