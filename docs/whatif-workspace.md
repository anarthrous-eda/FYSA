# From schematic pins to waveforms

Run `python FYSA.py gui --silab multidrop` or double-click `FYSA-SILab.cmd`
in a Windows checkout. This opens an unsaved copy of the three-drop bus.
The first simulation opens Probe. The **Run** button at the top right
of the tab row switches to **Stop** during a simulation. **Esc** also
stops the run.

Clear **Auto-run** beside **Engine** to edit the design or change corners
without starting a simulation. **Manual (linearised)** uses the same solver
as **Live (linearised)**. Press **Run** or **F5** when ready. The preference
is saved on this computer. **Accurate** always runs on demand.

The **Schematic**, **Messages**, **Settings** and **Help** tabs stay in
place when you switch modes. On the schematic, the top-centre buttons
open the block palette and switch between Draft, Probe and Compare.
They stay centred as you open the side panels or pan the canvas.

In the **Inspector**, choose **Properties**, **Measurements** or **Receivers**.
The tab stays selected as you click components, wires or pins, clear the
selection or switch modes. Double-clicking a symbol opens its **Properties**.

## Working from a board

Open **Demo Board** in Board mode and select **SPI_CS**. Ctrl-click **SPI_MISO**
to include that specific neighbour. Alternatively select just **SPI_CS** and
ask for the three strongest aggressors. Choose **Signals > Open in
SI Lab** (Ctrl+Shift+W). The same command is on the board's right-click
menu, the Signals list, the table on **Simulation > Signals** and Trace Properties.

![SPI_CS and SPI_MISO on the demo board, with two coupled sections and two vias](whatif-workspace/spi-cs.png)

To open a whole bus with a signal it disturbs, select them all in the table on
**Simulation > Signals** or Ctrl-click or drag a box over their traces on the board. You can also start
from one signal, type part of the bus name under **Find other signals** and
press **Tick all found**. On **Demo Board**, try **SPI_SCK**, **SPI_MOSI**,
**SPI_MISO**, **SPI_CS** and **AIN**.

- Lines that run side by side share one coupled section, each coupled to all
  the others in reach. The main signal makes no difference to the coupling.
- **Coupled together** in the review lists which nets are coupled and for how
  many millimetres. A signal with no neighbour in the selection is named.
- The driver of a signal tagged as a victim is held low, so its receiver shows
  the noise. Change **Data** on that driver to send a pattern, or choose
  the victim as the **Main signal**.
- A coupled section has up to eight lines. Where more run together, FYSA keeps
  the strongest coupling and lists what it left out.

To investigate one stretch of copper, Shift-click a track or arc. Shift-click
more to add or remove them. Ctrl+Shift-click the last track to pick a connected
run. Choose the scope that fits the question.

| Scope | What you can investigate |
|---|---|
| Whole circuit | The default keeps drivers, loads, series parts, branches and stubs. Picked tracks stay separately editable, marked with amber corners. A via, tap or change in coupling can split one track into several blocks. |
| Picked segments only | A continuous section with adjustable ideal source and load. Set the load to zero for high impedance. The rest of the circuit is omitted. |
| Between two pins | The shortest route between the two selected pins, with attached active pin models where available. Branches and shunts outside the route are omitted. |

