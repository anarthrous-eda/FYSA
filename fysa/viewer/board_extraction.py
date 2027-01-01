"""Choose copper on the loaded board and review the actual extracted circuit."""
from __future__ import annotations

from collections import Counter

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QPushButton, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from fysa.importers.netclasses import design_classes
from fysa.prelayout.topology import Topology
from fysa.trace_props import segment
from fysa.viewer.live_theme import themed_style
from fysa.viewer.plain_text import plain
from fysa.viewer.sim_worker import BackgroundRun


def _extract(*, board, project, progress, copper=None, **options) -> Topology:
    from fysa.prelayout.from_board import topology_from_selection
    progress("Tracing connections and solving line sections…")
    topo = topology_from_selection(board, project, **options)
    from fysa.transient import attach_transitions
    attach_transitions(topo, board, copper)
    topo.keep_board_reference(board.routing_key)
    return topo


def coupled_lengths(topo: Topology) -> list[tuple[tuple[str, ...], float]]:
    """The nets of the coupled sections, each set with its total length, longest first."""
    total: dict[tuple[str, ...], float] = {}
    for b in topo.blocks:
        if b.type == "coupled" and b.origin.get("nets"):
            nets = tuple(b.origin["nets"])
            key = next((k for k in total if sorted(k) == sorted(nets)), nets)
            total[key] = total.get(key, 0.0) + b.p("length_mm")
    return sorted(total.items(), key=lambda kv: -kv[1])


def summary(topo: Topology) -> str:
    """Render exactly the model that will be opened, including inferred endpoints."""
    count = Counter(b.type for b in topo.blocks)
    via_stubs = sum(b.type == "tline" and bool(b.origin.get("via")) for b in topo.blocks)
    n_vias = count["via"] + via_stubs
    lines = [topo.name, "", f"{len(topo.blocks)} blocks    {count['tline'] - via_stubs} line sections"
             f"    {count['coupled']} coupled sections    {n_vias} via sections"]
    if problems := topo.problems():
        lines += ["", "Resolve before simulation", *problems]
    picked = [f"  {b.id}   ·   {', '.join(b.origin['picked_nets'])}   ·   {b.p('length_mm'):g} mm"
              for b in topo.blocks if b.origin.get("selected")]
    if picked:
        lines += ["", "Picked sections", *picked]
    if coupled := coupled_lengths(topo):
        lines += ["", "Coupled together", *(f"  {' + '.join(nets)}   ·   {mm:.4g} mm"
                                             for nets, mm in coupled)]
    for kind, title in (("driver", "Drivers"), ("receiver", "Receivers")):
        lines += ["", title]
        for b in topo.blocks:
            if b.type == kind:
                model = f"IBIS {b.p('ibis_model')}" if b.p("source") == "ibis" else "Ideal"
                if b.is_diff:
                    model += " differential"
                if kind == "driver":
                    model += f" · {b.p('data')}"
                nets = " / ".join(b.origin.get("nets", []))
                lines.append(f"  {b.id}    {nets}    {model}")
    parts = [b.id for b in topo.blocks if b.type in ("resistor", "capacitor", "inductor")]
    if parts:
        lines += ["", "Passive components", ", ".join(parts)]
    details = [line for line in topo.notes.splitlines()[1:]
               if not line.endswith(("ideal driver model", "ideal receiver model"))]
    if details:
        lines += ["", "Connections and modelling assumptions", *details]
    return "\n".join(lines)


def _resistance() -> QDoubleSpinBox:
    value = QDoubleSpinBox()
    value.setDecimals(3)
    value.setRange(0.001, 1e9)
    value.setSuffix(" Ω")
    value.setValue(50)
    return value


def _pin_options(board, project, nets):
    """List endpoints first, followed by points along series and shunt parts."""
    from fysa.sim.models import part_kind
    kinds = {"active": 1, "connector": 1}
    out = []
    for comp in board.components:
        if not comp.fitted:
            continue
        for pad in comp.pins:
            if pad.net in nets and pad.designator:
                pin = comp.designator, pad.designator
                role = project.pin_role(*pin)
                weight = 0 if role == "driver" else kinds.get(part_kind(pin[0]), 2)
                label = f"{pin[0]}.{pin[1]}   ·   {pad.net}"
                out.append((weight, label + (f"   ·   {role}" if role else ""), pin))
    return sorted(set(out))


