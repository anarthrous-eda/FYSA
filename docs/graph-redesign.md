# FYSA graph redesign

## Using the workbench

All eleven FYSA graphs share the same controls. The Inspector starts closed.
Noise starts with separate lanes for the victim and receiver. Other line
graphs start overlaid. **Split traces** switches between the two views.
The horizontal axis, zoom and cursors are shared across lanes. Large sweeps
show four lanes at a time. Choose a trace in the Inspector to bring it into view.

Move to inspect, click to pin, or drag either cursor. **A/B** enables a
second cursor. The Inspector shows both readings and signed B − A differences
for the selected trace. The lower-left **A** and **B** controls each have a
dropdown and a right-click menu.

1. Right-click **A**, choose a trace and select **Maximum**.
2. Right-click **B**, choose the same or a different trace and select **Minimum**.
3. Open **Inspector** to compare values or repeat the search with its buttons.

![FYSA Along the path with cursor A on maximum section impedance and cursor B on minimum TDR](graph-redesign/cursor-jumps.png)

Here the bottom bar identifies both jumps. A found **63.359 Ω** on the
section trace at 21.5 mm. B found **35.642 Ω** on the TDR trace at 59.418 mm.
The Inspector has TDR selected, so it compares **TDR at both positions**.
Switch its trace selector to compare the two section impedances instead.

A jump pins the chosen cursor without moving the other. The default range
is the current horizontal view, or both axes for a grid. **Entire plot**
includes samples outside the zoom. Extrema are signed sample values. Ties
use the first finite sample in data order. A constant impedance section
uses the centre of the portion within range. Via gaps and masked cells are
excluded. The board probe follows the active path cursor. On an eye the
quantity is bin count. The calculator offers field magnitude or potential.
Spectrum values and CSV use the original data before the log display floor.

The graph menu offers a clean image, a clipboard copy of the current view
with cursors, and CSV of the visible traces at their original sample positions.
The [Help tab](../fysa/viewer/help_tab.py) describes these controls in FYSA.

## Original design study

This is a design proposal against FYSA `10c74ca`. The images use FYSA
simulations of synthetic boards and a pre-layout test circuit. They show the
graph area in isolation. The selector across the top lets reviewers explore
the examples. The application would keep its current tabs, tables, splitters
and solver inputs.

## Three ways to inspect a result

### Workbench

![Workbench with CLK impedance, TDR, two vias, a route-width strip and the probe at 22 mm](graph-redesign/workbench.png)

At **22 mm**, the top trace is **0.105 mm** wide. Its calculated Z₀ is
**63.36 Ω**, or **8.36 Ω above** the upper edge of this example's 45–55 Ω
window. The nearest TDR sample reads **63.78 Ω**. The distinction matters
because the finite edge blurs a step and losses affect the TDR reading.

The width strip follows the path. The marker identifies the section, layer
and width while leaving the plot clear. Select **3 sections outside target**
to move through the affected copper. Check only eligible sections against
the existing net target. Skip via barrels and show no count if the target is
missing or belongs to a different mode. This is a navigation aid. The
existing checks remain responsible for the net verdict.

[Light theme](graph-redesign/workbench-light.png) ·
[Current FYSA plot of this same route](graph-redesign/current.png)

### Inspector

![A and B readouts alongside the plot, with jumps to the highest and lowest section impedances and vias](graph-redesign/inspector.png)

Use **A/B** to keep one point fixed and measure at a second. Show signed
B − A values and units for each visible trace. A marker can jump to a via,
a section extremum, a spectral peak or Nyquist. Keep coordinates stable when
zooming. On a narrow panel, open these details on demand. A permanent side
panel takes too much space from the graph.

### Split traces

![Time-aligned plots of noise at the victim pin and receiver with one shared cursor](graph-redesign/split-traces.png)

The largest absolute excursions are **84.21 mV** at the victim pin and
**1.19 mV** at the receiver. The receiver almost disappears on a common
scale. Give each trace its own labelled vertical range while sharing time,
zoom and cursor position. Offer **Overlay** for direct amplitude comparison.
Use the same vertical scale when comparing like quantities such as before
and after termination, unless the user explicitly changes it.

## What changes in each view

All eleven interactive plots use [PlotCanvas](../fysa/viewer/plotting.py).
At the time of the study each got a full Matplotlib toolbar and built its own axes,
labels and legends. The legend sits on the data. In pre-layout it disappears
above 16 lines, including threshold lines. The report has a different cutoff.