Use **Keep every track and arc separate** to edit the entire route piece by piece.
**Model surface pads** includes changes of width under surface pads. The whole
circuit also includes the extra pad copper as open stubs. Board mode models
pads by default, so tick it to compare the two (see
[Board mode against SI Lab](validation.md#board-mode-against-si-lab-teststest_board_vs_silabpy)). Double-click a **Via**
to edit its barrel, antipad and stub lengths.
In the whole circuit, choose a main signal and check any additional signals.
Recognised pairs can bring both legs across series components. Coupled runs
appear together on the schematic. Other drivers use independent patterns.

Choose **Review circuit** to see exactly which endpoints and passive parts came
through. Read the assumptions and fix any wrong pin roles or missing models in
Board before extraction. Pull-ups use the voltage in the rail name. For rails
such as VCC, FYSA flags the assumed signal swing. Check the supply driver's
high level in SI Lab before relying on the results.
**Open in SI Lab** opens a separate copy. The PCB
stays unchanged. **Messages** keeps the extraction notes.

The board's net names stay on the schematic: above each driver and receiver,
and along the wires between coupled sections. The **Signals** browser, the plot
legends, the results table, **Inspector > Receivers** and the reports show them
too. Type a net name in the browser's search to find its pins. Switch the names
on the drawing off under **Display > Board net names**. A name is that of the
copper, so it changes across a series part, such as **SPI_SCK_R** to
**SPI_SCK**. Drawings saved earlier keep their layout. Choose **Edit →
Re-layout Schematic** to line their coupled sections up.

1. Click an extracted block to highlight its original copper on an open board.
   Click a P or N pin or a coupled-line pin to highlight just that conductor.
   Right-click **Show on Board** to bring the board forward and zoom in.
   Click copper or a pad on the board to select matching schematic blocks.
   Reopening a saved extraction links it again when the same routing is open.
2. Double-click a line. Change its length directly, or choose **Edit board
   geometry** for a field solve with editable dimensions. Extracted electrical
   values remain the starting point. For a coupled section, the Inspector
   lists the board net for each line and marks your picks. Hover over a wire
   or pin to see its original net. Some coupled cross-sections require
   matrix values and cannot be edited as side-by-side traces.
3. Try a shorter section or different termination and choose **Compare**.
   **Simulate > Compare with Original Board** restores the extracted circuit as
   A after replacing or clearing a comparison. FYSA saves the original circuit
   with the edited copy and reruns it when needed. Each sweep point in B is
   compared with this fixed board reference at the same corner. Keep the referenced IBIS
   and model files available. Simulation results are not embedded.

## Draft

Choose **Draft** to expand the drawing. Open **Blocks** to add components.
Drop a resistor, capacitor, inductor, transmission line or via onto a highlighted
wire to insert it in series. Only the highlighted conductor changes. At
an ambiguous crossing, FYSA places the block without connecting it.
**Ctrl+Z** undoes the insertion and any movement needed to make space.

Select a component to edit its values above the canvas. For T3 you can
adjust length, characteristic impedance and effective dielectric constant.
Type a value with units and press **Enter**, drag a number horizontally
or turn the wheel over a focused field. **Shift** gives finer steps.
**Esc** cancels an edit. Releasing a drag applies one undoable change.
Use **Sweeps** for values already controlled by a sweep.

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

### Route a differential link

Add an ordinary **Driver**, **Transmission line** and **Receiver** from
**Blocks**, then tick **Differential** at the top of each one's **Properties**,
or right-click the block and choose **Differential**. A **Via** has the same option.
The upper pin is P (+) and the lower pin is N (−). The polarity marks
remain visible with pin names off.

Drag between individual pins to wire one leg. **Shift-drag** from P to P
or N to N to connect both legs in one edit. Older files with a single
pair connection open with two selectable wires. Deleting one leaves
the other connected.

![LVDS driver, transmission line and receiver](whatif-workspace/lvds.png)

| Routing choice | How to draw it |
| --- | --- |
| Independent lines | Connect each leg to its own **Transmission line**. Set its length, Z0 and loss separately. |
| One differential section | Use a **Transmission line** with **Differential pair** ticked. Connect P and N at both ends. A simple model uses differential and common-mode impedance. |
| Coupled conductors | Use **Coupled lines**. Connect each leg to a numbered channel and use its matching output, such as a1 to b1. A block supports two to eight channels. |

To insert a line or via into both wires of an existing pair, hold **Shift**
as you drag the block onto either straight-through connection between the same
two differential ports. Without **Shift** it goes into that one leg. A two-channel
coupled section always takes both. Both wires highlight before the drop. The coupled section uses channel 1 for P and channel 2 for N.

Open **LVDS with breakouts** from *File > Open Example* or run
`python FYSA.py gui --silab split`. Change **TX_N** from 8 mm to 16 mm
and leave **TX_P** at 8 mm. Select **RX** and choose **P, N and common mode**
to see how unequal arrival times affect the common-mode voltage.

![Independent breakouts on either side of a differential line](whatif-workspace/split.png)

To model coupling explicitly, replace T1 with **Coupled lines**. Route
P through a1 and b1, and N through a2 and b2. The diagonal dashes between
channels indicate coupling. The two conductors stay electrically separate.

![The same breakouts with a two-channel coupled line](whatif-workspace/coupled.png)

## Probe

1. Open **Measurements** and select **T3**. The coloured `a` and `b` labels at its ends match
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
Select a differential block to see Vp minus Vn. Click a terminal to see
its voltage to ground, for example `RX.in.p`. Shift-click `RX.in.n` to add
the other leg. To measure propagation delay, select matching ends of the
same conductor, such as `T1.a.p` and `T1.b.p`.

**Model delay** is the line model’s one-way propagation time. **50% crossing**
is the median time between rising midpoint crossings at `a` and `b` near
that model delay. Reflections and different edge shapes can shift the
crossings. A dash means there was no usable measurement.

Open **Inspector > Receivers** for a summary. Click a row to locate its symbol.
The badge under each receiver shows its smaller high or low margin. A
negative margin fails. For a sweep or multiple corners, use the run
selector to choose the case shown on the drawing. **Measurements** and
**Receivers** show values for that run only and name it above the values,
for example *Run 1 of 3: Typical, T1.length_mm=10*. The toolbar reports
failures across all runs. Click **Table** in that message to open the
results table. The **Table** includes separate AMI results.

![T3 with matching pin labels, waveform traces and measurement columns](whatif-workspace/probe.png)

### Choose which runs to plot

After a sweep, click **3 runs** beside the plot title and tick the runs you
want to see. The list stays open while you tick. Click elsewhere to close it.
**All runs** shows or hides every run. Your choice applies to the waveforms,
not to the **Eye** or **Table** tabs. FYSA remembers it when you run the same
sweep again.

### Zoom and read a waveform

Hold **Ctrl** and drag a rectangle with the left mouse button. The selected
time and voltage ranges fill the plot. Release the mouse to return to the
cursor tool. For repeated zooms, choose **Box zoom** next to **Fit graph** or
press **Z** with the plot focused. **Esc** cancels box zoom. **Fit graph**
restores the full view.

![Box zoom on the rising edge with the VIN max line visible](whatif-workspace/box-zoom.png)

Open **Settings > Waveform readout** to choose 2–8 significant figures
(default 4). **Auto** selects V, mV, µV or nV independently for each voltage
and difference. Choose a fixed unit to compare traces in the same units.
Changes apply to pinned readings immediately. FYSA calculates B minus A
before rounding. These settings leave simulation data and CSV values intact.

### Customise a waveform

Every trace starts as a solid line. Each pin, run and pair leg keeps its
assigned colour when you hide other signals, reorder the traces or rerun
the model. Hover highlights the legend entry without thickening the line.

Right-click a waveform or its legend
entry to change the colour, pattern and width. To pick a trace that
overlaps another, right-click its plotted pin in **Signals** and choose
the run or leg you want. You can also use **Plot settings > Trace style**.

![T3.b set to long green dashes at 2.50 pt](whatif-workspace/trace-style.png)

**Auto** follows the plot palette or line width. **Reset** restores both
and selects a solid line. Press **OK** to apply changes or **Cancel** to
leave the waveform as it was. Live runs and selection changes keep the
style for the same pin, run, pair leg and comparison side. Styles stay
in this window until you close the design or open another topology.

### Check receiver input voltage

In **Properties**, open a receiver and enter **VIN max**, **VIN min** or
both under **Input voltage limits**. A blank field disables that limit.
Set **Allowed excursion** in ps. Zero flags any excursion. With a positive
allowance, a receiver fails if any single continuous excursion lasts longer
than the allowance. Use the limits and timing applicable to your device.

Red dashed lines show the limits when you plot the receiver’s external input
(`U2.in` in the example). Orange lines mark the logic thresholds. For a
differential input, select **P, N and common mode** to see the limits on the
two individual pin waveforms. The check always uses the voltage of each
external pin relative to ground, including with an IBIS package model.

The example below uses a 15 Ω series resistor and illustrative limits.
The logic margins pass, but the input exceeds 3.6 V for 1,309 ps. The
250 ps allowance causes a **FAIL · VIN** badge. **Receivers** shows the
longest excursion on each side. **Table**, **Messages** and CSV include
the details.

![Receiver properties and red dashed input limits on a simulated step](whatif-workspace/vin-limits.png)

FYSA interpolates crossings between simulated samples. Live joins excursions
across a repeating pattern boundary. Accurate checks the recorded time window.
The result describes the simulated waveform against the limits you enter.
It cannot predict device damage or resolve an excursion missed by the samples.

### Change a differential line to single-ended

**Differential pair** changes only the selected component. In the LVDS
point-to-point example, clearing it on T1 changes the line to **Z0 50 Ω**.
A red wire marks a connection between a single-ended pin and a full pair.
While this blocks a new run, the canvas and **Properties** show the configured
impedance of the simple line. The previous run’s **Zdiff 100 Ω** no longer applies.

To simulate the entire link as single-ended, clear **Differential pair** on
TX and RX too. Independent routes that no longer match the selected
component stay visible in red. Restore differential mode or delete the
affected wires and drag from the pins you want. **Messages** lists the
connections to fix.

![TX and T1 are single-ended while RX is still differential](whatif-workspace/single-ended.png)

### Change layer through a via

Drop a **Via** where the signal changes layer. Tick **Differential pair** for
two barrels with identical geometry, or place a separate via on each
leg to adjust them independently. **Length** is the barrel
between the two layers. **Hole**, **Antipad** and **Dk** set its impedance,
or set **Defined by** to **impedance** and type one. **Stub beyond a** and
**Stub beyond b** are the barrel left over past each layer. For a trace that
goes from layer 1 to layer 3 of a 1.6 mm board, the length is the depth of
layer 3 and stub b is the rest of the 1.6 mm. A back-drilled via has a stub
of 0, or whatever the drill leaves.

Open [differential-vias.whatif](whatif-workspace/differential-vias.whatif)
to try this layout. Each leg has its own 50 Ω breakout at each end. V1 and V2
carry both legs to and from the shared 100 Ω differential line. Change
`TX_N` from 8 mm to 16 mm and compare the arrival times at `RX.in.p` and
`RX.in.n`. With the rest of this example unchanged, the receiver's common-mode
voltage goes from nearly flat to about 122 mV peak to peak.

![Separate breakouts and paired vias on either side of a differential line](whatif-workspace/differential-vias.png)

After a run the Inspector shows the barrel's impedance, the frequency at which
the longer stub resonates (a quarter wave) and the delay. Sweep a stub with
the ⇄ button to compare lengths.

The barrel is a lossless coaxial line, as in board mode. Its pads, the
return current's path between planes and, for a pair, the coupling between
the two barrels are not modelled.

### Read a stackup line

Double-click a transmission line, set **Defined by** to **stackup**
and enter the geometry. After a Live run or **F5**, select the line to see
the computed values for the active sweep point. For a single-ended line,
**Z0** is the characteristic impedance, **C′** is capacitance in pF/mm
and **L′** is inductance in nH/mm. The readout also shows effective Dk,
delay per millimetre and total one-way delay.

![Solved single-ended stackup properties](whatif-workspace/stackup.png)

## Compare

1. Select **Compare** after the original bus has run. This pins A.
2. Select **S2**, change **Length** from **8 mm** to **300 mm** and press
   **Enter**. Wait for Live or press **F5** to obtain B.
3. Open **Receivers** and select **U2**. Its low margin drops from about
   +281 mV to −36 mV, even though the receiver on the edited stub, U3,
   still passes. A is muted and B is drawn at full strength. Both
   traces are solid by default.
4. Press **Ctrl+Z** to restore 8 mm. The differences return to zero after
   the next run. **Replace A** pins the current results as a new reference.
   **Clear A** releases the reference and returns to Probe.

![U2 failure with both voltage traces and margin differences](whatif-workspace/compare.png)

A manually pinned comparison matches the corner, exact sweep values and measured probe.
Missing matches have no A trace or numeric difference. The reference lives
in the current window and is cleared when a new topology opens.
Board extractions also retain their original circuit as described above.
Saving a topology and exporting a report or CSV do not include the pinned
simulation. **Cursors** controls the two time cursors independently.
