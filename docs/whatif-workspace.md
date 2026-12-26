# From schematic pins to waveforms

Run `python FYSA.py gui --whatif multidrop` or double-click `FYSA-WhatIf.cmd`
in a Windows checkout. This opens an unsaved copy of the three-drop bus.
With Live enabled, the first simulation opens Probe. If automatic runs are
off, press **F5**.

## Draft

Choose **Draft** to expand the drawing. Open **Blocks** to add components.
Drop a resistor, capacitor, inductor or transmission line onto a highlighted
single-ended wire to split that connection. When the target is ambiguous,
on a differential pair or on one leg of a pair, the new block is placed
without making connections. **Ctrl+Z** undoes an insertion and any movement
needed to make space.

Select a component to edit its values above the canvas. For T3 you can
adjust length, characteristic impedance and effective dielectric constant.
Type a value with units and press **Enter**, drag a number horizontally
or turn the wheel over a focused field. **Shift** gives finer steps.
**Esc** cancels an edit. Releasing a drag applies one undoable change.
Double-click a symbol to open **Inspector > Properties**. Use **Sweeps**
for values already controlled by a sweep.

The canvas controls in the bottom right group zoom, percentage, **Fit**,
**Pan** and **Display**. The pin name setting is saved separately for each mode.

| Pin names | When labels appear | Default for |
| --- | --- | --- |
| Off (hover only) | When you point to a pin or its trace | |
| Selected | On selected components, probed pins and hover | Draft |
| All | Across the schematic | Probe and Compare |

**Display** also controls component values, propagation delays, receiver
margins, the grid, junction dots and signal direction. Direction arrows
are inferred from the connections. They do not represent instantaneous
current or reflections.

Use **Edit → Re-layout Schematic** to arrange an existing bus into a trunk
and a row of drops. Opening a saved design preserves the positions already
in the file. **Home** fits the drawing. Zoom or pan to keep a manual view.

![Draft with the S2 length control selected](whatif-workspace/draft.png)

## Probe

1. Select **T3**. The coloured `a` and `b` labels at its ends match
   `T3.a` and `T3.b` in the legend and the **Measurements** columns.
2. Hover over a pin, signal row, legend entry or waveform to locate its
   counterpart. Click a pin or its name to isolate it. **Shift-click**
   another pin to add or remove it. Dragging between pins still wires them.
3. Double-click a legend entry to see only that trace. Double-click it
   again to restore the previous set. Use **Cursors** for time and voltage
   differences, or **Plot settings** for the plot controls.
4. Search **Signals** by component or pin. Click the pin icon or press
   **P** on a signal to keep it plotted while changing selection. Click
   empty canvas to restore manual checks. Disable **Follow selection** to
   work from your own list. The menu beside **Signals** can collapse the
   browser after a selection or unpin all signals.

**Measurements** reports the minimum and maximum of each waveform.
Rise time (20–80%) and overshoot use receiver levels when available.
For other pins FYSA estimates the low and high plateaus from the waveform.
Differential values use Vp minus Vn.

**Model delay** is the line model’s one-way propagation time. **50% crossing**
is the median time between rising midpoint crossings at `a` and `b` near
that model delay. Reflections and different edge shapes can shift the
crossings. A dash means there was no usable measurement.

Open **Inspector > Receivers** for a summary. Click a row to locate its symbol.
The badge under each receiver shows its smaller high or low margin. A
negative margin fails. For a sweep or multiple corners, use the run
selector to choose the case shown on the drawing. The toolbar reports
failures across all runs. The **Table** includes separate AMI results.

![T3 with matching pin labels, waveform traces and measurement columns](whatif-workspace/probe.png)

## Compare

1. Select **Compare** after the original bus has run. This pins A.
2. Select **S2**, change **Length** from **8 mm** to **300 mm** and press
   **Enter**. Wait for Live or press **F5** to obtain B.
3. Open **Receivers** and select **U2**. Its low margin drops from about
   +281 mV to −36 mV, even though the receiver on the edited stub, U3,
   still passes. The dashed line shows A. The solid line shows B.
4. Press **Ctrl+Z** to restore 8 mm. The differences return to zero after
   the next run. **Replace A** pins the current results as a new reference.
   **Clear A** releases the reference and returns to Probe.

![U2 failure with both voltage traces and margin differences](whatif-workspace/compare.png)

A comparison matches the corner, exact sweep values and measured probe.
Missing matches have no A trace or numeric difference. The reference lives
in the current window and is cleared when a new topology opens.
Saving a topology and exporting a report or CSV do not include the pinned
simulation. **Cursors** controls the two time cursors independently.
