"""Read a shared PDN once per inspector rebuild and assign rails by port number."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout, QWidget

from fysa.prelayout.lines import load_network
from fysa.prelayout.topology import COL_STEP, ROW_STEP, Block, Topology
from fysa.sim.pdn import PdnPort, pdn_map


@dataclass(frozen=True)
class PortChoice:
    index: int
    port: PdnPort
    rail: str
    term: float | None

    @property
    def available(self) -> bool:
        return not self.rail and self.term is None

    @property
    def label(self) -> str:
        name = self.port.name
        if self.port.target and self.port.target != name:
            name += f" ({self.port.target})"
        ref = f" · {self.port.reference}" if self.port.reference_plane else ""
        return f"{self.index} · {name}{ref}"

    @property
    def owner(self) -> str:
        if self.rail:
            return self.rail
        if self.term == math.inf:
            return "Open (reserved)"
        if self.term is not None:
            return f"{self.term:g} Ω" if self.term else "Short"
        return "Open"


def port_choices(topo: Topology, source: Block) -> tuple[list[PortChoice], str]:
    """Numbering stays in file order even for malformed or missing port maps."""
    fp = topo.resolve(source.p("pdn_file"))
    if fp is None:
        return [], "Choose a PDN Touchstone file to list its ports."
    try:
        net = load_network(fp)
        mapping = pdn_map(fp, net)
        rails = {}
        terms = {}
        if source.type == "pdn":
            from fysa.prelayout.multiport import parse_terminations
            rails = {r.p("pdn_port"): r.id for r in topo.blocks
                     if r.type == "rail" and r.p("pdn_group") == source.id}
            text = source.p("terminations")
            terms = parse_terminations(text, net.n_ports, list(rails))
            # Explicitly open ports also stay free of auto-created rails.
            for item in text.split(","):
                if item.strip():
                    terms.setdefault(int(item.partition("=")[0]), math.inf)
        ports = [PortChoice(i, p, rails.get(i, ""), terms.get(i))
                 for i, p in enumerate(mapping.ports, 1)]
        return ports, mapping.warning
    except (OSError, ValueError, KeyError, IndexError) as exc:
        return [], f"Check the PDN model. {exc}"


def create_rails(topo: Topology, group: str) -> list[str]:
    """Place supplies for the remaining open ports without moving any existing block."""
    source = topo.block(group)
    if source.type != "pdn":
        raise ValueError("Select a Multiport PDN.")
    ports, note = port_choices(topo, source)
    if not ports:
        raise ValueError(note)
    added = []
    x, y = source.pos or (0.0, 0.0)
    # New rows run below the model. Leave room for a second line of labels.
    occupied = [b.pos for b in topo.blocks if b.pos is not None]
    step_y = ROW_STEP + 40
    slot = 0
    for choice in ports:
        if not choice.available:
            continue
        stem = re.sub("[^A-Za-z0-9_]+", "_", choice.port.target or choice.port.name)
        stem = stem.strip("_")[:24] or f"P{choice.index}"
        name, n = f"VR_{stem}", 2
        while topo.has_block(name):
            name = f"VR_{stem}_{n}"
            n += 1
        while True:
            px = x + COL_STEP * (slot % 4)
            py = y + step_y * (1 + slot // 4)
            slot += 1
            if not any(abs(px - bx) < COL_STEP and abs(py - by) < step_y
                       for bx, by in occupied):
                break
        topo.add_block("rail", (px, py), {"pdn_group": group, "pdn_port": choice.index}, name)
        added.append(name)
    return added


def show_tutorials(parent: QWidget, folder: Path) -> None:
    """Keep the local guide alongside the design while the user runs and edits it."""
    text = (folder / "README.md").read_text(encoding="utf-8")
    dialog = QDialog(parent)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.setWindowTitle("Multiport PDN tutorials")
    dialog.resize(750, 700)
    body = QVBoxLayout(dialog)
    guide = QTextBrowser()
    guide.setOpenLinks(False)
    guide.setMarkdown(text)
    body.addWidget(guide)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject)
    reveal = buttons.addButton("Open example folder", QDialogButtonBox.ButtonRole.ActionRole)
    reveal.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))))
    body.addWidget(buttons)
    dialog.show()