| Area | Existing view | Proposed treatment |
| --- | --- | --- |
| [Impedance](../fysa/viewer/impedance_tab.py) | Along the path | Preserve section gaps, Z₀ or Zdiff, edge time, vias and the board probe. Add the aligned width strip and target navigation. |
| Impedance | [Calculator](../fysa/viewer/field_plot.py) | Equal physical scales, log field strength with numeric endpoints, independently switchable field lines and equipotentials. Probe position, potential and field in the mesh. |
| [Noise](../fysa/viewer/sim_tabs.py) | Waveform | Start with synchronised lanes for the victim and receiver. Keep the common time axis and show units on each lane. |
| Noise | Spectrum | Discrete harmonic stems on a logarithmic amplitude scale. Snap to real bins. Identify DC exclusion and the visible floor. Offer a full-range view. |
| Noise | What-if | Keep base and proposed receiver waveforms on a common scale. Compare the same time and distinguish peak change from instantaneous change. |
| SI | Waveform | Match each receiver's colour across the original and terminated runs. Use a dashed termination trace and show the resistor value, overshoot and clamp setting. |
| SI | Eye | Use the clock-rate eye, labelled density scale, voltage, UI and measured opening. Keep the existing unavailable-eye explanation. |
| All pairs | Eye | Retain pair polarity, bit rate and the existing distinction between eye measurements, worst-case estimates and interface checks. |
| All pairs | S-parameters | Mark Nyquist. Distinguish S21/S11 from Sdd21/Sdd11/Scd21. Keep signed dB and separate insertion loss as a positive quantity. |
| [Pre-layout](../fysa/viewer/prelayout/results.py) | Waveforms | Preserve case highlighting, probe selection, pair legs, Vdiff, Vcm and thresholds. Use a searchable trace list for large sweeps so every curve stays identifiable. |
| Pre-layout | Eye | Keep receiver and case selectors. Use the receiver's thresholds and the run's eye metrics. Display density counts independently of the colour ramp. |

Keep Signal Integrity and All pairs able to show both existing plots together. Each should
also expand independently. Link cursors only between compatible axes.
Frequency in GHz and time in UI have no shared cursor coordinate.

### Field and density plots

![Odd-mode microstrip field with field lines, copper boundaries and a logarithmic scale](graph-redesign/calculator.png)

The field view uses FYSA's solved mesh and streamlines. Preserve the
geometry when resizing. Keep the scale endpoints visible when changing
between odd and even drive. For quantitative comparisons, offer a common
locked colour range. Never report a field value from a masked copper pixel.

![Simulated pre-layout eye with the configured high and low receiver thresholds](graph-redesign/pre-layout-eye.png)

The 25 Ω example uses 0.8 V and 2.0 V receiver thresholds. The receiver
metrics give a width of **0.537 UI**. Measuring the same waveform at the
automatic mid-level gives **0.841 UI**. Use the result from the selected
simulation. Treat drawing the eye and measuring it as separate operations.

## Interaction to keep consistent

- Move to inspect, click to pin, and use arrow keys to step through samples.
  Keep units and values outside the data. Show a gap as unavailable.
- Select a trace name to hide it. Leave a visible way to restore it. Pair
  colour with dashes, marker shapes or lane labels. Use tabular numerals and
  distinct light and dark palettes.
- Put zoom, fit, pan, history and export together. Keep figure settings and
  other infrequent actions in a menu. Retain wheel focus behaviour so a user
  scrolling the page does not accidentally change a measurement.
- Keep the current board link through `probe_at` and `PathProfile.point_at`.
  Clear a transient board marker on leave. Clear a pin when its dataset
  changes. Never carry a cursor to an unrelated net.
- Export a clean plot or a plot with selected markers. Include units, trace
  identities, input assumptions and a print palette. Data export should use
  the original samples even when rendering a reduced point set.

## Renderer decision

Keep the current Qt canvas for the pilot. Replace the visible toolbar and
move labels, trace controls and readings into Qt. Reuse the navigation stack
and export actions. Keep numerical arrays, trace identity, units, references
and measurement rules independent of how the chart is drawn.

On this Windows machine, I timed the real FYSA path figure in Qt offscreen
mode with Matplotlib 3.10.9. The widget was 940 × 375 pixels, with a 940 × 330
canvas, seven trace sections, two vias and 352 visible TDR samples. Both
timed paths moved one cursor and one dot through the same sample indices.
Each had three warm-ups followed by 100 updates including Qt event processing.

