"""The Help tab: a reference with one collapsible section per tab.

The layout and styling are FYPA's (``fypa/viewer/tabs/help.py`` at commit
9a991e6, AGPL-3.0-or-later; see NOTICE): a theme-aware style block and a
heading per section that expands or collapses when clicked. The content is
TYSA's.
"""
from __future__ import annotations

from PySide6.QtWidgets import QTextBrowser, QVBoxLayout, QWidget

from tysa.viewer.fypa_copies.theme import _T


def _style() -> str:
    t = _T()
    return (
        "<style>"
        f"  body {{ font-family: Segoe UI, sans-serif; font-size: 11pt;"
        f"         color: {t['fg']}; background-color: {t['bg']}; }}"
        f"  h2 {{ margin-top: 18px; color: {t['fg_strong']};"
        f"       border-bottom: 1px solid {t['border']}; padding-bottom: 2px; }}"
        f"  h3 {{ margin-top: 14px; color: {t['accent']}; }}"
        f"  p, li {{ color: {t['fg']}; }}"
        f"  table {{ border-collapse: collapse; margin: 6px 0;"
        f"          color: {t['fg']}; background-color: {t['bg']}; }}"
        f"  th, td {{ border: 1px solid {t['border']}; padding: 4px 10px;"
        f"           text-align: left; vertical-align: top; }}"
        f"  th {{ background-color: {t['bg_header']}; color: {t['fg_strong']};"
        f"       font-weight: 600; }}"
        f"  kbd {{ background-color: {t['bg_input']}; color: {t['code']};"
        f"        border: 1px solid {t['border']}; border-radius: 3px;"
        f"        padding: 1px 6px; font-family: Consolas, monospace; font-size: 10pt; }}"
        f"  .muted {{ color: {t['fg_dim']}; }}"
        "</style>"
    )


