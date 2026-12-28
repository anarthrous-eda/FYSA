"""The Board tab's Driver setup section: the selected pin, or the pair it is a
leg of, described as a What-if ideal driver (:mod:`fysa.sim.driver_setup`).

It shows the pin clicked on the board, else the driver of the signal picked in
a list. Setups are kept in the project's models and used by the Noise, SI and
Channels tabs and by Send to What-if."""
from __future__ import annotations

import logging
from dataclasses import replace

from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from fysa.project_file import PIN_DRIVER
from fysa.sim.driver_setup import DriverSetup
from fysa.sim.models import DRIVER, ModelSet, part_kind
from fysa.sim.settings import SimSettings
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
     "The voltage both legs swing about. SI and Create What-if Schematic use it. Channels and "
     "Noise work with the swing alone, so it does not change their results."),
    ("r_out_ohm", "Resistance (Ω)", None, "Output resistance; of each leg of a pair."),
    ("rise_ps", "Rise time (ps)", None, "10-90 %."),
    ("fall_ps", "Fall time (ps)", None, "10-90 %."),
    ("skew_ps", "N after P (ps)", True, "The N leg switches this much later than the P leg."),
)

NO_PIN = "Click a driver's pad on the board, or pick a signal that has a driver."


class DriverPanel(QWidget):
    def __init__(self, window, parent=None) -> None:
        super().__init__(parent)
        self.main = window
        self._loading = False
        #: The pin shown and its net.
        self.pin: tuple[str, str] | None = None
        self.net: str | None = None
        self._pairs_of: tuple[object, dict[str, tuple[str, str]]] | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.head = QLabel(NO_PIN)
        self.head.setWordWrap(True)
        lay.addWidget(self.head)
        self.use = QCheckBox("Set up this driver")
        self.use.setToolTip("Describe this driver here instead of with its IBIS model or the "
                            "simulation settings. It is marked as the signal's driver.")
        self.use.toggled.connect(self._on_use)
        lay.addWidget(self.use)
        self.diff = QCheckBox("Differential")
        self.diff.toggled.connect(self._on_diff)
        lay.addWidget(self.diff)
        self.body = QWidget()
        self.form = QFormLayout(self.body)
        self.form.setContentsMargins(0, 0, 0, 0)
        self.edits: dict[str, QLineEdit] = {}
        for key, label, _for, tip in FIELDS:
            e = QLineEdit()
            e.setToolTip(plain(tip))
            e.editingFinished.connect(self._on_edit)
            lab = QLabel(label)
            lab.setToolTip(plain(tip))
            self.form.addRow(lab, e)
            self.edits[key] = e
        lay.addWidget(self.body)
        self.problem = QLabel("")
        self.problem.setWordWrap(True)
        lay.addWidget(self.problem)
        self.refresh()

    # --- what is shown ----------------------------------------------------------

    def _models(self) -> ModelSet:
        return ModelSet.from_dict(self.main.project.models if self.main.project else None)

    def _found(self) -> tuple[str, DriverSetup, bool] | None:
        return self._models().driver_setup(*self.pin) if self.pin else None

    def _pick(self) -> tuple[tuple[str, str], str] | None:
        """The pin to show and its net."""
        w = self.main
        if w.board is None or w.project is None or len(w.selected_many) > 1:
            return None
        hit = w.selected_pin
        if hit is not None:
            return ((hit.designator, hit.pin), hit.net) if hit.net else None
        x = w._xnet(w.selected)
        if x is None:
            return None
        from fysa.sim.netcircuit import active_pins
        pins = [(dp, n) for n in x.nets for dp in active_pins(w.board, n)]
        ms = self._models()
        return next((q for q in pins if w.project.pin_role(*q[0]) == PIN_DRIVER), None) or next(
            (q for q in pins if ms.driver_setup(*q[0]) is not None), None)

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
        got = self._pick()
        self.pin, self.net = got if got is not None else (None, None)
        self._loading = True
        try:
            ok = self.pin is not None and part_kind(self.pin[0]) in ("active", "connector")
            found = self._found() if ok else None
            if self.pin is None:
                self.head.setText(NO_PIN)
            elif not ok:
                self.head.setText(plain(f"{self.pin[0]} is not a part that can drive a signal."))
            else:
                self.head.setText(plain(self._title(found)))
            mate = self._mate() if ok else None
            is_diff = found[1].diff if found else mate is not None
            self.use.setEnabled(ok)
            self.use.setChecked(found is not None)
            self.diff.setVisible(found is not None)
            self.diff.setEnabled(mate is not None or is_diff)
            self.diff.setChecked(is_diff)
            self.diff.setToolTip("One driver for both legs of the pair" if mate or is_diff else
                                 "This pin's net is not a leg of a differential pair with "
                                 "both legs on this part")
            self.body.setVisible(found is not None)
            self.problem.setText("")
            self.problem.setVisible(False)
            if found is not None:
                self._show(found[1])
        finally:
            self._loading = False

    def _title(self, found) -> str:
        assert self.pin is not None
        if found is not None and found[1].diff:
            return f"{found[0]} / {found[1].n_pin} (P / N)"
        return f"{self.pin[0]}.{self.pin[1]} on {self.net}"

    def _show(self, s: DriverSetup) -> None:
        for key, _label, for_diff, _tip in FIELDS:
            self.form.setRowVisible(self.edits[key], for_diff is None or for_diff == s.diff)
            self.edits[key].setText(f"{getattr(s, key):.6g}")

    # --- changes ----------------------------------------------------------------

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

    def _on_use(self, on: bool) -> None:
        if self._loading or self.pin is None:
            return
        if not on:
            self._store(None, None)
            return
        pair = self._mate()
        self._store(pair[0] if pair else ".".join(self.pin), self._seed(pair))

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
            try:
                values[name] = float(self.edits[name].text().strip())
            except ValueError:
                problem = f"{label}: type a number."
                break
        if not problem:
            new = replace(s, **values)
            problem = new.problem()
            if not problem and new != s:
                self._store(key, new)
                return
        self.problem.setText(plain(f"Not saved. {problem}" if problem else ""))
        self.problem.setVisible(bool(problem))

    def _store(self, key: str | None, setup: DriverSetup | None) -> None:
        """Keep *setup* under *key* in place of any that covers its pins, or
        with None take away the one shown."""
        w = self.main
        assert w.project is not None and self.pin is not None
        pins = {".".join(self.pin)}
        old = self._found()
        if old is not None:
            pins |= {old[0], old[1].n_pin}
        if setup is not None and key is not None:
            pins |= {key, setup.n_pin}
        pins.discard("")
        drivers = {k: d for k, d in (w.project.models.get("drivers") or {}).items()
                   if k not in pins and not (d.get("diff") and d.get("n_pin") in pins)}
        if setup is not None and key is not None:
            drivers[key] = setup.to_dict()
            for p in filter(None, (key, setup.n_pin)):
                self._make_driver(*p.split(".", 1))
        models = {k: v for k, v in w.project.models.items() if k != "drivers"}
        if drivers:
            models["drivers"] = drivers
        w.project.models = models
        w.driver_setup_changed()

    def _make_driver(self, designator: str, pin: str) -> None:
        """Mark the pin as its signal's one driver."""
        w = self.main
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
