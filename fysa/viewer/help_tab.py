"""The Help tab: a reference with one collapsible section per tab.

The layout and styling are FYPA's (``fypa/viewer/tabs/help.py`` at commit
9a991e6, AGPL-3.0-or-later; see NOTICE): a theme-aware style block and a
heading per section that expands or collapses when clicked. The content is
FYSA's.
"""
from __future__ import annotations

from PySide6.QtWidgets import QTextBrowser, QVBoxLayout, QWidget

from fysa.viewer.fypa_copies.theme import _T
from fysa.viewer.live_theme import themed_style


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
or <i>.PcbDoc</i>, a KiCad <i>.kicad_pcb</i>, an Allegro <i>.brd</i> or an ODB++ job. No board to hand? <b>File &gt; Open
Example</b> opens one that ships with FYSA: the demo board gives every results tab something to show.</li>
<li>Read the <b>Checklist</b> tab: what the design does not say and FYSA has filled
with a default, most important first, each with a button to the tab that sets it.</li>
<li>Pick the <b>aggressors</b> (fast switching signals) and <b>victims</b> (sensitive
signals): tag them on the board or in the table on <b>Simulation &gt; Signals</b>, or set rules
by net class and name pattern beside that table.</li>
<li>Press <b>Run</b>, at the right of the tabs: it runs <b>Impedance</b>, <b>Coupling</b>,
<b>Board check</b>, <b>Noise</b>, <b>Signal Integrity</b> and <b>Interfaces</b> in turn, skipping any that are up to date. It is
grey when they all are; <kbd>Ctrl</kbd>+click then runs them again. Each tab also has a
button to run it by itself, and says what it assumed.</li>
<li>Pick from the list at the top left of the board to paint a result onto the copper.</li>
<li><b>Reports &gt; Generate Report</b> writes HTML or PDF.</li>
</ol>
<p class='muted'>Everything you set is saved in a <i>.fysa</i> project file beside the
design, on every change. <i>File &gt; Save Project As&hellip;</i> writes the setup to a
<i>.fysa</i> of your choosing and goes on in that one; <i>Save a Copy&hellip;</i> writes it
and stays in the file you have open. Open a <i>.fysa</i> like a design: its design opens
with that setup. If the design has moved, FYSA asks where it is.</p>
"""),
    ("Board", """
<h3>Keyboard shortcuts</h3>
<table>
  <tr><th>Key</th><th>Action</th></tr>
  <tr><td><kbd>2</kbd> / <kbd>3</kbd></td><td>2D / 3D view</td></tr>
  <tr><td><kbd>0</kbd></td><td>Reset the 3D view</td></tr>
  <tr><td><kbd>R</kbd></td><td>Layers / the realistic board</td></tr>
  <tr><td><kbd>Shift</kbd>+<kbd>Z</kbd></td><td>Show or hide the parts' bodies in 3D</td></tr>
  <tr><td><kbd>M</kbd> / <kbd>Shift</kbd>+<kbd>M</kbd></td><td>Next / previous board colours</td></tr>
  <tr><td><kbd>Home</kbd></td><td>Fit the board</td></tr>
  <tr><td><kbd>F</kbd></td><td>Zoom to the selected signal</td></tr>
  <tr><td><kbd>T</kbd></td><td>Cursor tooltip on or off</td></tr>
  <tr><td><kbd>B</kbd></td><td>Collapse / expand the side panel</td></tr>
  <tr><td><kbd>P</kbd></td><td>Collapse / expand the signal panel on the right</td></tr>
  <tr><td><kbd>A</kbd> / <kbd>V</kbd></td><td>Tag the selection as aggressor / victim</td></tr>
  <tr><td><kbd>Ctrl</kbd>+<kbd>F</kbd></td><td>Find a part by designator or part number (see below)</td></tr>
  <tr><td><kbd>F3</kbd> / <kbd>Shift</kbd>+<kbd>F3</kbd></td><td>Next / previous Find match</td></tr>
  <tr><td><kbd>Esc</kbd></td><td>Close Find, then drop the trace segments picked, then
  clear the selection and go back to the list of signals</td></tr>
  <tr><td><kbd>F1</kbd></td><td>This Help tab</td></tr>
</table>
<h3>Mouse</h3>
<table>
  <tr><th>Gesture</th><th>Action</th></tr>
  <tr><td>Click copper</td><td>Select its signal (the whole extended net) and show its
  trace's properties; click a pad to mark a driver or receiver pin</td></tr>
  <tr><td><kbd>Shift</kbd>+click a trace</td><td>Pick that segment alone for the trace
  properties; again to drop it</td></tr>
  <tr><td><kbd>Ctrl</kbd>+<kbd>Shift</kbd>+click</td><td>Pick every segment from the last
  one picked to this one</td></tr>
  <tr><td><kbd>Ctrl</kbd>+click</td><td>Add a signal to the selection, or take it out; the
  tag buttons then apply to every selected signal</td></tr>
  <tr><td>Left drag (2D)</td><td>Select signals with a box. Drag from <b>left to right</b> to
  take the ones wholly inside it, on the layers shown; from <b>right to left</b> to take every
  one it touches. <kbd>Shift</kbd> adds them to the selection, <kbd>Ctrl</kbd> adds or takes
  out each. Only traces count: vias, pads, planes, poured copper, and power and ground do not. The signal panel lists what is selected, with
  <b>Open in SI Lab</b></td></tr>
  <tr><td>Right drag</td><td>Pan; in 3D, <kbd>Shift</kbd>+right drag orbits about the
  point under the cursor</td></tr>
  <tr><td>Wheel, or middle drag up / down</td><td>Zoom about the cursor</td></tr>
  <tr><td>Drag the left edge of the signal panel, or the strip beside it</td><td>Make
  the panel wider or narrower</td></tr>