#: One section per tab, in tab-strip order, then the menus and the command line.
SECTIONS: tuple[tuple[str, str], ...] = (
    ("Getting started", """
<ol>
<li><b>File &gt; Open Design</b> (<kbd>Ctrl</kbd>+<kbd>O</kbd>): an Altium <i>.PrjPcb</i>
or <i>.PcbDoc</i>, or a KiCad <i>.kicad_pcb</i>.</li>
<li>Pick the <b>aggressors</b> (fast switching signals) and <b>victims</b> (sensitive
signals): tag them on the board or in the Nets tab, or set rules by net class and
name pattern on the <i>Simulation</i> tab.</li>
<li>Run <b>Coupling</b> for a quick geometric scan, then <b>Noise</b>, <b>SI</b> and
<b>Channels</b> for simulations. Each result tab says what it assumed.</li>
<li><b>Reports &gt; Generate Report</b> writes HTML or PDF.</li>
</ol>
<p class='muted'>Everything you set is saved in a <i>.tysa</i> project file beside the
design, on every change.</p>
"""),
    ("Board", """
<h3>Keyboard shortcuts</h3>
<table>
  <tr><th>Key</th><th>Action</th></tr>
  <tr><td><kbd>2</kbd> / <kbd>3</kbd></td><td>2D / 3D view</td></tr>
  <tr><td><kbd>0</kbd></td><td>Reset the 3D view</td></tr>
  <tr><td><kbd>Home</kbd></td><td>Fit the board</td></tr>
  <tr><td><kbd>F</kbd></td><td>Zoom to the selected signal</td></tr>
  <tr><td><kbd>T</kbd></td><td>Cursor tooltip on or off</td></tr>
  <tr><td><kbd>B</kbd></td><td>Collapse / expand the side panel</td></tr>
  <tr><td><kbd>A</kbd> / <kbd>V</kbd></td><td>Tag the selection as aggressor / victim</td></tr>
  <tr><td><kbd>Esc</kbd></td><td>Clear the selection</td></tr>
  <tr><td><kbd>F1</kbd></td><td>This Help tab</td></tr>
</table>
<h3>Mouse</h3>
<table>
  <tr><th>Gesture</th><th>Action</th></tr>
  <tr><td>Click copper</td><td>Select its signal (the whole extended net); click a pad to
  set a driver or receiver pin</td></tr>
  <tr><td><kbd>Ctrl</kbd>+click</td><td>Add a signal to the selection, or take it out; the
  tag buttons then apply to every selected signal</td></tr>
  <tr><td>Left or right drag</td><td>Pan (in 3D, <kbd>Shift</kbd>+drag orbits)</td></tr>
  <tr><td>Wheel, or middle drag up / down</td><td>Zoom</td></tr>
</table>
<h3>Side panel</h3>
<ul>
<li><b>Physical layers</b>: show, colour, fade or outline each copper layer; Shift+click
an eye isolates that layer.</li>
<li><b>Board features</b>: components, pads, overlay, designators, vias and holes,
everywhere or on the selected and tagged signals only.</li>
<li><b>Selection</b>: what is selected, the tag buttons, and driver / receiver for a
pin.</li>
<li><b>Signals</b>: every signal; <kbd>Ctrl</kbd> or <kbd>Shift</kbd>+click selects several.
&#9650; marks an aggressor, &#9670; a victim.</li>
</ul>
<p>The strip under the board reads the cursor's position and the net under it.
Messages appear as cards in the bottom-right corner.</p>
"""),
    ("Nets", """
<p>Every signal as a table: its nets (a signal spans nets joined by series parts),
tag, series parts and shunts, routed length and layers, and whether TYSA suggests it
as an aggressor. Filter by name or tag, or with each column's filter; export to CSV.
<kbd>Ctrl</kbd>/<kbd>Shift</kbd>+click selects several rows to tag together;
double-click shows a signal on the board.</p>
"""),
    ("Stackup", """
<p>The layers and dielectrics read from the design. Edit a thickness, Dk or Df to
override it (saved in the project); &#9998; marks an override, * a Dk the design did
not store.</p>
"""),
    ("Simulation", """
<p>The setup every simulation uses, on three pages:</p>
<ul>
<li><b>Signals</b>: aggressors and victims by net class (read from the design) and by
name pattern, with wildcards and ranges (<kbd>SCLK*</kbd>, <kbd>AIN_[0-7]</kbd>) or
<kbd>re:</kbd> regular expressions. Rules add to the tags you set by hand.</li>
<li><b>Settings</b>: clock, edge rate, activity, losses, supply path, timing and
channel settings, each with its unit and help.</li>
<li><b>Models</b>: per part, an IBIS file, PSRR, EMIRR, a regulator flag and an edge
rate; per pin, a resistance / capacitance, role and edge rate; and the PDN files
exported from FYPA, one per rail.</li>
</ul>
<p>An aggressor switches with its own driver's edges: set on the pin, else the part,
else its IBIS ramp, else the global edge rate.</p>
"""),
    ("Scenarios", """
<p>Scenarios that change the stackup or trace widths, compared against the design's
impedances. Scenarios are saved in the project.</p>
"""),
    ("Impedance", """
<p>Every routed signal's impedance per layer and width (Z0, effective Dk, delay) from
the 2D field solver, and a calculator for one trace or a pair on any layer.</p>
"""),
    ("Coupling", """
<p>The geometric scan: a ranked table of aggressor &rarr; victim pairs (coupled length,
spacing, coupling coefficients) and the return-path issues: a trace over a void in its
reference plane, crossing a split, or changing layer without a nearby return via. Select a pair to see its coupled
stretches on the board, or an issue to zoom to it.</p>
"""),
    ("Noise", """
<p>For each victim: the crosstalk from its strongest aggressors, simulated as coupled
transmission lines with every part around them, plus the supply path (switching
current through the rail impedance and the parts' PSRR). Each victim shows a noise
budget by path; each supply line says where its rail impedance came from:</p>
<ul>
<li><i>FYPA PDN</i>: a file exported from FYPA (Simulation &gt; Models);</li>
<li><i>estimated PDN, plane pair</i>: TYSA's cavity model of the rail's planes, with
the regulator, capacitors, drivers and victim at their positions;</li>
<li><i>estimated PDN, lumped</i>: a rail with no plane pair, as one point.</li>
</ul>
<p>Where several aggressors run beside a victim together they are simulated as one
coupled bundle (Settings: <i>Coupling between aggressors</i>). Return-path lines (an
aggressor changing layer, crossing a void or a split) are warnings unless
<i>Count return-path noise in totals</i> is on; a layer change is modelled through the
cavity between its two reference planes.</p>
<p>Scenarios: wider spacing, guard traces, a series resistor, slower edges.</p>
"""),
    ("SI", """
<p>Each signal from its driver to every receiver: overshoot, ringing, monotonic edges,
a suggested series resistor, bus skew and SPI round-trip timing, via stubs and eye
diagrams.</p>
"""),
    ("Channels", """
<p>Differential pairs and channels: impedance and skew, loss, and PRBS eyes with
optional transmit FFE and receive CTLE. <i>sparams</i> (command line) exports a net's
or pair's S-parameters.</p>
"""),
    ("Messages and Settings", """
<p><b>Messages</b> keeps the log. <b>Settings</b>: theme, the aggressor / victim
colours, and how extended nets are joined (the largest series resistor and smallest
series capacitor that still join two nets into one signal).</p>
"""),
    ("Design changed on disk", """
<p>After you save the design in Altium or KiCad, TYSA notices when it comes back to the
front: a <b>DESIGN CHANGED &middot; Reload</b> chip appears at the right of the menu
bar. Click it (or <b>File &gt; Reload Design</b>) to read the design again; results
are cleared, because they were for the old board.</p>
"""),
    ("What-if mode (no board)", """
<p>From the launcher's <b>What-if</b> card (or <b>File &gt; New What-if</b> there):
a schematic of drivers, transmission lines and receivers to try a link before
there is a board. Buffers are ideal or IBIS (large FPGA files are indexed once and
searched); lines are typed in, field-solved from a cross-section, RLGC or Touchstone.
<b>Live</b> re-runs as you edit (IBIS linearised); <b>Accurate</b> runs the full
nonlinear IBIS. Run at one corner or all three, and sweep any number. Saved as a
<kbd>.whatif</kbd> JSON file; <kbd>TYSA.py whatif run file.whatif</kbd> runs it from
the command line. F1 in its window has the details.</p>
<p><b>Signals &gt; Send to What-if</b> (Ctrl+Shift+W) opens the selected signal there
(or its differential pair): its routing as lines from the field solver, its parts and
its IBIS buffers, to try changes without touching the design.</p>
<p class='muted'>The <b>Scenarios</b> tab here is the board-mode counterpart: it changes
the stackup and widths of the loaded board.</p>
"""),
    ("Command line", """
<table>
  <tr><th>Command</th><th>Does</th></tr>
  <tr><td><kbd>TYSA.py summary &lt;design&gt;</kbd></td><td>Nets, layers and stackup</td></tr>
  <tr><td><kbd>TYSA.py rules &lt;design&gt; --aggressor-class ...</kbd></td><td>Signal
  rules, saved in the project</td></tr>
  <tr><td><kbd>TYSA.py noise &lt;design&gt; [--pdn FILE]</kbd></td><td>Crosstalk and supply
  noise per victim</td></tr>
  <tr><td><kbd>TYSA.py si &lt;design&gt;</kbd></td><td>Reflections, timing, via stubs</td></tr>
  <tr><td><kbd>TYSA.py channel &lt;design&gt;</kbd></td><td>Differential pairs and
  channels</td></tr>
  <tr><td><kbd>TYSA.py sparams &lt;design&gt; out.s2p --net ... --port ...</kbd></td>
  <td>Touchstone export</td></tr>
  <tr><td><kbd>TYSA.py report &lt;design&gt; out.pdf --noise --si --channels</kbd></td>
  <td>The report</td></tr>
  <tr><td><kbd>TYSA.py whatif new|check|run|ibis ...</kbd></td><td>What-if mode: no
  board</td></tr>
</table>
<p class='muted'><kbd>--set name=value</kbd> overrides a simulation setting for one run;
<kbd>--save</kbd> keeps it.</p>
"""),
)


