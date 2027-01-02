# FYSA - FEM Y-parameter Signal Analyser

**Free, open-source signal-integrity (SI) analysis for PCBs.** FYSA reads an
Altium, KiCad or Cadence Allegro design, an IPC-2581 file or an ODB++ job, directly and tells you how much noise reaches your
sensitive signals, by which path (crosstalk, the supply, the return path),
and whether your fast signals arrive cleanly and on time.

![FYSA SI Lab: an LVDS point-to-point link drawn as a schematic, passing at 800 Mb/s, with the receiver's eye diagram below](screenshots/whatif-lvds-eye.png)

> **Disclaimer:** FYSA is a design-aid tool. Treat its results as guidance
> and validate against measurement. See [Validation](docs/validation.md) for
> how its solvers compare with closed-form answers and with measurements of
> three microstrip boards (on the one measured to 14 GHz it passes to 10 GHz
> and is inconclusive above), and what each model leaves out.

## What it does

**Noise on sensitive signals**

- Pick the aggressors (fast switching signals) and victims (sensitive
  signals) on the board, or by net class and name pattern.
- A geometric coupling scan: every aggressor &rarr; victim pair ranked by
  coupled length, spacing and coupling coefficients from a 2D field solver.
- Crosstalk simulated as coupled transmission lines, with every part around
  the victim: its amplifier, filter and converter. Aggressors that run
  beside a victim together are one coupled bundle.
- The supply path: each driver's switching current through the rail's
  impedance and the victim parts' PSRR, through regulators and ferrites
  between rails. The rail impedance is a cavity model of its plane pair
  (parts at their positions, plane resonances), or FYPA's PDN export when
  you have one.
- Return-path noise where an aggressor changes layer and its return has to
  cross between reference planes.
- A noise budget per victim, by path, in its own signal band, with scenarios:
  wider spacing, guard traces, a series resistor, slower edges.

**Board check**

- 48 geometry rules read from the layout: the copper under a trace (splits,
  voids, layer changes with no return via), spacing, routing and vias,
  differential pairs, supplies and decoupling, connectors, ESD parts and
  crystals.
- Limits can be saved as named profiles, such as a tight and a lenient one, picked
  for any board, and exported and imported as a file.
- Every limit names its source and can be changed. One with no published source
  only warns, until you set your own. A finding that is fine can be accepted with a
  note, and comes back if the copper there changes. See
  [what it rests on](docs/validation.md#board-check-fysaboardcheck).

**Signal integrity**

- Trace impedance per layer and width against each net's **target**, read
  from the design's net classes (`50Z`, `90Z_Diff`) or set per class; each
  value with its typical accuracy; and a calculator that draws the
  cross-section's field (odd or even mode for a pair).
- Impedance **along a net's path**, surface pads included, with its **TDR**; the plot's cursor marks
  the position on the board.
- **Trace properties** on the board: click a trace, or pick segments of it, for
  its impedance, capacitance, inductance, delay, resistance and loss, per unit
  length and in total, and how much of it really runs over a plane. A leg of a
  differential pair can be turned to the **pair**: differential figures, the
  skew, and the differential impedance along it.
- Reflections at every receiver, with a suggested series termination.
- A trace that crosses a **slot, void or split in its reference plane** is
  modelled, not only flagged: a slot adds its inductance in series (within a
  few percent of a 3D solver at low frequency), a split the path through the
  plane beyond it and the capacitors across it. It shows in the reflections,
  eyes, TDR and exported S-parameters, and the Board check finding names the
  value. Above a slot's resonance, and for a split, it is an estimate: see
  [what it leaves out](docs/validation.md#plane-gaps-fysasimplanegappy).
- **[Transient Simulator](docs/transient-simulator.md)** in Board and SI Lab
  (`Ctrl+Shift+T`). Drive the circuit with a pulse or recorded waveform,
  measure voltages and currents, and compare a via with and without local
  returns. The built-in 3D solver animates the fields on a finite four-layer
  coupon. Choose **Video demo • via transition** to follow sheet current
  and electric field together. Compare zero, one and four return vias
  with linked playback, or open the three packaged Board and SI Lab
  examples. See the [openEMS comparison](docs/transient-validation.md).
- **Solve in 3D**: a via, a pair's vias, a plane crossing or a footprint cut
  out of the board and solved with openEMS (a separate program, downloaded on
  request). Via and plane-crossing results replace the fast models in every
  simulation until the board changes there: see
  [how far to trust it](docs/solver-3d.md).
- Bus skew and SPI round-trip timing, via-stub resonance, eye diagrams. Vias
  use their real antipads, measured from the copper.
- **Back-drilled vias**: a KiCad 10 via's back-drill is read from the board
  file; for other designs, name the back-drilled nets and the stub the drill
  leaves in Simulation setup (*Back-drilled nets*, *Stub left by
  back-drilling*). The shortened stub goes into the stub check, eyes,
  channels, TDR, S-parameters and SI Lab.
- **Vias from their fields** (on by default): the inductance follows the return
  current through the ground vias nearby, the capacitance is solved for the
  barrel, its pads and the planes' holes, and power lost between the planes is
  in it.
- **What lies round a trace** (each a setting, on by default): slots, splits and
  voids in its plane, for single traces and pairs; ground copper beside it; width
  steps and open ends. How far each can be trusted is in
  [docs/validation.md](docs/validation.md).
- Differential pairs and channels: impedance, skew, loss, mode conversion and
  PRBS eyes, with transmit FFE, receive CTLE and DFE; the **eye at a bit
  error ratio** (statistical eye: contour, height and width at BER 1e-12 or
  the one you set, bathtub curves, and a jitter budget of RJ, DJ and TJ);
  a pass / warning / fail
  **verdict** against an interface profile (USB, PCIe, DDR, HDMI, LVDS, MIPI
  and others, as guide values); Touchstone S-parameter export.
- **Eye masks** on every eye: built-in (USB 2.0, PCIe 1.x, QSGMII, HDMI 1.3) or
  typed in, with the margin in %, mV and UI. USB 3 and HDMI 2.0 are judged on the
  equalised eye at a bit error ratio, LPDDR4 writes around the data strobe.
- **DDR memory interfaces** (a first version, from the command line): the
  clock, address and byte-lane nets grouped from their names; flight times
  and skews from the field-solved delays (data to strobe, strobe to clock,
  address to clock, fly-by stubs) in picoseconds and as a share of the bit
  time; each data eye at the memory and at the controller; where the strobe
  sits against it; and setup and hold margins as routed, with the strobe
  centred, and per bit. DDR3 device timing is quoted from a datasheet table;
  DDR4's is typed in. Guidance, not compliance
  ([what it rests on](docs/validation.md#ddr-memory-interface-timing-fysasimddrpy-fysaddr_rolespy)).
- **I2C buses** (also SMBus and PMBus nets): each device's leakage and
  capacitance (from its datasheet, typed in, or the I2C limit), the trace
  capacitance and the pull-ups, simulated at 100 kHz, 400 kHz and 1 MHz; the
  margins against the I2C specification, the highest clock to expect, and for
  each speed the range of pull-up that works and what to change it to
  ([what it rests on](docs/validation.md#i2c-buses-fysasimi2cpy-fysai2c_buspy)).
- **PCI Express links**: the lanes, found from the net names and followed
  through their AC coupling capacitors; the loss, return loss, skew and
  impedance of each pair at each generation from 2.5 to 32 GT/s; missing or
  odd capacitors; and the fastest generation the routing supports, with what
  stops the next one. Guidance, not compliance
  ([what it rests on](docs/validation.md#pci-express-links-fysasimpciepy-fysapcie_linkspy)).
- **USB, LVDS and MIPI links**: each link's loss, return loss, skew, impedance
  and eye at each of its speeds, and the fastest its routing supports; the
  capacitance of protection parts and the AC coupling for USB; the termination
  and the skew to the clock for LVDS; the lane skew for MIPI D-PHY. Guidance,
  not compliance
  ([what it rests on](docs/validation.md#usb-lvds-and-mipi-links-fysasimpair_linkpy-fysapair_linkspy)).
- **SPI, SD and eMMC buses**: every line's flight time and ringing, with a
  series resistor to try; the setup and hold time left at each clock or speed
  mode with the parts' figures from their datasheets; and the highest one that
  passes. Guidance, not compliance
  ([what it rests on](docs/validation.md#spi-sd-and-emmc-buses-fysasimclocked_buspy-fysaclocked_buspy)).
- A design report (HTML or PDF), usable in CI.

**Finding your way**

- A **Checklist** of what the design does not say and FYSA has filled with a
  default, most important first, each with a button to where it is set.
- Results **painted on the board**: colour the copper by impedance deviation,
  by crosstalk or by verdict.
- Summary tiles on every results tab: how many passed, were flagged, failed.
- JSON output and exit codes from the command line, for scripts and CI.

**SI Lab: before there is a board**

- Draw a link on a schematic: drivers, transmission lines, vias, receivers,
  terminations, R / L / C and S-parameter blocks; point to point or
  multi-drop, single-ended or differential.
- Buffers are ideal or **IBIS**. Large FPGA files (hundreds of MB, a thousand
  models) are indexed once and searched by name, type or pin; a pair's
  on-die termination, threshold and skew come from the file. **IBIS-AMI**
  transmitters and receivers run their vendor equaliser libraries.
- Lines are typed in (Z0, delay, loss), solved from a cross-section, given as
  RLGC, or a Touchstone file. **Coupled lines** (2 to 4 side by side) show
  crosstalk from an aggressor onto a quiet victim.
- **Live** engine (IBIS linearised) re-runs as you edit; **Accurate** runs
  the full nonlinear IBIS curves and switching waveforms in time.
- **Supply noise** (Accurate engine): a *Supply rail* block gives IBIS
  drivers a real power and ground path, so simultaneous switching shows as
  supply droop, ground bounce, noise on quiet outputs and later edges.
  Power-aware models' `[Composite Current]` and `[ISSO PU]` / `[ISSO PD]`
  tables are used where the file has them.
- Typical, slow-weak and fast-strong corners, and sweeps of any number:
  waveforms, eyes, and a pass / fail table of margins, overshoot and timing;
  a **PDF or HTML report** of it all.
- **Signals > Open in SI Lab** turns a routed signal (with
  its strongest aggressors, if you like) or differential pair into a
  topology to experiment on.

Uses [altium_monkey](https://github.com/wavenumber-eng/altium_monkey) to read
Altium project files. Its design importers and viewer come from
[FYPA](https://github.com/anarthrous-eda/FYPA), FYSA's sibling tool for power
delivery; FYSA runs on its own, and reads FYPA's PDN export when you give it
one.

## Download

Windows, no Python needed. Every release is on the
[releases page](https://github.com/anarthrous-eda/FYSA/releases), the
[latest](https://github.com/anarthrous-eda/FYSA/releases/latest) first. A
release without an installer predates it: use its zip (see *Without installing*
below).

**Installing.** Download `Anarthrous.FYSA-win-Setup.exe` from the release and
run it. It installs FYSA for your user account, without administrator rights,
and adds shortcuts to the desktop and Start menu.

- Windows SmartScreen may show a blue warning, because the installer is
  unsigned: click **More info**, then **Run anyway**.
- To uninstall, use *Windows Settings > Apps > Installed apps*. Your settings,
  caches and example copies stay.

**Updates.** An installed FYSA looks for a new version on GitHub each time
it starts, and asks before it downloads or installs anything. *Help > Check for
Updates* looks straight away. The *Settings* tab turns the automatic check off
and picks the channel:

| Channel | You are offered |
|---------|-----------------|
| Stable (the default) | Finished releases |
| Pre-release | Test versions of the next release, and finished releases |
| Latest commit | The newest code that passed the tests; it can be unfinished |

FYSA won't update while a run or another task is going, or while another FYSA
window or command is open.

**Without installing.** `FYSA_v<version>.zip`, in every release, is the whole
program: extract it somewhere permanent and double-click `FYSA.exe`. Keep
`FYSA.exe` and the `_internal\` folder together. It doesn't update itself.

On Linux or macOS, or to work on the code, see
[Running from source](#running-from-source).

## Quick start

1. **Open your design.** *File > Open Design* (`Ctrl+O`): an Altium
   `.PrjPcb` or `.PcbDoc`, a KiCad `.kicad_pcb`, an Allegro `.brd` or an
   IPC-2581 `.xml`, or an ODB++ job (its `.tgz` or `.zip`, or the
   `matrix/matrix` file in its folder).
2. **Read the Checklist tab.** It lists what the design does not say (a Dk,
   which signals matter, target impedances, driver models) with a button to
   the tab that sets each. An analysis is ready when nothing of high or
   medium priority is open for it.
3. **Say which signals matter.** Click a signal on the board and tag it
   **Aggressor** (`A`) or **Victim** (`V`); `Ctrl`+click to tag several at
   once. Or pick net classes, single nets, differential pairs and name patterns
   on the *Simulation* tab.
4. **Press Run**, at the right of the tabs. It runs *Impedance*, *Coupling*,
   *Board check*, *Noise*, *Signal Integrity* and *Interfaces* in turn, skipping any whose results are up to
   date; each tab can also be run by itself. Each starts with tiles that
   count what passed and what was flagged, lists the worst first and says
   what it assumed.
5. **Look at the board.** The list at the top left of the board paints a result onto
   the copper, with a legend; its last choice, *Copper*, is the plain board in
   its layer colours. The buttons over the board switch between 2D and
   3D, and between the layers and a realistic picture of the finished board
   with its parts' 3D bodies.
6. **Try a change.** On the *Scenarios* tab, change the stackup or trace
   widths and compare the impedances - and, if you tick them, the coupling,
   noise and signal integrity - with the design as it is.

*File > Close Project* (Ctrl+W) closes a design and returns to the launcher; in
an SI Lab window the same item is *File > Close SI Lab*. *File > Exit* (Ctrl+Q)
quits FYSA.

To try it without your own board, click **Try an example board…** on the
launcher's Board card, or **Try an SI Lab example…** on its SI Lab card (or
*File > Open Example*). Boards and SI Lab designs are on separate tabs. Each example
has tags that say what it is for: demo, tutorial, user guide, validation (it has published measurements to compare with)
or verification (it has known answers to check against). The
[demo board](ExampleDesigns/Demo_Board) comes set up: press **Run** and every
results tab has something to show. The [I2C board](ExampleDesigns/I2C_Board) has a
bus to check on the *Interfaces* tab. The **Help** tab (`F1`) has every shortcut and what each tab does.

## Documentation

| | |
|---|---|
| [Validation](docs/validation.md) | Every solver against exact results and published formulas, and a [measured microstrip](docs/validation.md#measured-microstrip-01---14-ghz-exampledesignsvalidation_fr4_microstrip); what each model leaves out |
| [Similarity score](docs/validation.md#s-parameter-comparisons-fysavalidationsimilaritypy) | One number for how alike two sets of S-parameters are: `python -m fysa.validation.similarity a.s2p b.s2p` |
| [Cross-check](docs/validation-crosscheck.md) | FYSA against independent free solvers: two 2D field solvers and openEMS in 3D, with every gap found |
| [Two shared PDN tutorials](ExampleDesigns/Multiport_PDN/README.md) | Measure noise at a quiet port, stagger two IBIS drivers and compare the receiver eyes |
| [Transient Simulator](docs/transient-simulator.md) | Compare return paths, play 3D fields and probe transients in Board and SI Lab |
| [Solve in 3D](docs/solver-3d.md) | Vias, plane crossings and footprints with a 3D field solver: use, accuracy, run times and what it leaves out |
| [openEMS trial](docs/3d-solver-trial.md) | What a 3D solver took to install, set up and run: effort, run times, licences |
| [Open measured data](docs/open-measured-data.md) | The public measurements FYSA is compared with, the ones that were not usable, and what no open data covers |
| Help tab (`F1`) | Shortcuts, mouse controls and every tab, in the app |
| [Graph workbench](docs/graph-redesign.md#using-the-workbench) | Split traces, compare A/B cursors and jump to a trace's maximum or minimum |
| [Developer guide](docs/developer-guide.md) | Building the executable, releases |

## SI Lab

On the launcher, the **SI Lab** card starts a blank topology
or opens a `.whatif` file. No board is required. To start from a working link instead,
**Try an SI Lab example…** has LVDS, LVDS with breakouts, single-ended, multi-drop bus
and crosstalk designs. Try the [SI Lab walkthrough](docs/whatif-workspace.md)
with `python FYSA.py gui --silab multidrop` or `FYSA-SILab.cmd` on Windows.

1. **Draft.** The controls at the top centre of the schematic switch modes.
   Open *Blocks* to drag symbols onto the canvas. Wire pins by
   dragging from pin to pin. Three or more pins form a multi-drop junction.
   Drop a series component on a highlighted single-ended wire to insert it.
   For differential links, wire P (+) and N (−) separately or Shift-drag
   between matching pins to connect both. Try `python FYSA.py gui --silab split`
   to edit the two 50 Ω breakouts independently on either side of a 100 Ω pair.
2. **Set it up.** Select a symbol to edit its values above the canvas.
   Drag a number horizontally or type a value with units and press Enter.
   The Inspector keeps your chosen tab across selections. Double-click a
   symbol to open its *Properties*. For an IBIS buffer,
   click the *IBIS model* row to open the file and list its models: type words to
   narrow them (`lvds 1.3`, `hstl12 40`). The details pane says what FYSA
   will use: rails, C_comp, V-t tables, thresholds per corner, the pair and
   its on-die termination, and whether it is IBIS-AMI (the analog buffer is
   simulated; the algorithmic equaliser is not).
   Tick up to four models under *Compare* to see their switching edges, I-V
   curves and edge times together before you pick one.
3. **Run.** The top-right *Run* button switches to *Stop* while running.
   Clear *Auto-run* beside *Engine* to switch from *Live* to *Manual*
   with the same linearised solver. Press F5 to run. *Accurate* (F5) steps
   the nonlinear buffers in time; use it where clamps conduct (Live warns).
   Choose a corner or all three; the ⇄ button beside any number sweeps it.
   *Stimulus…* sets a PRBS, clock, step or bit pattern.
4. **Probe.** Open *Measurements* and select a line to see both ends. The pin
   labels match the waveform colours. Hover either to find the other.
   Click a pin to probe it and Shift-click to add or remove another.
   Change pin names in *Display* beside *Fit* on the canvas. Search
   *Signals* to keep specific waveforms visible across selections.
   Ctrl+drag to zoom into a rectangle. Press Z to toggle *Box zoom*.
   Set cursor precision and voltage units under *Settings > Waveform readout*.
   Right-click a waveform or legend entry to customise its colour, pattern
   and width. Colours stay with traces as you change the selection.
   Set optional *VIN min* and *VIN max* in receiver properties to check
   external pin voltages against the red dashed limits. A zero excursion
   allowance flags any violation. Select a stackup line for its computed
   impedance and delay, plus per-unit-length C and L for a single trace.
   *Table* shows receiver verdicts and margins. Click a row to select
   the run. *Eye* shows one receiver at a time, against an eye mask if you
   pick one. Use *File > Export Report*
   (Ctrl+P) to save the schematic, setup, table, waveforms and eyes as PDF or
   HTML.
5. **Compare.** Pin a completed simulation as A. Edit the design and compare
   the new B waveforms and receiver margins against the reference. A stays
   in this window until cleared, replaced or a different topology opens.

Use **Ctrl+1** to return to the schematic, **Ctrl+2** for Messages,
**Ctrl+3** for Settings and **F1** for Help.

More to try:

- **Crosstalk.** A *Coupled lines* block holds 2 to 4 lines side by side
  (typed in as Z0 and a near-end coefficient, solved from a cross-section,
  or as L and C matrices). Set each driver's *Data*: *main* (the stimulus),
  *other* (an uncorrelated pattern: an aggressor) or *quiet* (a victim held
  low or high). A quiet receiver is judged on its noise against the
  threshold on its side. See the *Crosstalk* template.
- **Vias.** A *Via* block is a change of layer: the barrel between the two
  layers, from its hole, antipad and Dk (or a typed impedance), and a stub
  past either layer. Sweep a stub to see what back-drilling would buy. It is
  the model board mode uses: the via's pads, its return path and the coupling
  between a pair's two barrels are not in it.
- **Skew.** A differential driver's *Skew of N after P*; an IBIS pair's
  `[Diff Pin]` tdelay is added at each corner.
- **Supply noise (SSN).** Add a *Supply rail* block and type its id (e.g.
  `VR1`) into the *Supply rail* property of each IBIS driver that shares
  it. Give the block the package / board inductance and resistance of the
  power and ground paths, any decoupling between its two nodes, and
  optionally a PDN Touchstone file (FYPA's `export-z`); its pins `vdd` and
  `vss` can also be wired to capacitors or S-parameter blocks. Run
  **Accurate**: the rail's row in the table gives supply droop and ground
  bounce in mV (pass / fail against its *Rail noise limit*), the noise on
  each quiet output that shares the rail, and how much later the switching
  outputs cross than with ideal rails; `VR1.vdd` and `VR1.vss` are probes.
  A model with `[Composite Current]` draws its pre-driver and crowbar
  current too; one without draws only its pad current, which under-states
  the noise, and the run says so. The Live engine keeps ideal rails. What
  this model assumes and leaves out is in
  [docs/validation.md](docs/validation.md#power-aware-ibis-and-supply-noise-fysaprelayoutsupplypy).
- **Multiport PDN.** Connect different devices to one supply network. Add
  a *Multiport PDN* block, set its nominal voltage and Touchstone file, then
  choose **Create supply rails**. Assign each IBIS driver to the appropriate
  *Supply rail*. Several drivers can share one rail. Leave a rail without
  a driver to monitor an unloaded port. In **Accurate**, open **Results >
  PDN** for transfer impedance, source contributions, local supply voltage
  and port currents. **Eye > Compare ideal** compares receiver eyes at the
  same nominal supply. The Transient Simulator's **Circuit** engine uses
  the same shared network.
  **File > Multiport PDN examples > Open tutorials** opens the
  [offline guide](ExampleDesigns/Multiport_PDN/README.md). Both designs
  include all models. In the second example, the first run deliberately
  misses the quiet port's noise limit.
- **IBIS-AMI.** A driver or receiver whose model has an `[Algorithmic
  Model]` runs its library for this platform (Windows 64-bit `.dll`, Linux
  `.so`), as IBIS-AMI simulators do: `AMI_Init` of each on the impulse
  matrix (the channel's own impulse response and one row per crosstalk
  aggressor); with a transmitter model (FFE) the signal at the receiver is
  the stimulus through its `AMI_GetWave` and the channel, plus each
  aggressor's pattern; then the receiver's `AMI_GetWave`, repeated past its
  `Ignore_Bits`. The result is the probe `<receiver>.ami` and its own row
  in the table - judged about its own mid level after a receiver model (its
  output is in the model's units), against the receiver's thresholds after
  a transmitter model alone. *AMI parameters* overrides the `.ami` defaults
  (`CTLE.Mode=2`); the Inspector hides the AMI settings once it knows the
  model has no such part. The library runs inside FYSA: use models from vendors
  you trust.
- **From a board.** Choose one or several signals (drag a box over them), or Shift-click the tracks
  you want to edit. Choose **Signals > Open in SI Lab** (Ctrl+Shift+W).
  The default keeps the whole circuit and gives picked segments their own
  marked blocks. Vias retain their holes, antipads and stubs, with their pads
  as capacitors when that setting is on, and crossings of slots and splits
  become series inductors. You can also extract just a section or a
  pin-to-pin path.
  Review the endpoints, parts, differential pairs and optional neighbours
  before opening the copy. **Compare** uses the original circuit saved in
  the `.whatif` file. See [Working from a board](docs/whatif-workspace.md#working-from-a-board).

The file is JSON and can be written by hand or a script (parameter names
carry their unit: `length_mm`, `rise_ps`):

```sh
python FYSA.py silab new link.whatif --template lvds      # start from a template
python FYSA.py silab check link.whatif                    # what stops it running
python FYSA.py silab run link.whatif --corner all --engine accurate --csv out.csv
python FYSA.py silab run link.whatif --set "T1.length_mm=10 in" --plot rx.png
python FYSA.py silab ibis agilex_5_device_gpio.ibs --search "tds13 out" --drivers
python FYSA.py silab run link.whatif --corner all --pdf link.pdf       # a PDF report
python FYSA.py silab run link.whatif --html link.html                  # or HTML
python FYSA.py silab from-board Board.PrjPcb clk.whatif --net CLK      # a board signal
python FYSA.py silab from-board Board.PrjPcb bus.whatif --net CS --net DATA --split-all
python FYSA.py silab from-board Board.PrjPcb ain.whatif --net AIN --aggressors 3
python FYSA.py silab from-board Board.PrjPcb spi.whatif --net SCK --net MOSI --net AIN  # coupled to each other
python FYSA.py silab from-board Board.PrjPcb lnk.whatif --pair LNK_P LNK_N
python FYSA.py gui link.whatif                             # the schematic editor
```

`silab run` exits with status 1 when a receiver fails a margin or a supply
rail its noise limit. See
[Validation](docs/validation.md#si-lab-fysaprelayout) for how the
engines are checked and what they leave out.

## Targets, profiles and verdicts

**Target impedances** come from the design's net classes, so the Impedance
tab judges a board with nothing typed:

```text
Class 50Z, Z50, HS_50_OHM        ->  50 Ω single-ended
Class 90Z_Diff, DIFF100          ->  90 / 100 Ω differential
Class USB3_SS, PCIE_GEN3, LVDS   ->  that interface's impedance (an assumption)
```

*Impedance > Class targets…* sets a class's target, tolerance and interface
profile yourself; a fallback target covers nets in no such class. A
differential target compares Zdiff of the pair's coupled stretches. Each
impedance carries the solver's typical accuracy for that kind of section
(±0.5 % stripline, ±1 % outer-layer traces; see
[Validation](docs/validation.md#accuracy-shown-beside-an-impedance)).

**Interface profiles** give a channel its data rate, edge, swing and limits.
A channel whose class has one gets a verdict on loss and return loss at
Nyquist, skew and the eye: pass, warning (within 10 % of a limit, or the
impedance outside its window) or fail.

**Equalisation and BER** (Simulation > Settings, *Channel equalisation and
BER*; `--set` on the command line). A receive DFE of any number of taps,
with an optional tap limit and floating taps, comes after the transmit FFE
and the CTLE. Every channel also gets a statistical eye: the eye for random
data at the target BER, worked out from the pulse response rather than from
simulated bits. Give it the random, deterministic and sinusoidal jitter and
the receiver noise of your parts; they are 0 until set, and the eye then
holds the board's inter-symbol interference only. It has no crosstalk, no
clock recovery and no DFE error propagation
([what it was checked against and leaves out](docs/validation.md#statistical-eye-jitter-and-dfe-fysasimstateyepy-jitterpy-dfepy)).
`channel --json` carries it as `ber_eye`, contour included.

> **Profile limits are guide values** for a first look at one board. They are
> not any standard's compliance limits: a standard budgets a whole channel
> and often an equalising receiver, which a board-only, linear check does not
> reproduce. Where the receiver equalises (USB 3, PCIe 3 and up, HDMI 2.0)
> the eye is listed and not judged: a profile can carry a standard's
> reference equaliser and eye limits (`rx_eq`), but none of the built-in ones
> does, because no full set of numbers could be traced to a source.
> Impedances, loss budgets and edge rates
> were checked against published sources where one could be found; return
> loss, most skew limits and the eye limits are FYSA's own
> ([what was checked](docs/validation.md#what-the-profile-numbers-were-checked-against)).
> The profiles are in
> [`fysa/data/profiles.json`](fysa/data/profiles.json); add your own in
> `~/.fysa/profiles.json`.

## Eye masks

Pick a mask above any eye, or type one in under *Mask settings*. FYSA tests
every simulated bit and gives the margin: how far the shape can grow before a
bit touches it, and the smallest distance in mV and UI. A built-in mask
belongs to one test point and bit rate; on any other eye it is drawn dashed
and not judged. `python FYSA.py silab masks` lists them with their sources.

> **Clearing a mask is not a compliance result.** The eyes have no random
> jitter or noise. The masks and where each figure was read are in
> [docs/validation.md](docs/validation.md#eye-masks-fysasimeye_maskpy).

## Setting up signals by rule

On a board with many buses, tag by rule rather than by hand. Rules live in
the project file and add to the tags you set yourself; a signal's own tag
comes before a rule:

```text
Aggressors:  net class  SPI_BUSES          (read from the design)
Victims:     pattern    AIN_[0-7]*         (wildcards with ranges)
             pattern    re:^SENSE\d+$      (or a regular expression)
```

Set them on *Simulation > Signals*, where the same lists also pick single nets
and differential pairs, or from the command line:

```sh
python FYSA.py rules YourBoard.PrjPcb --aggressor-class SPI_BUSES --victim-pattern "AIN_[0-7]*"
python FYSA.py rules YourBoard.PrjPcb --classes      # list the design's net classes
```

## Models and settings

Everything a simulation assumes is on *Simulation > Settings*, with its unit
and help, and is listed in the report: clock rate, edge rate, activity,
losses, the supply path, timing and channel settings. Where your design
doesn't say, sensible defaults apply (a 40 Ω driver with 1 ns edges, 5 pF
receivers, an unmodelled pin as 1 kΩ to ground).

*Simulation > Drivers and receivers* lists every signal with the pin that
drives it. It is the one place a driver is set up. Each can have its own
frequency and pattern (a clock, or random data at a bit rate), so clocks at
different speeds run in one simulation. Its *Driver model* is one of:

- **Default**: the settings, with this pin's own resistance (a driver's output
  resistance), capacitance and edge where you type them,
- **IBIS file**: the file of its part, and which of the file's models (any of
  them where the file doesn't list the pin),
- **My own values**: levels, resistance and edges, single-ended or
  differential, as for an ideal driver in SI Lab.

The receivers are below it, with an IBIS file or a resistance and capacitance
to ground. On the *Board* tab, click a pad and press *Driver* or *Receiver* to
mark the pin and open it here; *Show on board* goes back.

*Simulation > Parts and power* holds what belongs to a whole part or a rail:

- an **IBIS** file (drivers linearised, receiver clamps from its curves; the
  *Signal Integrity* tab's *Run Accurate* uses the full tables on the nets you pick),
- **PSRR** and **EMIRR**, and whether a part is a **regulator**,
- an **edge rate** for a part's outputs,
- the **PDN files** exported from FYPA, one per rail.

Each choice that trades accuracy for speed is a setting: coupling between
aggressors, the plane-pair and return-path cavity models, counting
return-path noise in the totals, and the receiver clamp estimate.

## Using FYPA's PDN (optional)

FYSA estimates each rail's impedance itself. For a full plane solve, export
the rail from [FYPA](https://github.com/anarthrous-eda/FYPA) (its Impedance
tab's *Export > Touchstone*, or `FYPA.py export-z YourBoard.PrjPcb --rail +1V8`)
and add the `.sNp` on *Simulation > Parts and power*. The `.ports.json` FYPA writes
beside it maps each port to its part, so there is nothing to set up. Each
supply line in a noise budget says whether it used FYPA's PDN or FYSA's
estimate, and why.

Keep the two files together. The ports table identifies the PCB plane, IC
pad or IC die for each port of a new FYPA export. A **joint** model can
include die capacitance even at a plane or pad. Use **board only** in FYPA
when adding the package yourself. Older multiport files with die capacitance
carry a warning because their transfer terms omit that loading.

In SI Lab, use one **Multiport PDN** per physical network. Set each
Supply rail's *Shared PDN* and *PDN port* and run **Accurate**. This keeps
the complex transfer terms between locations. Ports left unassigned are
open by default. Set unused ports to a resistance in ohms or an AC short
with an entry such as `2=50, 3=short`. The rail's separate *PDN Touchstone*
option still uses a single port's self impedance for independent supplies.
Enter only additional power-path R, L and decoupling C. A matching value
raises a warning and stays in the circuit until you change it. Regenerate
old multiport files that included die capacitors before using their
transfer terms.

## KiCad designs

Every command that takes a `.PrjPcb` also takes a KiCad `.kicad_pcb` or
`.kicad_pro`. Run *Edit > Fill All Zones* before saving so the pours are in
the file. No KiCad installation is needed - FYSA reads the S-expression files
itself. See [`ExampleDesigns/KiCad_Sandbox/`](ExampleDesigns/KiCad_Sandbox)
for a minimal example.

## Allegro boards

FYSA opens a Cadence Allegro `.brd` (16.0 to 17.5) with no Allegro install,
through [allegro-brd-decoder](https://github.com/anarthrous-eda/allegro-brd-decoder).
The layer thicknesses and each dielectric's Dk and Df are read from the file
(thickness and Dk checked against Cadence's own report for one 16.6 and one
17.2 board; Df has no such reference, and other versions are read the same way
with the Checklist asking you to confirm them). The values
are whatever the designer typed into Allegro's cross-section, which is often
left at its defaults, so compare the *Stackup* tab with the fabricator's
drawing. If the stackup cannot be read the board opens with a default one
(1 oz copper, 1.6 mm) and the Checklist keeps the item open until you type the
real one. See [docs/allegro-stackup-notes.md](docs/allegro-stackup-notes.md).
There is no schematic. Newer (18.0+) and older (pre-16.0) files are refused
by name. Not affiliated with or endorsed by Cadence. Allegro is a trademark of
Cadence Design Systems.

## IPC-2581 files

FYSA opens an IPC-2581 (IPC-DPMX) file: the single `.xml` that KiCad 8 and
later, Allegro, Altium and other tools export with the whole board in it.
Every command that takes a `.PrjPcb` takes it too; FYSA tells it from other
XML by its root element. Export it with the copper layers, the drill layers
and the stack-up included.

- **Read:** the stack-up (layer order, copper and dielectric thickness, Dk and
  Df where the file has them), tracks and arcs, filled copper with its
  cut-outs, pads, vias with their layer span (a back-drilled via ends at the
  layer its back-drill must not cut), unplated holes and slots, parts with
  pins, values and fitted mark, nets, the board outline.
- **Not read:** negative plane layers, solder mask openings, text, silkscreen
  and drawings, 3D bodies, net classes, a panel's other boards. There is no
  schematic.
- **When the file lacks data:** with no stack-up section the board opens with a
  default one (1 oz copper, 1.6 mm) and the Checklist asks for the real
  thicknesses; a missing Dk or Df is asked for the same way as in any design.
- **Tested with:** one real file, revision C from Allegro 17.4 (the IPC-2581
  consortium's public "testcase 3"), and hand-written revision B and C files
  that follow the consortium's schemas. **No file exported by KiCad, Altium or
  any other tool was available, and revision A was not tested.** The standard
  itself (a paid document) was not read. See
  [docs/validation.md](docs/validation.md#ipc-2581-import-fysaimportersipc2581)
  for what was checked and what was assumed; compare a board you depend on
  with its source.

The XML is read with Python's own parser with document type declarations
refused, so a file cannot make FYSA expand entities or fetch anything.

## ODB++ jobs

FYSA opens an ODB++ job as it was sent (`.tgz`, `.tar.gz`, `.tar`, `.zip`) or
unpacked: in *Open Design* pick the archive, or the file `matrix/matrix`
inside the job's folder; on the command line give the archive or the folder.
An archive is read in memory and never unpacked to disk. FYSA reads the
copper, drills (with blind, buried and back-drilled spans), nets, parts,
outline and whatever stack-up the job carries; layers the job gives no
thickness for get a default and the Checklist lists them until you type the
real ones. There is no schematic. Written from the ODB++ 8.1 specification
and tested on hand-written jobs and two real 8.1 jobs saved by Valor NPI; no
job written by KiCad, Altium or Allegro has been tested.
[`docs/odbpp-import.md`](docs/odbpp-import.md) lists what is read and what
is left out. ODB++ is a trademark of Siemens; FYSA is not affiliated with or
endorsed by Siemens.

## Running from source

On Windows, double-click `FYSA-Sandbox.cmd` to open this copy of FYSA with the
Sandbox board, once `uv sync` has run.

FYSA uses [uv](https://docs.astral.sh/uv/) for dependency and Python-version
management. Install uv once (Windows):

```sh
winget install astral-sh.uv          # or: pip install uv
```

> **First-time install: restart your terminal.** The installer adds `uv` to
> your `PATH`, but shells that are already open don't see the change - you'll
> get `uv : The term 'uv' is not recognized`. Close and reopen the terminal.
> If you ran the install from the VS Code terminal, close and reopen **VS Code
> itself** (it caches the environment it was launched with; a new terminal tab
> isn't enough). `uv --version` should then work.

Then clone and sync:

```sh
git clone git@github.com:anarthrous-eda/FYSA.git
cd FYSA
uv sync
```

That's it. `uv sync` reads `pyproject.toml` + `uv.lock`, fetches Python 3.12
if it isn't already available (the version is pinned in `.python-version`),
creates a `.venv\` inside the repo, and installs every runtime + dev
dependency - including `altium_monkey`, at the version pinned in
`pyproject.toml` (the same release FYPA uses).

> **Python version: 3.12 only.** FYSA and `altium_monkey` pin
> `requires-python = ">=3.12,<3.13"`. `.python-version` selects 3.12, which
> uv fetches automatically.

Day-to-day commands:

```sh
uv run python FYSA.py gui path\to\YourBoard.PrjPcb   # run the app
uv run pytest -n 4 --dist loadfile                   # test suite
uv run ruff check .                                  # lint
uv run ty check                                      # type check
```

`uv run` automatically syncs the venv if it's out of date, so you don't need
to `activate` first. If you prefer the classic flow, `.venv\Scripts\activate`
still works.

`PyOpenGL` is required for the board viewer. A 3Dconnexion SpaceMouse works
too: `uv sync --extra spacemouse`, with 3DxWare installed.

## Command line

Open the viewer:

```sh
python FYSA.py gui path\to\YourBoard.PrjPcb
```

Or use the individual subcommands:

```sh
python FYSA.py summary   YourBoard.PrjPcb            # nets, layers, stackup, parts
python FYSA.py stackup   YourBoard.PrjPcb            # ply-by-ply stack and gaps
python FYSA.py traces    YourBoard.PrjPcb            # routed length and widths per net and layer
python FYSA.py xnets     YourBoard.PrjPcb            # nets joined through series parts
python FYSA.py tags      YourBoard.PrjPcb --suggest  # aggressor / victim tags and suggestions
python FYSA.py rules     YourBoard.PrjPcb ...        # signal rules by net class and pattern
python FYSA.py gaps      YourBoard.PrjPcb            # the Checklist: what the design still needs
python FYSA.py impedance YourBoard.PrjPcb            # trace impedance against targets; --layer/--width for one trace
python FYSA.py path      YourBoard.PrjPcb --net CLK  # impedance along a net and its TDR (two --net: a pair)
python FYSA.py coupling  YourBoard.PrjPcb            # coupling scan and return paths
python FYSA.py check     YourBoard.PrjPcb            # board check: 48 geometry rules on the layout
python FYSA.py noise     YourBoard.PrjPcb            # crosstalk + supply noise per victim; --pdn FILE
python FYSA.py si        YourBoard.PrjPcb            # reflections, termination, timing, via stubs
python FYSA.py channel   YourBoard.PrjPcb            # differential pairs and channel eyes
python FYSA.py channel   YourBoard.PrjPcb --set eye_mask=usb2_hs_rx --set mask_point=rx_connector
python FYSA.py silab    run LINK.whatif --mask custom --mask-set mask_inner_v=0.1   # an eye mask
python FYSA.py ddr       YourBoard.PrjPcb            # DDR interface timing: skews, eyes, strobe position, margins
python FYSA.py i2c       YourBoard.PrjPcb            # I2C margins at three speeds, highest clock, pull-up range
python FYSA.py pcie      YourBoard.PrjPcb            # PCIe links: loss, skew, highest generation
python FYSA.py usb       YourBoard.PrjPcb            # USB links; lvds and mipi work the same way
python FYSA.py spi       YourBoard.PrjPcb            # SPI buses: timing, ringing, highest clock; sd for SD/eMMC
python FYSA.py sparams   YourBoard.PrjPcb out.s2p --net N --port U1.1 --port U2.1
python FYSA.py report    YourBoard.PrjPcb report.pdf --noise --si --channels --ddr --i2c --pcie --usb --spi --check
```

`impedance`, `coupling`, `noise`, `si`, `channel`, `ddr`, `i2c`, `pcie`, `usb`, `lvds`,
`mipi`, `spi`, `sd`, `check`, `gaps` and `path` take `--json`: the whole result as one JSON document on standard output, with the
settings and assumptions it rests on (progress goes to standard error). With
`--fail-exit` they exit with status 1 when something fails or is flagged, as
`report --fail-exit` does. `report --json` without an output file prints the
report's numbers and writes no report:

```sh
python FYSA.py gaps    YourBoard.PrjPcb --for channels --fail-exit   # is the setup complete?
python FYSA.py channel YourBoard.PrjPcb --json --fail-exit > channels.json
```

`ddr` finds a memory interface from its net names; check what it found and
correct it, then keep the setup in the project:

```sh
python FYSA.py ddr YourBoard.PrjPcb --roles                  # the grouping it found
python FYSA.py ddr YourBoard.PrjPcb --controller U1 --standard ddr3 --speed 1600 \
    --odt memory=60 --odt controller=60 --role TP_CLK=none --confirm --save
python FYSA.py ddr YourBoard.PrjPcb --pin-delays U1=u1_pins.csv --save   # package delays: pin, ps
python FYSA.py ddr YourBoard.PrjPcb --json | jq '.interfaces[0].lanes[0].write.strobe'
```

DDR4 device timing is not built in (it could not be read in a primary
source): type the memory datasheet's values with `--param TdIVW_ui=...`, as
the Checklist asks. `--training write_levelling=yes` and its siblings say what
your controller's training does; FYSA simulates none of it and reports each
margin as routed, with the strobe centred, and per bit.

`i2c` finds the buses from their net names. What the board does not say is
typed in:

```sh
python FYSA.py i2c YourBoard.PrjPcb --only I2C1                      # one bus, every check
python FYSA.py i2c YourBoard.PrjPcb --pullup I2C1=2.2k --extra-pf I2C1=100   # try a pull-up and a cable
python FYSA.py i2c YourBoard.PrjPcb --device U3:leak_ua=1,c_pf=8 --save      # a datasheet's figures
```

`pcie` finds the links from the pairs' net names or a PCIe net class:

```sh
python FYSA.py pcie YourBoard.PrjPcb --only PCIE                     # one link, every check
python FYSA.py pcie YourBoard.PrjPcb --want PCIE=4 --board PCIE=card --save  # it is an add-in card, for Gen 4
python FYSA.py pcie YourBoard.PrjPcb --share PCIE=60                 # this board's part of the loss, %
python FYSA.py pcie YourBoard.PrjPcb --pair SSD_A_P,SSD_A_N=tx:0     # a pair it did not find
```

`usb`, `lvds` and `mipi` take a link's settings, `spi` and `sd` a bus's and its
parts' datasheet figures:

```sh
python FYSA.py usb YourBoard.PrjPcb --link USB:want=2,extra_pf=0.4   # Gen 2, with a 0.4 pF protection part
python FYSA.py lvds YourBoard.PrjPcb --link LVDS:rate_mbps=400,termination=inside
python FYSA.py spi YourBoard.PrjPcb --bus FLASH:clock_mhz=50 \
    --part U2:su_ns=2,h_ns=3,tv_ns=6 --part U1:su_ns=3,tv_ns=4 --save
python FYSA.py spi YourBoard.PrjPcb --net CK=clk@ADC --net DO=miso@ADC   # a bus it did not find
python FYSA.py sd YourBoard.PrjPcb --bus SD:want=4 --part U1:su_ns=1.5,tv_ns=2   # SDR50
```

`check` lists what breaks a geometry rule, with where, the limit and its source:

```sh
python FYSA.py check YourBoard.PrjPcb --rules                        # the checks and their limits
python FYSA.py check YourBoard.PrjPcb --all                          # every check, and why one was not judged
python FYSA.py check YourBoard.PrjPcb --only S1 --only X2            # just these
python FYSA.py check YourBoard.PrjPcb --limit X2.height=2 --off R1 --save   # your own limit, a check left out
```

`--set name=value` changes a simulation setting for one run (for example
`--set clock_hz=25e6`); `--save` keeps it in the project. A lone Altium
`.PcbDoc` is accepted in place of the `.PrjPcb` when you don't have the
project; use the `.PrjPcb` whenever you have it.

A design or its `.fysa` that names a file on another computer is refused,
because Windows would sign in to that computer with your account. Add
`--allow-share //server/share` when you know the server.

## Project file and cache

Everything you set up - tags, rules, settings, models, stackup overrides,
class targets and profiles, dismissed checklist items, scenarios, the memory interface setup - is saved on every change in a small `<design>.fysa` JSON file
beside the design. It never modifies the design's own files.

*File > Save Project As…* writes the setup to a `.fysa` of your choosing and
goes on working in it; *Save a Copy…* writes one and stays where you are.
Open a `.fysa` like a design: the design it names opens with that setup.

FYSA was called TYSA before. A `<design>.tysa` from then is still opened
when there is no `<design>.fysa` (the next save writes the `.fysa`), and
`~/.tysa/profiles.json` is still read when there is no `~/.fysa/profiles.json`.

Reading a large Altium board takes a while, so FYSA keeps the extracted
design in `FYSA/.cache/<design>_<hash>/`, as FYPA does, and reuses it until
the design files change. *File > Reload Design* reads the design again; when
you save the design in Altium or KiCad while FYSA is open, a **DESIGN
CHANGED** chip appears on the menu bar to do the same. To clear every cached
design, delete the `.cache/` directory - it regenerates on the next run.

## License

AGPL-3.0-or-later. See [LICENSE](LICENSE) and [NOTICE](NOTICE) for upstream
attributions, including the code copied from FYPA.
