# Transient Simulator

Open **Simulate → Transient Simulator** (`Ctrl+Shift+T`) in Board or SI Lab.
The simulator works on a copy. You can experiment without changing the board.

## Compare zero and one return via

These examples use the same four-layer board, stackup, signal via and pulse.
The two reference planes both carry the name GND. Only the second design
connects them with a buried L2 to L3 via, 1.2 mm from the signal via and
offset perpendicular to the tracks.

| Example | Board mode | SI Lab |
| --- | --- | --- |
| Via transition without a return via | [KiCad board](../ExampleDesigns/Via_Transition/Via_Transition.kicad_pcb) | [Circuit](../ExampleDesigns/Via_Transition/Via_Transition.whatif) |
| Via transition with one return via | [KiCad board](../ExampleDesigns/Via_Transition_One_Return/Via_Transition_One_Return.kicad_pcb) | [Circuit](../ExampleDesigns/Via_Transition_One_Return/Via_Transition_One_Return.whatif) |

Choose **As drawn** to run either example on its own. To compare both in
one window, start with **Via transition with one return via**. For the
same comparison without opening a design, press **Ctrl+Shift+T**, choose
**Demo • one return via** in **Circuit** and continue from the solver
selection in step 2.

1. In **Board** choose **Try an example board…**, open the example and select
   `VIA_TEST`. In **SI Lab** choose **Try an SI Lab example…**, open the
   matching circuit and select `V1`.
2. Press **Ctrl+Shift+T**. Leave the selected route or circuit in **Circuit**.
   Select **3D fields • built-in**. On **Via** set **Stitching** to **None**
   and click **Run transient**.
3. In **Field view** choose **Jsurf + E field** and **L2 inner**. Tick
   **Pin A**, change **Stitching** to **As drawn** and run again. This
   restores the example's exact via position. The **1 via** preset places a
   via along the positive X axis instead.
4. Pause and drag the time cursor. Around **195 ps**, look at the sheet
   current around the hole in the upper plane. Around **350 ps**, compare
   the electric field at the edges. Raise **Z scale** to spread the layers
   apart and use **Shift + drag** to orbit.

![SI Lab at 350 ps. A has no return via. B has one green return via. The two legends have the same limits in both panels.](transient-return-via.png)

**Jsurf** is the sheet current magnitude in A/m on the selected copper face.
FYSA uses the tangential magnetic field next to that face. **E field** is
the electric field magnitude in V/m at the outermost sampled cells between
the two planes. Orbit to see the other edges. Use **E + surface current**
for current direction and the field inside the gap.

**Jsurf max** and **E max** set independent display limits. Enter **59 A/m**
and **500 V/m** to use the ranges in the reference video, or enter zero in
either box for **Auto**. Values above a limit share the top colour.
**Pin A** links both scales across runs. The colour ranges do not change
the solver results.

For the default 1 ns record on the standard mesh, the peak absolute voltage
between the planes at P1 falls from 146.9 to 72.1 mV in SI Lab and from
147.0 to 72.3 mV in Board mode. The imported copper gives a slightly smaller
plane outline. These are maxima over the full run. The cursor gives the
instantaneous voltage. The local connection lets return current change
planes beside the signal via, reducing the disturbance across the plane pair.

## Compare the built-in demo with four return vias

1. Set **Circuit** to **Demo • no return via** and **Solver** to
   **3D fields • built-in**, then click **Run transient**. No external solver
   is required.
2. Select **E + surface current** and **L2 inner**. Colour shows the magnitude
   of the electric field halfway between the reference planes. Arrows show the
   direction of sheet current on the chosen face where it exceeds the display
   threshold. Watch the disturbance spread away from the via and reflect
   from the edges. The mouse moves the view as it does the 3D board: drag to
   pan, Shift + drag to orbit and scroll to zoom. Pause to step a frame.
3. Check **Pin A**. On the **Via** tab set **Stitching** to **4 vias** and
   leave the radius at 1.2 mm. Run again. The two views share the time cursor,
   camera and colour scale. Keep the same solver and time settings. When both runs
   have a plane probe, the scope initially isolates their first plane probes.
   Drag the scope cursor to about 265 ps to compare the two return paths.
4. Clear **Pin A** and try **Surface current** on the outer and inner faces.
   Use **Electric field** with **XY + XZ** to follow the incident and transmitted
   pulses. **Slice** moves a section. The vertical cut in the combined XY and XZ
   view runs along the feed. **Z scale** stretches the drawing only.

![The same pulse at 265 ps with no return vias on the left and four on the right](transient-simulator.png)