def help_html(expanded: set[str], sections=None) -> str:
    """The page: only the titles in *expanded* show their body; each heading
    is a ``toggle:<title>`` link (``toggle:*`` all, ``toggle:-`` none).
    *sections* defaults to board mode's."""
    sections = SECTIONS if sections is None else sections
    t = _T()
    link = f"color:{t['accent']}; text-decoration:none;"
    parts = [_style(),
             f"<p class='muted'><a href='toggle:*' style='{link}'>Expand all</a> "
             f"&nbsp;&middot;&nbsp; <a href='toggle:-' style='{link}'>Collapse all</a></p>"]
    for title, body in sections:
        is_open = title in expanded
        arrow = "&#9662;" if is_open else "&#9656;"
        parts.append(f"<h2><a href='toggle:{title}' style='color:{t['fg_strong']};"
                     f" text-decoration:none;'>{arrow} {title}</a></h2>")
        if is_open:
            parts.append(body)
    return "".join(parts)


class HelpTab(QWidget):
    """Collapsible help sections: board mode's, or *sections* given as
    ``(title, html)`` (What-if mode's); *expanded* opens to start."""

    def __init__(self, parent=None, *, sections=None, expanded: set[str] | None = None) -> None:
        super().__init__(parent)
        self.sections = SECTIONS if sections is None else sections
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        self.expanded: set[str] = set(expanded) if expanded is not None else {"Getting started"}
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(False)
        self.browser.setOpenLinks(False)
        self.browser.anchorClicked.connect(self._on_anchor)
        t = _T()
        self.browser.setStyleSheet(
            f"QTextBrowser {{ background-color: {t['bg']}; color: {t['fg']}; }}")
        self.browser.setHtml(help_html(self.expanded, self.sections))
        lay.addWidget(self.browser)

    def _on_anchor(self, url) -> None:
        href = url.toString()
        if not href.startswith("toggle:"):
            return
        key = href[len("toggle:"):]
        if key == "*":
            self.expanded = {title for title, _ in self.sections}
        elif key == "-":
            self.expanded = set()
        else:
            self.expanded ^= {key}
        bar = self.browser.verticalScrollBar()
        pos = bar.value()
        self.browser.setHtml(help_html(self.expanded, self.sections))
        bar.setValue(pos)