</table>
<h3>Views</h3>
<p>The <b>turn button</b> at the bottom right of the board (or View &gt; Turn Board Over)
shows it from the other side, in 2D and 3D; the button is highlighted while you look from
below. If an outer layer was selected, the outer layer now facing you is selected instead.
The <b>view cube</b> beside it in 3D turns with the board: click a face for that side, an
edge or a corner for a view from there, or the house for the default view.
View &gt; Scale Bar shows or hides the scale at the bottom of the 2D view, and
View &gt; Board Origin marks the point the coordinates are read from.</p>
<p>The buttons over the board switch between <b>2D and 3D</b>, the <b>layers and the
realistic board</b>, <b>perspective and orthographic</b>, show or hide the parts'
<b>bodies</b> in 3D, and <b>fit</b> the board; the one at the top left is <i>Colour
by</i>. When the view is too narrow they fold into a &#8943; menu.</p>
<p>The <b>realistic board</b> draws the solder mask, the bare finish, the silkscreen and
the holes. It is offered with <i>Tags and selection</i> and <i>Copper</i>. Its colours and finish are on the <i>Settings</i> tab. It is a picture: every
analysis reads the copper, and none of it. A part's body is its STEP model when the design
has one, else a plain block the size of its outline, whose height is a guess. The
<i>3D models</i> section of the side panel lists which parts have a model.</p>
<h3>Find a part</h3>
<p><kbd>Ctrl</kbd>+<kbd>F</kbd> (or View &gt; Find Part&hellip;, on the Board tab) opens a
bar above the board: type a designator or a part number and press <kbd>Enter</kbd>.
Nothing happens while you type; the bar says how many parts match. The part found has
its signals selected (the extended net on each pin; power and ground are left out), in
place of the selection, so the tag buttons apply to them at once, and a yellow ring marks
the part. A part with no signal pin (a decoupling capacitor) is only marked.
<kbd>Enter</kbd> again (or <kbd>F3</kbd>, or the down arrow) goes to the next match and
<kbd>Shift</kbd>+<kbd>Enter</kbd> (<kbd>Shift</kbd>+<kbd>F3</kbd>, the up arrow) to the
one before; a designator that is exactly what you typed comes first, so <i>R1</i> lands
on R1 before R10. Letter case does not matter. <b>*</b> stands for any run of characters
and <b>?</b> for any one, and then the whole designator or part number has to match
(<i>U1*</i>); commas separate several (<i>R1, R5, C3</i>). <i>Zoom to</i> also frames the
part; it is remembered, and greyed in 3D. <kbd>Esc</kbd> closes the bar and leaves the
selection; a click on the board takes the ring away.</p>
<h3>Key</h3>
<p>The key at the top right of the board names the markers and tag colours on it: the
drivers (purple triangles), the receivers (yellow triangles), aggressors, victims, coupled
stretches and Board check findings. Click a row to hide what it names, and again to show
it.</p>
<h3>Side panel</h3>
<ul>
<li><b>Physical layers</b>: show, colour, fade or outline each copper layer; Shift+click
an eye isolates that layer. Click a layer's swatch to change its colour. On the realistic
board, hiding an outer layer takes away its copper and pads; hide the solder mask as well and
the board is cut back to the next layer shown. With every layer hidden, the bare board is
left.</li>
<li><b>Board features</b>: components, pads, overlay, designators, vias and holes,
everywhere or on the selected and tagged signals only. A via shows on the layers it
reaches, so layers in front of a buried one cover it. <i>Show via span</i> writes each via's
copper layers in its hole: 1:2 joins layers 1 and 2, 3:6 is buried. Two that meet
on the layer in view are written one above the other. Zoom in to read them.
The realistic board has a <b>Copper</b> row. Click its swatch for <i>Bare copper</i> (as it is
under the mask, where the finish never reaches), <i>Match pads</i> (a board made with no mask,
so the finish covers all of it) or a colour of your own. Hide the solder mask to see it.</li>
</ul>
<h3>Signal panel</h3>
<p>The panel on the right of the board. <kbd>P</kbd> folds it away, and it then stays away
until you open it again.</p>
<ul>
<li><b>Nothing selected</b>: every signal. Click one to select it. <kbd>Ctrl</kbd> or
<kbd>Shift</kbd>+click selects several and keeps the list open, with the tag buttons and
<b>Open in SI Lab</b> under it. &#9650; marks an aggressor, &#9670; a victim, tagged by hand
or chosen by a net class or name pattern.</li>
<li><b>A signal selected</b>: its nets and series parts, the <b>Aggressor</b> and <b>Victim</b>
buttons, and its trace properties (below). <b>Driver</b> and <b>Receiver</b> are there once you
click a pad. The arrows at the top step through the signals in the list, as it is filtered.</li>
<li><b>Several selected</b>: their names, the tag buttons and <b>Open in SI Lab</b>.</li>
</ul>
<p><b>All signals</b>, <kbd>Esc</kbd> or a click beside the copper goes back to the list. With
several selected, <b>All signals</b> keeps them selected so you can add to them.</p>
<h3>Board colours</h3>
<p>Pick them from the list at the top left of the board, or press <kbd>M</kbd> or
<kbd>Shift</kbd>+<kbd>M</kbd>.</p>
<ul>
<li><b>Colour by</b>: what the copper's colours mean. <i>Tags and selection</i> is the
default. <i>Impedance deviation</i> colours every stretch of trace by how far it is
from its net's target (blue low, green on target, amber and red high, grey with no target); run
Impedance first. One net has several colours where its width changes, where ground copper beside it
starts or ends, or where the legs of a
differential pair spread. Pads are not judged. The Impedance tab judges each layer and width of a
pair by its average, so it can pass a pair that has a short stretch in red here. <i>Crosstalk</i> colours each victim by its worst coupled pair against the
report's limit; run Coupling first. <i>Verdict</i> colours each net by the worst status
any analysis gave it. <i>Scenario change</i> colours each net by how far the scenario
selected on the Scenarios tab moves its impedance. A legend at the bottom left of the
board names every colour. A dashed yellow outline marks selected copper in every mode
so you can still see the colours underneath. <i>Copper</i>, the last choice, is the plain
board in its Physical layers colours: no tags, results or coupling marks, and no legend. It can show the
realistic board too, and remembers that choice apart from <i>Tags and selection</i>. In its layers, a layer is solid unless you set a transparency for it under
Physical layers; the other choices also dim the copper, so tags and results stand out. The driver and receiver triangles stay; click their rows in the key to hide them.</li>
</ul>
<h3>Trace properties</h3>
<p>Click a trace and the panel on the right of the board shows its figures; for picked
segments (drawn pink) the figures are theirs alone.</p>
<ul>
<li><b>Impedance</b>: Z&#8320; with its typical accuracy, the target and how much of the
length meets it, and the largest step on the way. A differential pair's coupled
Z<sub>diff</sub> follows a few seconds later.</li>
<li><b>View differential pair</b> appears when the net is one leg of a pair. The figures, the
graph and the outline on the board are then of both legs together, and <b>View single</b> goes
back. Figures are differential, for opposite signals on the two legs: Z<sub>diff</sub> against
the pair's own target, and per unit length for each gap between the legs. Those of one leg say
so, and the skew is the positive leg less the negative. The choice stays for the next pair you
click; a segment picked is always shown on its own. The share on target is of all the trace outside
the pads, divided as the <i>Impedance deviation</i> colours are; <b>View single</b> counts only the
stretches where the legs run side by side, inside the pads too, so the two differ a little.
The Impedance tab judges the pair on its average, and its path plot takes the legs as fully
apart wherever they aren't parallel, so it reads higher there. In the pair's graph a slope is
where the legs draw apart or together, and an upright line is a step: a pad, or a change of
width.</li>
<li>A <b>graph</b> of Z&#8320; from one end to the other, a level line where the trace is the
same all the way. A surface pad is wider than its trace, so Z&#8320; dips there
(<i>Model surface pads</i> on the Simulation tab turns this off). A pad is so short that
a slow edge hardly sees the dip; the TDR shows how much a fast one does; its cursor marks the place on the board. <b>Impedance Tab</b> opens the same path
there, with its TDR, and picks the net in the table. On the demo board, <b>STEPPED</b>
changes width three times.</li>
<li><b>Per unit length</b>: Z&#8320;, capacitance, inductance, delay, loss and effective Dk of one
section. The box above them says which, starting with the width and layer most of the trace is
routed at; pick another width, layer or pad there. The graph
marks where it is in yellow. <b>Copy</b> copies them all.</li>
<li><b>Total of the trace</b>: every width and layer, each over its own length, with the trace
at its own width inside its pads. Capacitance is of all the net's trace; inductance, delay, DC resistance and
loss from one end to the other, leaving out branches. The inductance is that of the loop the
trace makes with its planes. Loss is for a matched line, with the losses and roughness set
on the Simulation tab.</li>
<li><b>Vias</b> and <b>pads</b>: what they add, and then the total with them. Vias are a
reduced model, good to about 25&nbsp;%.</li>
<li>A <b>taper</b> drawn as tracks is added up track by track. A teardrop drawn as a copper
shape is not included in any of the figures.</li>
<li><b>Reference copper</b>: how much of the trace really has a ground or supply plane on
each neighbouring layer. Every figure above is solved over <i>solid</i> planes
there, so where this is below 100&nbsp;% the real impedance is higher. Rest the cursor on
the symbol beside a figure for the nets, and for where copper is missing: often only in the
clearance holes around the trace's own vias.</li>
<li><b>Same layer</b>, under the reference copper: how much of the trace has ground or supply
copper poured close beside it on its own layer. It lowers the impedance, and the figures count it;
<i>Without same layer</i> is the impedance with that copper left out, and <i>Same-layer effect</i> the
difference. Where it comes and goes, a
section's figures are the mean over its length. It is looked for up to 2.5 times the height to the nearest plane
away, and taken as tied to the planes by vias nearby: a pour that isn't has less effect.
<b>Count same-layer copper</b> turns it off and on for the whole project: here, on the Impedance tab and in the
simulations. It is <b>Ground copper beside traces</b> on the Simulation tab. <b>Clearance&hellip;</b>
shows the section's impedance against the clearance to that copper, and from which clearance it hardly
matters, to choose the clearance rule for the pour in your PCB tool. A differential pair's Z<sub>diff</sub> does not count it, and connected pins are left out
of every figure.</li>
<li><b>Signal</b>: the delay against the driver's edge time. Above a sixth of the edge the
trace behaves as a transmission line.</li>
</ul>
<p>The strip under the board reads the cursor's position and the net under it.
Messages appear as cards in the bottom-right corner.</p>
"""),
    ("Checklist", """