In both demos, the default probe P1 lies 6 mm to the right of the
signal via at (21, 7.5) mm. These are simulated peak absolute voltages over
the first 1 ns, sampled at every solver step.

| Built-in mesh | No returns | Four returns at 1.2 mm |
| --- | ---: | ---: |
| Standard | 147 mV | 18.6 mV |
| Finer | 145 mV | 18.8 mV |

The examples were inspired by [the via return-path video](https://www.youtube.com/watch?v=2UKfWowTvOs).
FYSA uses an original layout with estimated dimensions. Field amplitudes and
arrival times depend on the geometry, mesh and drive.

The 30 × 15 mm plane pair has 0.38 mm outer traces, 0.2 mm outer dielectrics,
a 1 mm gap between ground planes and a 0.3 mm drilled signal via. The pad and
antipad diameters are 0.6 and 1 mm. In the unstitched example the planes share a net name but have
no conductive connection. The 2 V open-circuit pulse has 40 ps edges, 100 ps
between the starts of the two ramps, a 50 Ω source and a 50 Ω load.

## Choose the model

| Solver | What the result describes |
| --- | --- |
| Circuit | A single time record for the extracted route or current schematic. Use this for waveforms at the driver, receivers and intermediate pins, including circuits with no eligible plane pair. |
| Circuit + plane voltage | Current at the selected via drives the modes of a finite rectangular plane pair with open edges. The animated map is signed plane-to-plane voltage. The Impedance tab shows the response to 1 A at the selected via. Drag its frequency cursor to inspect the spatial response. |
| Compare return paths | An equal-current comparison of the original geometry, zero, one, two and four stitches, custom positions if supplied and a small search over candidate layouts. For different reference nets, compare fitted capacitors, none and an optional added capacitor with ESR and ESL. |
| 3D fields • built-in | A three-dimensional time-domain Maxwell solve on a staggered Yee grid. The model is a finite coupon with one signal via and straight feeds. The solver stores sampled vector fields, port and plane voltages, and branch currents. |
| 3D fields • openEMS coupon | An optional external solve of the finite coupon with a Gaussian drive normalised to 1 V peak. |
| 3D fields • openEMS board cutout | Board only. Uses the original local copper and extended feeds from [Solve in 3D](solver-3d.md). Edits to the coupon do not affect this solve. |

The return-path table lists worst-probe peak and RMS voltage, a resonance
peak and local 50 Ω via S-parameters at the displayed frequency. For a fair
comparison the table holds the driving currents fixed. Double-click a row to
recalculate the circuit with that geometry. Check proposed positions against
copper clearances, drills and other nets before routing.

## Use a real route

In Board select the signals to extract, then choose the via. Extraction looks
for distinct reference planes adjacent to the two trace layers. It retains
a local rectangular approximation of their overlap, up to 16 nearby return
elements and up to eight neighbouring signal vias. Board reference net names
are fixed. A missing or ambiguous plane pair leaves circuit analysis available.

In SI Lab, select a via or choose one in the dialog. A hand-drawn via starts
with estimated outer and inner gaps. Review the dimensions on **Via**. Drag
green posts in the geometry preview or enter local X,Y positions in mm.
**Apply via to SI Lab** writes the edited geometry into the schematic and
can be undone. Save the schematic to retain the change.

**Use finite via in circuit** substitutes a short single-ended barrel with
pad capacitance, outer posts and a loaded plane pair. It requires a via
without integral stubs. With this option off, the plane map uses current
from the original circuit model. A floating plane pair has no DC return.
A long step can charge the planes.

**Probe neighbouring vias** measures unloaded local plane noise. To see
voltage at a quiet receiver include its route and termination in the circuit.
Enable **Include other vias on this plane pair** to include up to 16 tagged
single-ended vias sharing the physical planes. With the finite model on, the
solver includes mutual loading and uses the selected via's return network
and spreading radius. Otherwise it sums independently solved via currents.

## Sources and probes

- Choose a pulse, step, clock, sine, PRBS or bit pattern. Use **Circuit
  stimulus** to retain the schematic drive settings. Choose a driver under
  **Apply to** to override that driver alone. IBIS drivers follow logic
  transitions through their own switching curves. Single-shot runs omit
  IBIS-AMI equalisers.
- Import time and voltage columns with headers such as `Time [ns],V [mV]`
  or one explicit SPICE waveform such as `PWL(0 0 50p 0 100p 2 200p 0)`.
  Expressions use seconds, volts and Hz, for example
  `hi*exp(-((t-150e-12)/40e-12)**2)`.
- Double-click a horizontal field view to add a plane probe. Click a probe to
  select it and press Delete to remove it. Before a run, drag it to move it.
  The **Probes** tab lists the positions, where you can type exact values.
  Probes are numbered from the top of the list, so removing one renumbers
  those below it. Changing inputs clears the active result. **Pin A** retains a reference. Use identical probe
  coordinates for quantitative comparisons. Toggle traces in the scope,
  switch between voltage and current, zoom with the wheel or export CSV.
- **Measurements & model** reports assumptions, limits and available receiver
  measurements. Timing, overshoot and eye height require suitable levels and
  enough recorded data. Eye height covers only the simulated bits.

## Interpreting 3D fields

**Arrows** sets how long the current and power flow arrows are. **Uniform**
shows direction alone. **Proportional** follows the magnitude, relative to its
peak over the run. **Square root** brings out the weaker arrows. **Gain**
lengthens both. Arrows near the peak are drawn at one longest size.

The view draws the coupon as it is solved: flat traces, pads and planes with
no copper thickness, and round vias.

The built-in mesh is fine at the edges of the traces and round the signal via,
and coarse over the rest of the planes. Trace width, pad, antipad, drill and
layer heights all count, including steps much smaller than a cell:

- Mesh lines sit a third of a cell inside each trace edge and two thirds
  outside, moved in by a small fixed share of the cell height that was set
  against the closed form below.
- Edges and faces that a pad or antipad partly covers keep the open part of
  their length and area.
- The cells against each via barrel are scaled so that its capacitance and
  inductance are those of its real radius. This holds for return vias too.
  The coupon has one drill size for the signal and return vias.

With 0.2 mm outer dielectrics and a Dk of 4.2, these are the impedances the feed
shows the pulse before it reaches the via, against the closed form of
Hammerstad and Jensen for a trace with no thickness:

| Trace width | Standard | Finer | Closed form |
| --- | ---: | ---: | ---: |
| 0.15 mm | 79.8 Ω | 81.1 Ω | 82.7 Ω |
| 0.2 mm | 71.4 Ω | 72.1 Ω | 72.5 Ω |
| 0.38 mm | 51.3 Ω | 51.5 Ω | 51.3 Ω |
| 0.5 mm | 43.2 Ω | 43.3 Ω | 43.2 Ω |
| 0.59 mm | 38.7 Ω | 38.8 Ω | 38.7 Ω |
| 0.8 mm | 31.2 Ω | 31.3 Ω | 31.2 Ω |

Real copper has thickness, which lowers the impedance a little. Use FYSA's
trace impedance tools to choose a width.

openEMS is an independent check of the via. This is the peak voltage between the
planes 3.5 mm from the via of an 18 × 9 mm coupon, for a Gaussian pulse with a
20 ps rise and 1 V peak at the source (openEMS 0.0.36, its finer mesh setting):

| Coupon | Standard | Finer | openEMS |
| --- | ---: | ---: | ---: |
| No returns, 0.2 mm trace, 1.2 mm antipad | 137 mV | 132 mV | 139 mV |
| No returns, 0.38 mm trace, 1.2 mm antipad | 170 mV | 170 mV | 158 mV |
| No returns, 0.59 mm trace, 1.2 mm antipad | 206 mV | 207 mV | 200 mV |
| Four returns at 1.2 mm, 0.2 mm drills | 42.7 mV | 41.5 mV | 40.6 mV |
| Four returns at 1.2 mm, 0.3 mm drills | 33.4 mV | 32.7 mV | 32.2 mV |
| Four returns at 1.2 mm, 0.5 mm drills | 13.9 mV | 16.4 mV | 17.9 mV |

The built-in solver uses perfect conductors, a uniform dielectric with loss
approximated at 5 GHz and a graded absorbing region outside the board. Its
internal time step follows the mesh. The input sampling interval controls
the source waveform. The scope and CSV keep every solver step even when memory
limits reduce the number of animation frames. Each recorded frame collocates E and H at cell centres
and the same half time step. Sheet current uses the adjacent tangential H
field. Displacement current uses differences between saved E frames and power
flow uses E × H. Shorten the record to resolve fast changes in these displays.

**Replay loaded TX from circuit** takes the loaded single-ended transmitter
waveform as an incident wave from a matched 50 Ω source. This is one-way
replay. The calculated 3D reflection cannot change the driver's state.

Compare coarse and fine meshes at the same physical probes before drawing
conclusions about amplitude. Thin gaps, antipads and concentrated currents
are sensitive to grid alignment. The tests check causality, port voltage and
current balance, reciprocity, passivity, field sampling and the reduction in
plane noise with nearby return vias. The example has no measured calibration.
Use the local models for engineering comparisons and check critical results
against measurements or a converged model of the actual geometry.