def pair_selection(candidates, by_net, names):
    """One positive/negative pair per pair of extended signals across series parts."""
    chosen = {by_net.get(n, n) for n in names}
    seen = set()
    pairs = []
    for pair in candidates:
        p, n = pair.positive, pair.negative
        legs = {by_net.get(p, p), by_net.get(n, n)}
        if len(legs) == 2 and legs & chosen and not legs & seen:
            pairs.append((p, n))
            seen.update(legs)
    return pairs


class ExtractionDialog(QDialog):
    """Choose the scope first. The second page reviews a single background extraction."""

    def __init__(self, parent, names, segments, aggressors=0):
        super().__init__(parent)
        self.board = parent.board
        self.copper = getattr(parent, "copper", None)
        self.project = parent.project
        self.xnets = parent.xnets
        self.segments = list(segments)
        self.topology: Topology | None = None
        self.runner = BackgroundRun(self)
        self.setWindowTitle("Open in SI Lab")
        self.resize(610, 555)
        self.by_name = {x.name: x for x in self.xnets.xnets}
        self.by_net = {n: x.name for x in self.xnets.xnets for n in x.nets}
        self.candidates = design_classes(self.board).diff_pairs
        self.names = list(dict.fromkeys(self.by_net.get(n, n) for n in names))
        self._cancelled = False
        lay = QVBoxLayout(self)
        self.pages = QStackedWidget()
        lay.addWidget(self.pages, 1)
        page = QWidget()
        self.pages.addWidget(page)
        col = QVBoxLayout(page)
        col.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        col.addLayout(form)
        self.primary = QComboBox()
        self.primary.addItems(self.names)
        self.victims = {n for n, tag in parent.tags.by_xnet.items() if tag == "victim"} \
            if parent.tags is not None else set()
        self._main_chosen = False
        self.primary.activated.connect(self._choose_main)
        self._suggest_main()
        form.addRow("Main signal", self.primary)
        self.scope = QComboBox()
        self.scope.addItem("Whole circuit · keep picked segments separate" if segments
                           else "Whole circuit", "whole")
        if segments:
            self.scope.addItem("Picked segments only", "segments")
        if self.names[0] in self.by_name:
            self.scope.addItem("Between two pins", "path")
        elif segments:
            self.scope.setCurrentIndex(1)
            self.scope.setEnabled(False)
        form.addRow("Include", self.scope)
        self.description = QLabel()
        self.description.setWordWrap(True)
        col.addWidget(self.description)
        self.pads = QCheckBox("Model surface pads")
        self.pads.setChecked(bool(self.project.sim_settings.get("pads", False)))
        self.pads.setToolTip("Include changes in width inside pads and open stubs for "
                             "the remaining pad copper on whole circuits.")
        col.addWidget(self.pads)
        self.whole = QWidget()
        group = QVBoxLayout(self.whole)
        group.setContentsMargins(0, 0, 0, 0)
        self.split = QCheckBox("Keep every track and arc separate")
        self.split.setToolTip("Otherwise adjacent sections of equal width on one layer merge "
                              "except at picked segments, junctions, vias and components.")
        group.addWidget(self.split)
        self.paired = QCheckBox("Include both legs of recognised differential pairs")
        self.paired.setChecked(True)
        self.paired.toggled.connect(self._count)
        self.paired.setVisible(bool(self.candidates))
        group.addWidget(self.paired)
        row = QHBoxLayout()
        self.ranked = QSpinBox()
        self.ranked.setRange(0, 7)
        self.ranked.setValue(aggressors)
        self.ranked.setSpecialValueText("None")
        row.addWidget(QLabel("Also include strongest aggressors"))
        row.addWidget(self.ranked)
        row.addStretch()
        group.addLayout(row)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Find other signals to include by net name")
        themed_style(self.search, lambda t: f"QLineEdit {{ placeholder-text-color: {t['fg_muted']}; }}")
        find = QHBoxLayout()
        find.addWidget(self.search, 1)
        self.tick_shown = QPushButton("Tick all found")
        self.tick_shown.setToolTip("Include every signal the search finds, such as a whole bus.")
        self.tick_shown.setEnabled(False)
        self.tick_shown.clicked.connect(self._tick_shown)
        find.addWidget(self.tick_shown)
        group.addLayout(find)
        self.others = QListWidget()
        self.others.setUniformItemSizes(True)
        self.others.setSortingEnabled(False)
        self._checked = set(self.names)
        for name in dict.fromkeys([*self.names, *self.by_name]):
            x = self.by_name.get(name)
            text = name
            if x and x.is_extended:
                text += "  ·  " + ", ".join(n for n in x.nets if n != name)
            item = QListWidgetItem(text, self.others)
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setCheckState(Qt.CheckState.Checked if name in self._checked
                               else Qt.CheckState.Unchecked)
        self.others.itemChanged.connect(self._check)
        self.search.textChanged.connect(self._filter)
        group.addWidget(self.others, 1)
        self.included = QLabel()
        self.included.setWordWrap(True)
        group.addWidget(self.included)
        col.addWidget(self.whole, 1)

        self.cut = QWidget()
        self.cut_form = QFormLayout(self.cut)
        self.cut_form.setContentsMargins(0, 0, 0, 0)
        self.start, self.end = QComboBox(), QComboBox()
        self.cut_form.addRow("From", self.start)
        self.cut_form.addRow("To", self.end)
        self.source, self.load = _resistance(), _resistance()
        self.load.setMinimum(0)
        self.load.setSpecialValueText("High impedance")
        self.cut_form.addRow("Source resistance", self.source)
        self.cut_form.addRow("Load resistance", self.load)
        col.addWidget(self.cut, 1)
        self.review = QPlainTextEdit()
        self.review.setReadOnly(True)
        self.pages.addWidget(self.review)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        lay.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.back = buttons.addButton("Back", QDialogButtonBox.ButtonRole.ActionRole)
        self.next = buttons.addButton("Review circuit", QDialogButtonBox.ButtonRole.ActionRole)
        self.next.setDefault(True)
        buttons.rejected.connect(self.reject)
        self.next.clicked.connect(self._advance)
        self.back.clicked.connect(self._back)
        lay.addWidget(buttons)
        self.scope.currentIndexChanged.connect(self._update)
        self.primary.currentIndexChanged.connect(self._update)
        self._back()
        self._update()

    def _choose_main(self):
        self._main_chosen = True

    def _suggest_main(self):
        """The main signal sets the pattern and its rate. Of a bus opened with
        its victim that is a line of the bus, unless the user chose."""
        if not self._main_chosen and self.primary.currentText() in self.victims:
            self.primary.setCurrentIndex(next(
                (i for i in range(self.primary.count())
                 if self.primary.itemText(i) not in self.victims), self.primary.currentIndex()))

    def _check(self, item):
        name = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            self._checked.add(name)
            if self.primary.findText(name) < 0:
                self.primary.addItem(name)
        else:
            self._checked.discard(name)
            if self.primary.currentText() != name:
                self.primary.removeItem(self.primary.findText(name))
        self._suggest_main()
        self._count()

    def _count(self):
        primary = self.primary.currentText()
        names = self._checked - {primary}
        pairs = pair_selection(self.candidates, self.by_net, names | {primary})
        self.paired.setEnabled(bool(pairs))
        count = len(names)
        label = f"{count} additional signal{'s' if count != 1 else ''} selected."
        if pairs and self.paired.isChecked():
            label += "  Pairs included ∙ " + ", ".join(f"{p} / {n}" for p, n in pairs[:3])
            if len(pairs) > 3:
                label += f" and {len(pairs) - 3} more"
        self.included.setText(plain(label))
        self.included.setToolTip(plain(", ".join(sorted(names))))

    def _filter(self):
        text = self.search.text().strip().casefold()
        for i in range(self.others.count()):
            item = self.others.item(i)
            item.setHidden(item.data(Qt.ItemDataRole.UserRole) == self.primary.currentText()
                           or text not in item.text().casefold())
        self.tick_shown.setEnabled(bool(text) and any(
            not self.others.item(i).isHidden() for i in range(self.others.count())))

    def _tick_shown(self):
        # Ticking can change the main signal, which filters the list again.
        found = [self.others.item(i) for i in range(self.others.count())]
        for item in [x for x in found if not x.isHidden()]:
            item.setCheckState(Qt.CheckState.Checked)

    def _update(self):
        scope = self.scope.currentData()
        main = self.primary.currentText()
        self.whole.setVisible(scope == "whole")
        self.pads.setVisible(scope != "segments")
        self.cut.setVisible(scope != "whole")
        self.cut_form.setRowVisible(self.start, scope == "path")
        self.cut_form.setRowVisible(self.end, scope == "path")
        self.status.clear()
        if scope == "path":
            for combo in (self.start, self.end):
                combo.clear()
            for _, label, pin in _pin_options(self.board, self.project, self.by_name[main].nets):
                for combo in (self.start, self.end):
                    combo.addItem(label, pin)
            self.end.setCurrentIndex(1 if self.end.count() > 1 else -1)
            message = ("Trace a single signal from source to load. Branches outside this path "
                       "are omitted. Resistances apply at cuts without an active pin model.")
        elif scope == "segments":
            message = ("Extract only the picked copper. Replace the rest of the circuit with "
                       "an ideal source and load at the cut ends.")
        elif self.segments:
            message = ("Keep the drivers, branches and loads. Each picked track or arc "
                       "becomes individually editable and is marked on the schematic.")
        else:
            message = ("Keep the routing, series parts, branches and loads. Choose neighbours "
                       "below or add the strongest aggressors from the coupling scan.")
        if self.segments and scope != "path":
            length = sum(segment(self.board, s).length_mm for s in self.segments)
            message = f"{len(self.segments)} picked · {length:.3f} mm.  " + message
        self.description.setText(message)
        self._filter()
        self._count()

    def options(self):
        scope = self.scope.currentData()
        main = self.primary.currentText()
        names = [main]
        pairs = []
        pins = ()
        if scope == "whole":
            names += sorted(self._checked - {main})
            if self.paired.isChecked():
                pairs = pair_selection(self.candidates, self.by_net, names)
                for pair in pairs:
                    names.extend(n for n in pair if self.by_net.get(n, n) not in names)
        if scope == "path":
            pins = (self.start.currentData(), self.end.currentData())
            if not all(pins) or pins[0] == pins[1]:
                raise ValueError("Choose two distinct pins on the main signal.")
        return {
            "nets": names, "xnets": self.xnets, "scope": scope, "pairs": pairs, "pins": pins,
            "segments": self.segments if scope != "path" else (),
            "pads": self.pads.isChecked() and scope != "segments",
            "split_all": self.split.isChecked() and scope == "whole",
            "aggressors": self.ranked.value() if scope == "whole" else 0,
            "source_ohm": self.source.value(), "load_ohm": self.load.value(),
        }

    def _advance(self):
        if self.runner.busy:
            return
        if self.topology is not None:
            self.accept()
            return
        try:
            options = self.options()
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.next.setEnabled(False)
        self.pages.setEnabled(False)
        self.runner.start(_extract, board=self.board, project=self.project, copper=self.copper,
                          **options)

    def _back(self):
        self.pages.setCurrentIndex(0)
        self.topology = None
        self.status.clear()
        self.back.hide()
        self.next.setText("Review circuit")

    def _on_progress(self, text):
        if not self._cancelled:
            self.status.setText(text)

    def _on_done(self, topo):
        if self._cancelled:
            return
        self.topology = topo
        self.review.setPlainText(summary(topo))
        self.pages.setCurrentIndex(1)
        self.status.setText("Check the endpoints and assumptions before opening this "
                            "independent copy. The PCB will stay unchanged.")
        self.back.show()
        self.next.setText("Open in SI Lab")

    def _on_failed(self, message):
        self.status.setText(message.removeprefix("ValueError: "))

    def _on_finished(self):
        if self._cancelled:
            super().reject()
        self.pages.setEnabled(True)
        self.next.setEnabled(True)

    def reject(self):
        if self.runner.busy:
            self._cancelled = True
            self.status.setText("Cancelling after the current extraction finishes…")
        else:
            super().reject()