<p>FYSA runs on a board as it is opened and fills whatever the design does not say
with a default. The Checklist lists those defaults: what is missing or assumed, what
it affects and where to set it. The tab's title counts the open items of high and
medium priority.</p>
<ul>
<li><b>High</b>: an analysis has nothing to work on, or its results are not meaningful,
until this is done (no aggressors or victims chosen, no Dk anywhere in the stackup, no
target impedances).</li>
<li><b>Medium</b>: results are computed but rest on a default that often matters (a
default Dk on some layers, an aggressor on the default driver, a target guessed from a
class name, an assembly variant not chosen).</li>
<li><b>Low</b>: a refinement (loss tangents, an estimated supply impedance, pair classes
with no interface profile).</li>
</ul>
<p>The tiles say whether each analysis is <b>ready</b>: nothing of high or medium
priority open for it. <b>Open &lt;tab&gt;</b> goes to where an item is fixed; the panel
below says what to do there. The list rebuilds itself as you set things. <b>Dismiss</b>
an item you have looked at and accept (it is kept in the project file); <i>Show
dismissed</i> brings them back.</p>
<p class='muted'>The Checklist reports defaults in force. It cannot tell whether a
value you typed is right.</p>
"""),
    ("Stackup", """
<p>The layers and dielectrics read from the design, tinted by kind: copper, dielectric,
soldermask. The cross-section beside the table draws them to scale (too-thin ones at a
minimum height); click a ply there to select its row. The figures along the top are the
whole board's.</p>
<p><b>Changing a value.</b> Double-click a thickness, Dk or Df to type your own. A thickness
can carry its unit (<kbd>4mil</kbd>, <kbd>35um</kbd>, <kbd>1oz</kbd>). A changed value is
marked <i>edited</i>; its reset arrow, or clearing the cell, puts the design's back. Changes
are saved in the project, and results from before one are marked out of date.</p>
<p><b>Material.</b> Click a dielectric's Material cell to pick one from the library instead of
typing its Dk and Df. All values are for 1 GHz. The generic entries are estimates: standard FR-4
by glass style and resin content (a style such as 1080 is a weave, so its Dk depends on the
resin), and mid to ultra low loss laminates. <i>EMC</i> holds the typical values from Elite
Material Co.'s datasheets, read in December 2026; check them against the current datasheet.
Products that share the same values are shown together. For any other laminate, type the values
from its datasheet. <i>From design</i>
puts the design's own values back.</p>
<p><b>Assumed values.</b> <i>assumed</i> marks a Dk the design did not store, where FYSA uses
a default. Type the real one, or the same one again to confirm it. Where a ply
has no Df (<i>not set</i>), losses use that of the plies beside the same copper, or 0.02
(standard FR-4) when none has one.</p>
<p><b>Frequency.</b> Dk and Df are the values at 1 GHz. Simulations work out the other
frequencies from them: Df stays almost the same and Dk falls slowly, by about 3 % from 1 to
10 GHz with a Df of 0.02. The <b>i</b> beside each heading links to the details.</p>
<p><b>Delay</b> is for a wave wholly inside the ply's material. An outer trace is faster,
because part of its field is in air: see the <i>Impedance</i> tab for each trace.</p>
<p><b>50 Ω width</b> is the width a single-ended trace needs for 50 Ω on each copper layer,
from the same field solver as the <i>Impedance</i> tab. It is worked out again when you
change the stack; dots show while that runs. The copper layers next to the trace are taken
as solid planes, so check that they are. It is blank on a layer the design marks as a
plane.</p>
<p><b>Notes</b> gives the dielectric between each copper layer and its neighbours.</p>
<p><b>Symmetry</b> compares each ply with its mirror (the first with the last, and so on
inwards). A different kind, or a thickness, Dk or Df more than 1 % apart, is shown in amber.
An unbalanced stack can warp when it is soldered.</p>
<p><b>Several plies at once.</b> Click an entry of the key below the table to select every
ply of that kind, or those that differ from their mirror; <kbd>Ctrl</kbd>+click adds them or
takes them out. <kbd>Ctrl</kbd>- and <kbd>Shift</kbd>+click in the table pick plies one by
one. A value typed or reset on one of them is changed on all of them.</p>
<p><b>Auto mirror</b> makes each change to the ply's mirror too, unless that ply is of
another kind. It applies to the changes that follow, and is kept with the project.</p>
"""),
    ("Allegro boards", """
<p><b>File &gt; Open Design…</b> also opens a Cadence Allegro board file (<i>.brd</i>,
Allegro 16.0 to 17.5) directly, with no Allegro install. Files from Allegro 18.0 and
later, and from before 16.0, are refused with a message naming the version; save such a
board as 17.x in Allegro. Eagle also uses <i>.brd</i>: FYSA tells the two apart from the
file's first bytes.</p>
<p><b>Stackup.</b> The layer thicknesses and each dielectric's Dk and Df are read from the
file. They are whatever was typed into Allegro's cross-section, which is often left at its
defaults: compare the <i>Stackup</i> tab with the fabricator's drawing before you trust an
impedance, and see the Checklist, which says when the stackup looks unfilled or comes from
a version FYSA could not check. If the stackup cannot be read the board opens with a
default one (1 oz copper, 1.6 mm board) and the Checklist keeps the item open until you
type the real one.</p>
<p><b>Plane layers.</b> Allegro stores a negative plane as its outline only; FYSA cuts
each pad's and via's antipad out of the plane where they are on another net, and joins
pads of the plane's own net to it solidly.</p>
<p>There is no schematic. Not affiliated with or endorsed by Cadence. Allegro is a
trademark of Cadence Design Systems.</p>
"""),
    ("IPC-2581 files", """
<p><b>File &gt; Open Design…</b> also opens an IPC-2581 (IPC-DPMX) file: one <i>.xml</i>
that KiCad 8 and later, Allegro, Altium and other tools can export, holding the whole
board. FYSA tells it from other XML by its first lines. Export it with the copper layers,
the drill layers and the stack-up included.</p>
<p><b>What is read.</b> The stack-up with each layer's thickness, Dk and Df where the file
has them; tracks and arcs; filled copper with its cut-outs; pads; vias with their layer
span (a back-drilled via ends at the layer its back-drill must not cut); parts with their
pins, values and fitted mark; nets; the board outline.</p>
<p><b>What is not.</b> Negative plane layers, solder mask openings, text, silkscreen and
drawings, 3D bodies, net classes and the other boards of a panel. A file exported without
its stack-up opens with a default one (1 oz copper, 1.6 mm board), and the Checklist asks
for the real thicknesses. A file with no Dk or Df gets the same Checklist items as any
other design.</p>
<p>FYSA was tested with one real file (revision C, written by Allegro) and with
hand-written revision B and C files. Revision A was not tested. Compare a board you
depend on with its source.</p>
"""),
    ("ODB++ jobs", """