| Rendering experiment | Median | 95th percentile |
| --- | ---: | ---: |
| Full canvas draw per move | 57.10 ms | 106.53 ms |
| Restore cached axes and redraw the two markers | 0.64 ms | 1.10 ms |

This component test measures the incremental cost of adding graph cursors.
It excludes the board redraw, live input, data search and display compositor.
The current path hover already sends a board probe without rebuilding the
chart. Validate the complete interaction in a visible FYSA window before
setting a performance target.

- [Matplotlib's blitting guide](https://matplotlib.org/stable/users/explain/animations/blitting.html)
  describes how to cache static artists. Invalidate on resize, DPI, theme,
  limits, trace or dataset changes. Fall back to a scheduled canvas draw if
  the backend cannot blit.
- If large sweeps still lag, benchmark [PyQtGraph's clipping and peak
  downsampling](https://pyqtgraph.readthedocs.io/en/latest/api_reference/graphicsItems/plotdataitem.html)
  against the same data and input sequence. Evaluate it for dense traces
  first. Retain the specialised field and report paths.
- [Qt's 6.10 release notes](https://doc.qt.io/qt-6/whatsnew610.html) mark
  Qt Charts as deprecated and point to Qt Graphs. A new renderer would need
  to justify its own field, eye and print support before a full migration.

### Interaction references

| Reference | What fits FYSA |
| --- | --- |
| [TekScope waveform views](https://download.tek.com/manual/TekScope-Help-EN-US-077-1699-06_077169906.pdf#page=42) | Stack traces with different amplitude ranges and switch to overlay for comparisons. |
| [Keysight VNA markers](https://helpfiles.keysight.com/csg/pxivna/S4_Collect/Markers.htm) | Use discrete sample markers, reference differences and jumps to features. |
| [KiCad simulator results](https://docs.kicad.org/9.0/en/eeschema/eeschema.html#_viewing_simulation_results) | Keep selected signals and cursor coordinates beside the plot when a user needs detail. |

## Original delivery sequence

1. **Along the path and Noise waveform.** Build a shared Qt header,
   trace controls, A/B cursors and readout. Prove path-to-board highlighting,
   unequal vertical scales, zoom history and responsiveness. Review these
   two screens before converting the rest.
2. **Other line plots.** Migrate Spectrum, SI Lab, Signal Integrity, S-parameters and
   pre-layout sweeps. Test signed dB, discrete bins, thresholds, unequal
   sampling, hidden traces, multiple probes, and sweeps above 16 traces.
3. **Field and eye plots.** Share the frame and controls. Keep the existing
   solver and eye folding. Verify physical aspect ratio, masked copper,
   voltage limits, density bins, closed eyes and unavailable results.
4. **Exports and release checks.** Apply the print style to the separate
   [pre-layout report](../fysa/prelayout/report.py) waveform and eye figures
   and [command-line plot](../fysa/prelayout/cli.py). Check PDF, HTML,
   saved images, light and dark themes, and 100%, 150% and 200% display
   scaling. Check pan, fit, undo, keyboard movement and resized splitters.

## Example provenance and limits

The synthetic CLK route uses the four-layer stack from
[the coupling tests](../tests/test_coupling.py) and
[FYSA's path solver](../fysa/sim/tdr.py). The top route has widths 0.160,
0.105 and 0.170 mm over the first 43 mm. It changes to L2 for 15 mm at
0.100 mm width, then returns to the top for 16, 17 and 9 mm at widths
0.245, 0.150 and 0.170 mm. Both vertical transitions are included in the
100.27 mm path. The example uses a 40 ps edge and a 50 Ω ±10% target.

Noise uses [the synthetic AIN circuit](../tests/test_sim_noise.py).
SI uses [the 150 mm bus fixture](../tests/test_sim_si.py) with a 15 Ω driver
at 50 MHz. All pairs uses [the differential pair](../tests/test_sim_channel.py)
at 5 Gb/s with a 42 ps edge. The pre-layout examples use
[the test link](../tests/test_prelayout.py) with a 110 mm, 50 Ω line, a 3 pF
load, a 900 Mb/s pattern and a driver sweep from 15 to 55 Ω.

The original interactive concepts used precomputed samples, a subset of
the sweep and a quantised field grid. The application uses live solver results.
