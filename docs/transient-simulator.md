# Transient Simulator

Open **Simulate → Transient Simulator** (`Ctrl+Shift+T`) in Board or SI Lab.
The simulator works on a copy. You can experiment without changing the board.

## Follow a pulse through a via

1. Set **Circuit** to **Demo • four-layer via** and **Solver** to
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
   camera and colour scale. Keep the same solver and time grid. When both runs
   have a plane probe, the scope initially isolates their first plane probes.
   Drag the scope cursor to about 310 ps to compare the two return paths.
4. Clear **Pin A** and try **Surface current** on the outer and inner faces.
   Use **Electric field** with **XY + XZ** to follow the incident and transmitted
   pulses. **Slice** moves a section. The vertical cut in the combined XY and XZ
   view runs along the feed. **Z scale** stretches the drawing only.

![The same pulse at 309 ps with no return vias on the left and four on the right](transient-simulator.png)

In the built-in demo, the default probe P1 lies 6 mm to the right of the
signal via at (21, 7.5) mm. These are simulated peak absolute voltages over
the first 1 ns, sampled at every solver step. The grid changes the absolute
peaks. Both meshes show the same reduction in plane noise with local returns.

| Built-in mesh | No returns | Four returns at 1.2 mm |
| --- | ---: | ---: |
| Standard | 120 mV | 21.0 mV |
| Finer | 98.4 mV | 20.3 mV |

The example recreates the experiment in [the via return-path video](https://www.youtube.com/watch?v=2UKfWowTvOs).
It uses an original layout and estimated dimensions. The KiCad board and
[SI Lab circuit](../ExampleDesigns/Via_Transition/Via_Transition.whatif) are
available separately in Examples as **Via transition** and **Via transition
circuit**. On the board, select `VIA_TEST`. The built-in demo is also available
with no board open.

The 30 × 15 mm plane pair has 0.38 mm outer traces, 0.2 mm outer dielectrics,
a 1 mm gap between ground planes and a 0.3 mm drilled signal via. The pad and
antipad diameters are 0.6 and 1 mm. The initial planes share a net name but have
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
no copper thickness, and round vias. The built-in solver puts this copper on a
square mesh, so a feature narrower than a cell acts as one line of the mesh. A
standard cell is the smallest of the drill, the trace width and a third of the
antipad, 0.3 mm in the demo, and a finer cell is two thirds of that. In the
demo the trace and the signal via are each one mesh line wide on both meshes.
Trace widths from 0.38 to 0.59 mm then give identical results on the standard
mesh. Every return via is one line whatever its drill. Do not use this solver
to compare trace widths or trace impedance.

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