<p><b>File &gt; Open Design…</b> also opens an ODB++ job: its archive (<i>.tgz</i>,
<i>.tar.gz</i>, <i>.tar</i> or <i>.zip</i>), or, for a job already unpacked, the file
<i>matrix/matrix</i> in its folder. An archive is read as it is; nothing is unpacked to
disk. From the command line the job's folder itself can be given.</p>
<p><b>What is read.</b> The copper layers in the matrix's order, their lines, arcs, pads
and surfaces; the drill layers with their spans (blind and buried vias keep theirs, a
back-drill shortens the barrel under it); the nets and the parts with their pins; the board
outline; and the stackup where the job has one (layer thickness, copper weight, Dk and Df
from the layers' attributes or from <i>matrix/stackup.xml</i>).</p>
<p><b>Stackup.</b> Many jobs carry no thicknesses. Those layers open with a default (a
1.6 mm board evenly divided) and the Checklist names them until you type the real ones on
the <i>Stackup</i> tab.</p>
<p><b>Not read:</b> text on copper, solder mask openings, rout layers, the netlist files
beside <i>eda/data</i>, panels (one step is read) and component variants. A job is
manufacturing data: there is no schematic, and copper that the job links to no net has
none. Tested on ODB++ version 8.1 jobs only. Not affiliated with or endorsed by Siemens.
ODB++ is a trademark of Siemens.</p>
"""),
    ("Simulation", """
<p>The setup every simulation uses, on four pages:</p>
<ul>
<li><b>Signals</b>: every signal in a table, and which are aggressors and victims.
See below.</li>
<li><b>Drivers and receivers</b>: every signal with the pin that drives it, how that is
modelled, its frequency and pattern, and its receivers. See below.</li>
<li><b>Settings</b>: clock, edge rate, activity, losses, supply path, timing and
channel settings, each with its unit and help. Pick a group in the list on the left; the
word beside it says whether the group is at its defaults or how many settings are
changed. The Aggressor drive values are themselves defaults: a pin's own values, under
Drivers and receivers, or its part's, under Parts and power, replace them.</li>
<li><b>Parts and power</b>: per part, an IBIS file, PSRR, EMIRR, a regulator flag and an
edge rate; and the PDN files exported from FYPA, one per rail. What belongs to one pin is
under Drivers and receivers.</li>
</ul>
<p>An aggressor switches with its own driver's edges: set on the pin, else the part,
else its IBIS ramp, else the global edge rate.</p>
<h3>Signals</h3>
<p>The table has each signal's nets (a signal spans nets joined by series parts), tag,
series parts and shunts, routed length and layers, and whether FYSA suggests it as an
aggressor. Filter by name or tag, or with each column's filter; export to CSV. Double-click
shows a signal on the board.</p>
<p><b>Tagging.</b> Select signals (<kbd>Ctrl</kbd>/<kbd>Shift</kbd>+click for several) and
press <b>Aggressor</b>, <b>Victim</b> or <b>Clear</b> under the table. These are the same
tags the Board tab's buttons set. Rows hidden by a filter are never tagged.</p>
<p><b>Many at once.</b> On the right, tick the design's net classes or differential pairs, or
type name patterns: wildcards and ranges (<kbd>SCLK*</kbd>, <kbd>AIN_[0-7]</kbd>) or
<kbd>re:</kbd> regular expressions. A tag marked <i>(rule)</i> comes from a net class or a
pattern. A signal's own tag comes before those: to take one net out of an aggressor class,
make it a victim.</p>
<h3>Drivers and receivers</h3>
<p>Every driver and receiver is set up here. Pick a signal in the list. On the right, choose
its driving pin (<i>Automatic</i> shows the pin the simulations would assume), what the driver
sends and its <b>Driver model</b>. The table below has the receiving pins: an IBIS file, the
IBIS model, or a resistance and capacitance of your own.</p>
<p>From the <b>Board</b> tab, click a pad and press <b>Driver</b> or <b>Receiver</b>: the pin
is marked and this page opens on it. A signal has one driver, so marking another pin takes
the mark from the first. <b>Show on board</b> goes back with the pin selected.</p>
<ul>
<li><b>Pattern</b> and <b>Frequency</b> are this driver's own, with an IBIS model or without,
so clocks at different speeds can be run together. Left alone, a driver follows the
Clock frequency and Activity settings.</li>
<li><b>Clock</b> toggles all the time, and the Signal Integrity tab's eye is that clock. <b>Random data</b>
runs at the bit rate you type, on the Signal Integrity tab and the All pairs page too.</li>
<li><b>Noise</b> runs each aggressor at its own frequency. Aggressors on one clock switch
together. Those at different frequencies line up only now and then, and the peak is for
the moment they do.</li>
<li><b>IBIS model</b> is there when the file offers the pin several, such as drive
strengths. The first is the file's default. When the file doesn't list the pin, because its pins
have other names than the board's, press <b>Choose IBIS Model…</b> and pick any model in the
file, as in SI Lab. A receiver's is in the table's <i>IBIS model</i> column.</li>
<li>To compare models before picking one, tick up to four under <b>Compare</b> in that window.
<b>Switching edge</b> tells speed grades apart, which often share one I-V curve. <b>I-V curve</b>
tells strengths and voltages apart, and shows the clamps when you choose for a receiver. The
curves are the file's typical ones.</li>
<li>An SI Lab schematic has one stimulus, so it takes the main signal's.</li>
</ul>
<h3>Driver model</h3>
<ul>
<li><b>Default</b>: the simulation settings. Type a resistance, a capacitance or an edge to
change it for this pin. With a resistance or capacitance the list says <i>Default, with own R
or C</i>; an IBIS file of the part is not used for the pin then.</li>
<li><b>IBIS file</b>: the file of the driver's part. It asks for one if the part has none.
<i>Default</i> keeps this pin off the file and leaves the part's other pins on it.</li>
<li><b>My own values</b>: the driver as in SI Lab. A single-ended driver has a low and a
high level; tick <b>Differential</b> on a leg of a pair for one driver on both legs, with
its open-circuit swing, common mode and the N leg's skew. Both have an output resistance
and separate rise and fall times.</li>
</ul>
<p>Choosing a model marks the pin as its signal's driver. What you typed for another model is
kept, not used, and comes back when you choose that model again.</p>
<ul>
<li>Your own values come before the part's IBIS file, the settings, and an interface
profile's swing, edge and impedance. The frequency and pattern are separate: the driver's
own, else the settings' or the profile's.</li>
<li><b>All pairs</b> and <b>Noise</b> use the swing, resistance, both edges and the skew.
They work with changes in voltage, so the common mode does not alter them.</li>
<li><b>Signal Integrity</b> uses the levels, resistance and both edges, and reports the worse edge. It
runs each net by itself, so a pair's legs separately. <b>Run Accurate</b> takes them
too, but needs an IBIS model on another pin of the net, such as the receiver.</li>
<li><b>Open in SI Lab</b> takes all of them along.</li>
</ul>
"""),
    ("Scenarios", """
<p>A scenario changes the stackup or trace widths and is compared against the design as
it is. The first row of the table is the <b>base design</b>; each scenario below it shows
its changes, the largest impedance change and whether its numbers are current. Scenarios
are saved in the project.</p>
<ul>
<li><b>New scenario&hellip;</b>, then type a thickness, Dk or Df over the base design's
value, or pick a layer and a trace width to redraw at another width.</li>
<li><b>Replace dielectrics</b> gives every dielectric layer one material from the library, to
see what a better laminate would bring. Thicknesses and soldermask stay as they are.</li>
<li><b>Changes from base</b> lists each change; &#8634; takes that one back.</li>
<li><b>Run Scenario</b> solves it; <b>Stop</b> ends a run at its next step.</li>
<li>Tick <b>Coupling</b>, <b>Noise</b> or <b>Signal integrity</b> to compare those too, with
the tags, models and settings of their own tabs. Noise takes longest. The base design is run
once and kept for the next scenario.</li>
<li><b>Loss</b> compares each trace's loss per mm at 1 GHz and 5 GHz, for the trace on its own
with matched ends. It is worked out on every run, with the copper roughness from
<i>Simulation &gt; Settings</i>.</li>
<li><b>Show on Board</b> colours each net by its impedance change, as <i>Scenario change</i>
in the board view's list does. That entry is greyed out while there are no scenarios.</li>
<li><b>Make this the base&hellip;</b> copies the scenario's stackup to the Stackup tab. A
scenario that changes trace widths can't become the base: change the widths in the layout.</li>
</ul>
<p>When the base design changes, results from before it read <b>Out of date</b> and stay out
of reports. A report solves such a scenario's impedances again itself; run the scenario to
bring its other comparisons back.</p>
<p>A new width keeps the trace's centre-line, so the gap to its neighbours shrinks by half
the change. Pairs that would touch are named, since their crosstalk can't be estimated. The
supply and return-path parts of the noise use the copper as drawn.</p>
"""),
    ("Impedance", """
<p>Every routed signal's impedance per layer and width (Z0, effective Dk, delay) from
the 2D field solver, judged against the net's <b>target</b>.</p>
<h3>Targets</h3>
<p>A net's target comes from its net class, in this order:</p>
<ol>
<li>what you set under <b>Class targets&hellip;</b> (a target, a tolerance, differential
or not, and an interface profile);</li>
<li>an impedance written in the class's name: <kbd>50Z</kbd>, <kbd>Z50</kbd>,
<kbd>50_OHM</kbd>, <kbd>90Z_Diff</kbd>, <kbd>DIFF100</kbd>;</li>
<li>an interface keyword in the name (<kbd>USB</kbd>, <kbd>PCIE3</kbd>, <kbd>LVDS</kbd>
&hellip;), which gives that interface's impedance. This is an assumption, and the
Checklist lists it until you confirm it.</li>
</ol>
<p>Nets in no class with a target use the <b>fallback target</b> typed beside the
button (single-ended, &plusmn;10 %), if any. A differential target compares Zdiff of
the pair's coupled stretches on that layer (twice Z0 where the legs run apart, marked
<i>uncoupled</i>).</p>
<h3>Reading the table</h3>
<ul>
<li><b>Z0</b> counts ground or supply copper poured close beside the trace on its own layer, and
<b>Reference planes</b> then ends in <i>same layer</i>. Where that copper comes and goes Z0 is the
mean over the length, but the target is checked on each part. Rest the cursor on Z0 for the range
and for the value without that copper. <b>Same layer</b>, the last column, is how much that copper
changes Z0: sort by it to find the traces it matters most for. Differential targets and the calculator leave it out.</li>
<li><b>Deviation</b> and <b>Status</b>: against the target. The tiles count nets, and
a net is off target when more than 5 % of its length is outside the tolerance, so a
short neck at a pad does not fail it.</li>
<li><b>Accuracy</b>: how far that kind of cross-section typically is from its reference
(<i>field solver &plusmn;0.5 %</i> for stripline, <i>&plusmn;1 %</i> for an outer-layer
trace; an <i>estimate</i> with a wider figure where the design stored no Dk). It covers
the solve, not what the model leaves out: reference planes are taken as solid and
traces as rectangles.</li>
</ul>
<h3>Along the path</h3>
<p>Pick a row to plot its net from transmitter to receiver: the impedance of each
section (a pair's as Zdiff), dotted lines at vias, the target's window, and a
<b>TDR</b> over it (a 35 ps edge into 50 &Omega;, or 100 &Omega; differential). Move the
cursor over the plot and a yellow ring marks that position on the board. The TDR sits a
little above the sections further along the line: series loss does that, as on an
instrument. Features shorter than about 3 mm blur.</p>
<p>A net with no routed pin, such as a bare test trace, runs between the two ends of its
copper that are furthest apart, from the left one to the right one (or top to bottom).
The note under the plot says which end it started from and where that is.</p>
<h3>Calculator</h3>
<p>Pick a net in the table and the calculator takes its layer and width. For one leg of a
differential pair it also takes the gap the pair is routed at, edge to edge: where the gap
varies, the one over the most length. Change any value, then click <b>Solve</b>.</p>
<p>For a differential impedance, enter the width of one trace and the <b>Pair gap</b>.
<i>Zdiff</i> in the result is the pair's differential impedance, twice <i>Zodd</i>. Leave
the gap blank for a single trace.</p>
<p>One trace or a pair on any layer of the stackup, with the <b>field</b> beside it: the
field solver's own solution, on the mesh the impedance came from. Colour is the field
strength |E| (log scale); thin lines are equipotentials; lines with arrows are field
lines, from + to &minus;; dashed lines are dielectric interfaces. <i>Pair drive</i> shows
a pair driven in odd mode (+1 V / &minus;1 V) or even mode (+1 V / +1 V). The plot's
toolbar saves it as an image.</p>
"""),
    ("Graph workbench", """
<p>Move over a graph to inspect it. Click to pin the reading or drag a cursor to
reposition it. <b>Pin</b> releases a pinned reading. With the plot focused, use
the arrow keys to step through samples and <kbd>Esc</kbd> to unpin.</p>
<p>Turn on <b>A/B</b> for a second cursor. Choose <b>A</b> or <b>B</b> at the lower
left to move that cursor and leave the other in place. Differences are B &minus; A.</p>
<h3>Find a maximum or minimum</h3>
<p>Right-click <b>A</b> or <b>B</b>, or use its dropdown arrow. Choose the trace
and then <b>Maximum</b> or <b>Minimum</b>. A single trace shows the two values
directly. The search uses the displayed horizontal range. Choose <b>Entire plot</b>
to include samples outside the zoom. The jump pins only the chosen cursor.</p>
<p>For repeated measurements, open <b>Inspector</b>, choose a trace and range,
then use the buttons beside A or B. On the impedance path, a jump to a section
marks its midpoint in the chosen range and highlights that position on the board.
On field and eye plots, the search uses both axes and finds a field value,
potential or bin count. Gaps and invalid samples are skipped.</p>
<h3>Compare and export</h3>
<p>Click trace names to hide or restore them. <b>Split traces</b> gives each trace
a labelled lane with a shared horizontal axis. Toggle again to overlay them.
Double-click a visible trace in the Inspector list to measure it. Noise starts split
to make smaller receiver signals visible.</p>
<p>The graph menu (<b>•••</b>) includes pan, rectangle zoom, view history and
export. Save a clean graph, copy the view with cursors, or export the original
samples of the visible traces as CSV. The spectrum excludes DC and <b>Full
range</b> reveals low harmonics. <b>Lock scale</b> keeps the same field colour
limits across calculator solves.</p>
"""),
    ("Board check", """
<p>Geometry rules read from the layout: the copper under each trace, spacing, routing and
vias, differential pairs, supplies and decoupling, connectors, ESD parts and crystals.</p>
<p><b>Findings</b> lists what breaks a rule, worst first. Select one to mark it on the board
and read what to do; double-click it to go there. <b>Accept&hellip;</b> keeps a finding that is
fine, with a note, and stops counting it. It comes back if the copper there changes.
<i>Show accepted</i> lists those too, to take one back.</p>
<p><b>Checks and limits</b> has every check. Untick one, or a whole group, to leave it out.
Double-click a limit to type your own; empty it for FYSA's. Each limit names its source. One
marked <i>no published source</i> is only a place to start, so it warns and never fails until
you set your own. <i>Not checked</i> means there was nothing to look at or something is
missing, and the row says what.</p>
<p>A <b>limit profile</b> is a set of limits saved under a name, such as a tight one and a
lenient one. <i>Save as&hellip;</i> makes one from this board's limits, and the list picks one
for any board. <i>(changed)</i> after the name means this board's limits are no longer those of
the profile: <i>Save</i> puts them in it, and picking the name again goes back. A profile holds
limits only, not which checks are on. <b>Export&hellip;</b> writes the profiles you tick to a
file. <b>Import&hellip;</b> shows a file's profiles beside yours to tick, and warns when one
would overwrite yours.</p>
<p><b>Net groups</b> and <b>Part types</b> show what each net and part was taken for. The
group decides which checks a net gets. Select rows, choose, and press <i>Set for the
selected rows</i>, then run the check again.</p>
<p>Your limits, groups and accepted findings are saved in the project. Your profiles are saved
on this computer.</p>
"""),
    ("Coupling", """
<p>The geometric scan: a ranked table of aggressor &rarr; victim pairs (coupled length,
spacing, coupling coefficients). Select a pair to see its coupled stretches on the
board. Traces over a void or split, and layer changes with no return via, are on the
<i>Board check</i> tab.</p>
<p><b>NEXT</b> and <b>FEXT</b> are quick estimates for ranking pairs. They take both ends of
every line as matched and add every coupled stretch as if all arrived together. A victim that
is not matched, such as one with a low-impedance driver and an open receiver, can pick up more
than the estimate. The <i>Noise</i> tab simulates the victim with its real ends.</p>
"""),
    ("Noise", """
<p>For each victim: the crosstalk from its strongest aggressors, simulated as coupled
transmission lines with every part around them, plus the supply path (switching
current through the rail impedance and the parts' PSRR). Each victim shows a noise
budget by path; each supply line says where its rail impedance came from:</p>
<ul>
<li><i>FYPA PDN</i>: a file exported from FYPA (Simulation &gt; Parts and power).
Keep the .ports.json beside the file to see each port's reference and
included components. Joint models can include die loading at a board
port. Re-export older files with die capacitors for accurate transfer terms.</li>
<li><i>estimated PDN, plane pair</i>: FYSA's cavity model of the rail's planes, with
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
    ("Signal Integrity", """
<p>Each signal from its driver to every receiver: overshoot, ringing, monotonic edges,
a suggested series resistor, bus skew and SPI round-trip timing, via stubs and eye
diagrams. This check uses a linear version of each buffer, so it is quick on many nets.</p>
<h3>Receivers and edges</h3>
<p>The other parts' and connectors' pins on a net are its receivers. The <b>Receiver</b> column has the first and how
many more there are; point at it for the list. On a net with several, Overshoot, Delay and
Eye height are the worst receiver's, and Monotonic is yes only if every receiver is. The mask
margin is the least of them, which can be at another receiver than the smallest eye: point at
either cell to see which.</p>
<p><b>Receiver</b>, above the graphs, picks the one both graphs show. <i>All receivers</i>
draws every waveform, and the eye at the receiver with the smallest eye height. <b>Edge</b>
picks the rising edge, the falling edge or both; with both, ↑ marks rising and ↓ falling, which is dotted.</p>
<p>A driver marked <i>inferred</i> is FYSA's own pick. If it is wrong, set it on
Simulation &gt; Drivers and receivers.</p>
<h3>Full IBIS tables</h3>
<p><b>Run Accurate</b>, under the nets table, runs nets again with their full IBIS
curves, clamps and switching waveforms, as SI Lab's Accurate engine does. Pick
<i>Selected nets</i> (Ctrl or Shift for several) or <i>Flagged nets</i>, and the IBIS
corner. Both results stay in the table and on the plots; the Accurate one decides the
verdict. A net needs an IBIS file on its driver or a receiver (Simulation &gt; Drivers and receivers).
Overshoot is the worse of the rising and falling edges. Point at an Accurate cell for
what the run assumed.</p>
"""),
    ("Interfaces", """
<p>A page for each kind of interface FYSA checks against its own limits: <b>I2C</b>,
<b>SPI</b>, <b>SD/eMMC</b>, <b>DDR</b>, <b>PCIe</b>, <b>USB</b>, <b>LVDS</b> and <b>MIPI</b>, and
<b>All pairs</b> for every differential pair. FYSA finds them from the net names and shows the
pages of those on the board, with how many it found.</p>
<ul>
<li><b>Check interfaces</b> runs every page on show. <b>Run</b> does the same.</li>
<li><b>Show interfaces not found</b> brings up the other pages, to set one up by hand when its
nets have unusual names.</li>
</ul>
<p class='muted'>The results are guidance, not a compliance test. Each page has a Notes tab that
says what was left out.</p>
"""),
    ("Interfaces: I2C", """
<p>Checks every I2C, SMBus and PMBus bus it finds by net name (SCL and SDA, and the like)
against the I2C specification at <b>100 kHz, 400 kHz and 1 MHz</b>. The upper table has a
row for each bus and speed: the verdict, the rise time and its limit, the pull-up fitted,
the <b>range of pull-up</b> that works at that speed, what to change it to, and the highest
clock to expect.</p>
<ul>
<li><b>Waveform</b>: SCL and SDA at that speed, with 0.3 and 0.7 of the supply dashed.</li>
<li><b>Checks</b>: every limit, with the room left as a share of it.</li>
<li><b>Devices</b>: the leakage and capacitance of each device and where the figure is from.
<i>assumed</i> means the I2C limit (10 µA, 10 pF) stands in for a figure FYSA does not have:
double-click it and type in the datasheet's.</li>
<li><b>Notes</b>: what was left out or could not be read.</li>
</ul>
<p>The boxes above them set the bus's supply, pull-up and off-board capacitance (a cable, or
devices on another board). A bus with no pull-up on this board is not judged until you type
one in; its range is still given.</p>
"""),
    ("Interfaces: DDR", """
<p>Checks the timing of each memory interface. The upper table has a row for each byte lane,
and one for the clock and address nets at each memory, with the skew and the margin left.</p>
<ol>
<li>On <b>Nets</b>, check that each net has the right role. Double-click a role to correct it:
<kbd>dq:1</kbd> is data in byte lane 1.</li>
<li>On <b>Setup</b>, choose the standard and speed, type in the termination at each end, and
tick <b>I have checked the grouping</b>.</li>
<li>On <b>Timing parameters</b>, type in the figures FYSA does not have. Those of DDR3 are
built in; DDR4's are in the memory's datasheet, and the controller's in its own.</li>
</ol>
<p><b>Eyes</b> shows the write and read eye of the worst net or the one you choose.
<b>Checks</b> lists every limit and where it is from. A group is <i>unchecked</i> until the
device's timing is known.</p>
"""),
    ("Interfaces: PCIe", """
<p>Checks each PCI Express link at every generation from 2.5 to 32 GT/s. The upper table shows
the <b>highest generation</b> the routing supports and <b>what stops the next one</b>.</p>
<ul>
<li><b>Lanes</b>: each pair's loss, return loss, skew, impedance and AC coupling capacitors, at
the generation chosen above the tabs. Double-click a role to correct it: <kbd>tx:1</kbd> is the
transmit pair of lane 1.</li>
<li><b>Loss</b>: each pair against frequency, with what is allowed.</li>
<li><b>Generations</b> and <b>Checks</b>: the verdict at each generation and every limit behind
it.</li>
<li><b>Setup</b>: whether this board is the whole link, the system board or the add-in card,
its share of the loss, and the generation it has to run at.</li>
</ul>
<p>A link that ends at a connector is taken as the system board's part, and only one direction
of each lane needs capacitors here. No published share was found for Gen 1 and Gen 2, so their
loss is not judged until you type a share in.</p>
<p class='muted'>Crosstalk, the eye and the receiver's equaliser are not simulated. From Gen 3
the equaliser decides much of the result.</p>
"""),
    ("Interfaces: USB, LVDS and MIPI", """
<p>Each page has a row for every link: what it runs between, the <b>highest speed</b> its routing
supports and what stops the next one.</p>
<ul>
<li><b>USB</b>: loss, skew and impedance for USB 2.0 and USB 3.2 Gen 1 and 2, the USB 2.0 eye, the
capacitance of protection parts, and the AC coupling capacitors of USB 3.</li>
<li><b>LVDS</b>: the skew of each data pair to the clock pair, and one 100 Ω resistor close to the
receiver. If the receiver has its own, say so on <b>Setup</b>. Type in the data rate there too.</li>
<li><b>MIPI</b>: the skew of each D-PHY data lane to the clock lane at 1 to 4.5 Gb/s.</li>
</ul>
<p>A pair is followed through chokes, capacitors and protection parts. Double-click a role on
<b>Pairs</b> to correct it: <kbd>d:1</kbd> is data lane 1. On <b>Setup</b>, type in what the board
does not say, such as a protection part's capacitance, or a pair FYSA did not find.</p>
<p class='muted'>Crosstalk, cables and the far board are not simulated. The eye is the board's part
alone.</p>
"""),
    ("Interfaces: SPI and SD/eMMC", """
<p>FYSA simulates every line from each part that drives it, for the time it takes to reach the
others and how much it rings. It then adds the parts' own timing at each clock or speed mode.</p>
<ul>
<li><b>Checks</b>: setup and hold for data sent and read. Read data has to fit the clock's way out,
the device's delay and the data's way back. That usually sets the highest SPI clock.</li>
<li><b>Lines</b>: when each line arrives, its overshoot, and a series resistor to try.</li>
<li><b>Parts</b>: double-click a figure to type it in from the datasheet. A check that needs a figure
FYSA does not have is <i>unchecked</i>: it shows the time left before that figure is taken off.
SD and eMMC devices have the times of the standard's speed modes, so only the host's are needed.</li>
<li><b>Setup</b>: which part is the host, the speed the bus has to run at, and whether an SPI host
reads data half a clock later.</li>
</ul>
<p>SD and eMMC pages also check the pull-ups on the command and data lines. In the modes where the
host tunes its read point (SDR104, HS200, HS400) read data is judged on how far its lines are apart.</p>
<p class='muted'>Crosstalk, clock jitter and the host's own output skew are not included.</p>
"""),
    ("Interfaces: All pairs", """
<p>Every differential pair of the design by itself, and any single-ended nets you type in:
impedance and skew, loss, mode conversion and PRBS
eyes with optional transmit FFE, receive CTLE and DFE, and the eye for random data at a bit error ratio (with the jitter and noise set in Settings). <i>sparams</i> (command line) exports
a net's or pair's S-parameters.</p>
<p>A pair that another page checks (a PCIe lane, say) has <b>that page's verdict</b> here, once that
page has run. The line under the plots still lists how it does against the general guide.</p>
<h3>Profiles and verdicts</h3>
<p>A channel whose net class has an <b>interface profile</b> (set under Impedance &gt;
Class targets, or taken from the class name) runs at that interface's data rate, edge,
swing and impedance, and gets a verdict against its limits on loss and return loss at
Nyquist, skew and the eye:</p>
<ul>
<li><b>pass</b>: every check inside its limit;</li>
<li><b>warning</b>: within 10 % of a limit, or the impedance outside its window;</li>
<li><b>fail</b>: a limit exceeded.</li>
</ul>
<p>With no profile a channel runs with the simulation settings and fails only on a
closed eye. The line under the plots lists each check with its value and limit.</p>
<p class='muted'>Profile limits are guide values for a first look at one board, not any
standard's compliance limits. Where the interface's receiver equalises (USB 3, PCIe 3
and up, HDMI 2.0) the eye is listed and not judged. Edit them in
<kbd>fysa/data/profiles.json</kbd>, or add your own in
<kbd>~/.fysa/profiles.json</kbd>.</p>
<p><b>Mode conversion</b> (Scd21) is how much of the differential signal turns into
common mode through the pair: skew and asymmetry raise it. It is plotted and listed at
Nyquist as information, and is not judged.</p>
"""),
    ("Transient Simulator", """
<p><b>Simulate &gt; Transient Simulator</b> (<kbd>Ctrl+Shift+T</kbd>) opens a copy of the
selected Board signals or the current SI Lab schematic. Use <b>Circuit</b> to measure
voltages and currents. Select a single-ended via with two reference planes for a plane
voltage map, a return-path comparison or animated 3D fields.</p>
<p>For the animated via example, choose <b>Video demo • via transition</b> in
<b>Circuit</b> and click <b>Run transient</b>. Pause near 115 ps. The upper
plane shows sheet current on the side facing the trace. The edges show electric
field between the two GND planes. Tick <b>Pin A</b>, change <b>Stitching</b>
on <b>Via</b> to <b>4 vias</b> and run again. Try <b>1 via (+Y)</b> for a
single local return. The preset uses estimated dimensions and pulse timing.</p>
<p>After a preset run, choose <b>Check against openEMS</b> for an independent
solve with the same pulse. Set up openEMS in <b>Solve in 3D</b> first.
<b>Measurements &amp; model</b> compares peak plane voltage, sheet current under
the feed and electric field at a fixed point in the gap, per volt at the source.
The separate openEMS coupon solver uses a Gaussian pulse.</p>
<ol>
<li>Open <b>Via transition with one return via</b> from Examples. Select <b>VIA_TEST</b>
in Board or <b>V1</b> in SI Lab and press <kbd>Ctrl+Shift+T</kbd>. Choose
<b>3D fields • built-in</b>. On <b>Via</b> set <b>Stitching</b> to <b>None</b>
and click <b>Run transient</b>.</li>
<li>Select <b>Jsurf + E field</b> and <b>L2 outer</b>. The plane shows sheet current
in A/m. The edges show electric field between the planes in V/m. Set either colour
limit to zero for <b>Auto</b>.</li>
<li>Tick <b>Pin A</b>, set <b>Stitching</b> to <b>As drawn</b> and run again to
restore the single return via. Compare both panels near 350 ps. They share a cursor
and colour scales. Drag to pan, <kbd>Shift</kbd>+drag to orbit and scroll to zoom.
Choose <b>E + surface current</b> to see current direction.</li>
<li>Double-click the horizontal view to add a probe, drag a probe to move it and press
<kbd>Delete</kbd> to remove the selected ones. The <b>Probes</b> tab lists them. Run again
to measure at the new positions.</li>
</ol>
<p>The three packaged examples have matching entries in <b>Circuit</b>.
Choose <b>Demo • no return via</b>, <b>Demo • one return via</b> or
<b>Demo • four return vias</b>. Select <b>As drawn</b> to use their via locations.</p>
<p>The built-in model uses a finite rectangular four-layer coupon and straight feeds.
Check the finer mesh before relying on amplitudes. The optional openEMS board cutout
uses the original local copper. <b>Apply via to SI Lab</b> saves geometry in the
schematic only. See <kbd>docs/transient-simulator.md</kbd> for assumptions.</p>
"""),
    ("Solve in 3D", """
<p><b>Simulate &gt; Solve in 3D</b> cuts a via, a pair's two vias, a plane crossing or a
part's footprint out of the board and solves it with openEMS, a separate field solver that
FYSA downloads when you ask for it (64-bit Windows, 65 MB). Select a signal first.</p>
<ul>
<li>The preview shows the copper to be solved and the numbered ports, and the line below it
a rough time.</li>
<li>The solve runs in the background and can be stopped.</li>
<li>The result is drawn beside FYSA's fast model, with a verdict on how alike they are.</li>
<li>Results for vias and plane crossings then replace the fast model in every simulation,
until the board changes there. <i>Use 3D results</i> on the Simulation tab turns them off.
Footprint results are for viewing and Touchstone export only.</li>
</ul>
<p class='muted'>Checked against finer openEMS runs, not against measurements. A via-in-pad
cannot be solved yet. <kbd>docs/solver-3d.md</kbd> lists what is left out.</p>
"""),
    ("Eye masks", """
<p>An eye mask is a shape in the middle of the eye that the signal must stay out of, with
outer limits it must not pass. Pick one above any eye (Signal Integrity, All pairs, and SI Lab's Eye
tab). The choice is saved with the project, and both board tabs share it. Changing it
judges the eyes again without a new simulation.</p>
<ul>
<li><b>From the interface profile</b>: a channel takes its interface's own mask, where
FYSA has one (USB 2.0 and PCIe 1.x);</li>
<li><b>Typed-in mask</b>: under <i>Mask settings</i>, for a figure from a chip's datasheet.
Equal times give a rectangle, full height at 0.5 UI a diamond, anything between a hexagon;</li>
<li><b>built-in masks</b>: point at one for its document, table, test point and bit rate.</li>
</ul>
<p>Every simulated bit is tested. The margin is how far the shape can grow before a bit
touches it (negative: how far it must shrink), with the smallest distance in mV and in UI.
A cross marks the tightest place, and the <i>Mask</i> button above the plot shows or hides
the shape. On a channel the mask is one of the checks behind its verdict; on the Signal Integrity tab it
is shown beside the net's verdict, which stays the one on its edges.</p>
<p>A built-in mask applies at one test point and bit rate. On any other eye it is drawn
dashed and <b>not judged</b>. FYSA's board eyes are at the receiver's pins; if your net ends
at a connector, set <i>The eye is at</i>.</p>
<p><b>USB 3 and HDMI 2.0</b> masks are judged on the All pairs page only, against the eye at a
bit error ratio (the dotted outline). Set a receive equaliser (CTLE or DFE) and the random
jitter in the simulation settings first. FYSA cannot check your equaliser against the
standard's. <b>LPDDR4</b> masks, and a <b>DDR4</b> one you type in, are judged around the data
strobe on the Interfaces tab's DDR page, by the <kbd>ddr</kbd> command and in the report.</p>
<p class='muted'>The eyes have no random jitter or noise, so clearing a mask is not a
compliance result. <i>Transmitter jitter</i> widens the mask by half of the figure on each
side. <i>Best position</i> moves it in time to where it fits best, and says by how much.</p>
"""),
    ("Result tiles and colours", """
<p>Each results tab starts with a row of tiles: how many nets, pairs or channels were
checked and how many passed, were flagged or failed. Green with &#10003; is a pass,
amber with ! a warning, red with &#10007; a failure; the same three mark a row's status
and the board's <i>Verdict</i> colours.</p>
"""),
    ("Messages and Settings", """
<p><b>Messages</b> keeps the log. <b>Settings</b> is a list of pages, each
row saying how its page is set: theme and colour
scheme (every open window changes at once), the aggressor / victim
colours, and how extended nets are joined (the largest series resistor and smallest
series capacitor that still join two nets into one signal).</p>
<p><b>File &gt; Export Settings…</b> (or <i>Share settings</i> on the Settings tab)
saves the theme, colour scheme, aggressor / victim colours, the table export choices and how
SI Lab's Live engine re-runs to a file, to use on another computer or across a team;
recent designs and what is saved with a design stay out. <b>Import Settings…</b> reads
one back: it lists the settings that differ from yours, untick any to keep, and nothing
changes before OK. A file from another tool (FYTA, FYPA) is imported in that tool.</p>
<p>A FYSA set up with its Windows installer looks for a new version on GitHub each time
it starts. It asks before it downloads or installs anything, and shows the release notes and the
download size. <b>Later</b> asks again another day; <b>Skip this version</b> waits for the next
one. <i>Help &gt; Check for Updates</i> looks straight away, and offers a skipped version again.
Settings turns the automatic check off and picks the <b>Update channel</b>: <b>Stable</b> for
finished releases, <b>Pre-release</b> for test versions of the next one too, or <b>Latest
commit</b> for the newest code that passed the tests, which can be unfinished. FYSA won't
update while a run, report, import or other task is going, or while another FYSA window or
command is open. The version in the zip, and FYSA run from source, don't update
themselves.</p>
"""),
    ("Design changed on disk", """
<p>After you save the design in Altium or KiCad, FYSA notices when it comes back to the
front: a <b>DESIGN CHANGED &middot; Reload</b> chip appears at the right of the menu
bar. Click it (or <b>File &gt; Reload Design</b>) to read the design again; results
are cleared, because they were for the old board.</p>
"""),
    ("SI Lab (no board)", """
<p>From the launcher's <b>SI Lab</b> card (or <b>File &gt; New SI Lab Design</b> there):
a schematic of drivers, transmission lines, vias and receivers to try a link before
there is a board. New designs start blank; <b>File &gt; Open Example</b> has working
links to start from. Buffers are ideal or IBIS (large FPGA files are indexed once and
searched); lines are typed in, field-solved from a cross-section, RLGC or Touchstone.
<b>Live</b> re-runs as you edit (IBIS linearised); <b>Accurate</b> runs the full
nonlinear IBIS. Run at one corner or all three, and sweep any number. Saved as a
<kbd>.whatif</kbd> JSON file; <kbd>FYSA.py silab run file.whatif</kbd> runs it from
the command line. F1 in its window has the details.</p>
<p><b>Signals &gt; Open in SI Lab</b> (Ctrl+Shift+W) opens an editable copy
of the selected signals. Drag a box over several or Ctrl+click to add one, or Shift+click the tracks to
experiment on. The default keeps the whole circuit with picked tracks marked and
separately editable. You can also isolate a continuous section or a path between pins.
Choose neighbours and differential pairs, then review the endpoints and assumptions.</p>
<p>Click a symbol to highlight its original copper or click the board to locate the
symbol. <b>Compare</b> uses the original circuit saved in the SI Lab file.</p>
<p class='muted'>The <b>Scenarios</b> tab here is the board-mode counterpart: it changes
the stackup and widths of the loaded board.</p>
"""),
    ("Command line", """
<table>
  <tr><th>Command</th><th>Does</th></tr>
  <tr><td><kbd>FYSA.py summary &lt;design&gt;</kbd></td><td>Nets, layers and stackup</td></tr>
  <tr><td><kbd>FYSA.py gaps &lt;design&gt; [--for impedance]</kbd></td><td>The Checklist:
  what the design still needs</td></tr>
  <tr><td><kbd>FYSA.py impedance &lt;design&gt;</kbd></td><td>Every trace against its
  target, with its accuracy</td></tr>
  <tr><td><kbd>FYSA.py path &lt;design&gt; --net N [--net N2]</kbd></td><td>Impedance along
  a net (or a pair) and its TDR</td></tr>
  <tr><td><kbd>FYSA.py rules &lt;design&gt; --aggressor-class ...</kbd></td><td>Signal
  rules, saved in the project</td></tr>
  <tr><td><kbd>FYSA.py noise &lt;design&gt; [--pdn FILE]</kbd></td><td>Crosstalk and supply
  noise per victim</td></tr>
  <tr><td><kbd>FYSA.py si &lt;design&gt;</kbd></td><td>Reflections, timing, via stubs</td></tr>
  <tr><td><kbd>FYSA.py channel &lt;design&gt;</kbd></td><td>Differential pairs and
  channels</td></tr>
  <tr><td><kbd>FYSA.py sparams &lt;design&gt; out.s2p --net ... --port ...</kbd></td>
  <td>Touchstone export</td></tr>
  <tr><td><kbd>FYSA.py solve3d &lt;design&gt; --net N [--solve 1]</kbd></td>
  <td>List, or solve in 3D, a net's vias and plane crossings</td></tr>
  <tr><td><kbd>FYSA.py report &lt;design&gt; out.pdf --noise --si --channels</kbd></td>
  <td>The report</td></tr>
  <tr><td><kbd>FYSA.py silab new|check|run|ibis ...</kbd></td><td>SI Lab: no
  board</td></tr>
</table>
<p class='muted'><kbd>--set name=value</kbd> overrides a simulation setting for one run;
<kbd>--save</kbd> keeps it.</p>
<p><kbd>impedance</kbd>, <kbd>coupling</kbd>, <kbd>noise</kbd>, <kbd>si</kbd>,
<kbd>channel</kbd>, <kbd>gaps</kbd> and <kbd>path</kbd> take <kbd>--json</kbd>: the
whole result as one JSON document on standard output, with the settings and assumptions
it rests on (progress goes to standard error). With <kbd>--fail-exit</kbd> they exit
with status 1 when something fails or is flagged, for scripts and CI.</p>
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
    ``(title, html)`` (SI Lab's); *expanded* opens to start."""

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
        themed_style(self.browser, lambda t: (
            f"QTextBrowser {{ background-color: {t['bg']}; color: {t['fg']}; }}"))
        self.browser.setHtml(help_html(self.expanded, self.sections))
        lay.addWidget(self.browser)

    def apply_theme(self) -> None:
        """The page again: its colours are written into the HTML."""
        bar = self.browser.verticalScrollBar()
        pos = bar.value()
        self.browser.setHtml(help_html(self.expanded, self.sections))
        bar.setValue(pos)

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
