# Comparing two versions of a link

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

Select a component to edit a numeric parameter above the canvas. Press
**Enter** to apply a value with units. For a line, drag the length slider
and release to apply one edit. Double-click for the full **Inspector**.
Use **Sweeps** for parameters already controlled by a sweep.

Use **Edit → Re-layout Schematic** to arrange an existing bus into a trunk
and a row of drops. Opening a saved design preserves the positions already
in the file. **Home** fits the drawing. Zoom or pan to keep a manual view.

![Draft with the S2 length control selected](whatif-workspace/draft.png)

## Probe

Select a wire to see the signal on it, or a receiver to see its traces.
Click a receiver row to locate the matching symbol. Click empty canvas
to restore the checked traces, or turn off **Follow selection** to choose
them manually.

The badge under each receiver shows its smaller high or low margin. A
negative margin fails. For a sweep or multiple corners, use the run
selector to choose the case shown on the drawing. The toolbar reports
failures across all runs. The **Table** includes separate AMI results.

![Three receivers and the driving signal in Probe](whatif-workspace/probe.png)

## Compare

1. Select **Compare** after the original bus has run. This pins A.
2. Select **S2**, change **Length** from **8 mm** to **300 mm** and press
   **Enter**. Wait for Live or press **F5** to obtain B.
3. Select **U2** in the receiver list. Its low margin drops from about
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
simulation. The plot toolbar's **A/B** button still controls the two time
cursors independently.
