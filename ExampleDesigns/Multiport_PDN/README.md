# Shared power in SI Lab

These two lessons use the same 1.8 V supply. First find a voltage dip at a device that draws practically no current. Then change one driver's timing to pass a 25 mV supply limit and check the effect on the receiver eye.

Both circuits include a synthetic power-aware IBIS model and an analytical three-port network. You can run them offline without FYPA, a board layout or a vendor model. Values below are rounded simulation results at the Typical corner.

## 1. Find noise on a quiet port

**Open File → Multiport PDN examples → PDN 1 · Quiet victim.** Select **Accurate**, leave the corner at **Typical**, then press **F5**. Live uses ideal driver supplies.

1. Select **PDN1** in the schematic. The Touchstone file is `shared.s3p`. Select each supply rail and inspect **Shared PDN** and **PDN port**. The three rails represent three locations on one network. The drivers select their rail through **Supply rail**.
2. In **Results → PDN**, choose **Supply voltage**. The first edge occurs just after 4 ns. Find the lowest voltage on VR3 near 4.5 ns. Subtract it from 1.8 V to obtain the droop.
3. Choose **Port current**. The source at port 1 supplies about 24 mA at its peak. Ports 2 and 3 draw essentially zero. The receiver at RX2 stays low even while its supply moves.
4. Switch to **Transfer matrix** and enter **100 MHz**. Select row 3, column 1. The **Observe** port is 3 and the **Source** port is 1. Compare this with row 3, column 2.
5. Choose **Contributions**, observe port 3 and select source 1. The source trace follows the total PDN drop. Select source 2 to see how little it contributes. **Export CSV** saves the active view.

| Port | Rail | Load in this run | Peak droop |
|---|---|---|---|
| 1 | VR1 | U1 switches into RX1 | 16.9 mV |
| 2 | VR2 | U2 holds RX2 low | 10.6 mV |
| 3 | VR3 | U3 is an unloaded observation point | 16.1 mV |

**Why VR3 dips.** Port 1 and port 3 share more of the supply path than port 2 and port 3. At 100 MHz the transfer magnitude from 1 to 3 is about 376.3 mΩ, versus 268.1 mΩ from 2 to 3. A 10 mA sinusoidal current at port 1 alone would produce a 3.76 mV response at port 3 at this frequency. The switching waveform contains many frequencies, so use **Supply voltage** for the actual peak.

The matrix uses the model's frequency samples. Contributions use the nearest spectral bin of the recorded waveform, treating the record as periodic. Check the displayed frequency. Phase affects the total, so adding magnitudes generally gives the wrong answer.

### Repeat the measurement in the Transient Simulator

1. Choose **Simulate → Transient Simulator** and the **Circuit** engine. Set the stimulus to **Circuit stimulus** so the run uses the step saved in the design.
2. Set **Duration** to **16 ns** and **Sample interval** to **20 ps**. Select **Run transient**.
3. Inspect the voltage `VR3.supply` and the currents `PDN1.p1` and `PDN1.p3`. Expect a minimum near **1.784 V** while the third port is unloaded. Positive port current means the supply delivers current to the load.

## 2. Stagger the drivers and check the eye

**Open File → Multiport PDN examples → PDN 2 · Simultaneous switching.** Run **Accurate** at **Typical** with **F5**. The two drivers send the same 127-bit PRBS7 sequence at 500 Mb/s. Each bit lasts 2 ns. The saved sweep delays U2 by either 0 or 1000 ps, half a bit.

1. In **Results → Table**, find the VR3 supply rows. Select the run with `U2.delay_ps=0`. In **PDN → Port current**, compare the timing of the two switching currents. In **Contributions**, observe port 3 and compare sources 1 and 2.
2. Select the `U2.delay_ps=1000` run in the table. Inspect **PDN → Supply voltage** again. The current peaks are now separated in time. Compare VR3 with the teaching limit of 25 mV.
3. Open **Eye**, select **RX1.in** and enable **Compare ideal**. Use **Run** to switch between the two delay values. Read the eye heights and check the timing change in the table. Both runs have **Compare with ideal rails** enabled.
4. To test a different switching pattern, select U2, change **Data** from **main** to **other** and press **F5**. Repeat the comparison. Reopen the shipped design without saving to return to the original sweep.

| U2 start delay | VR1 droop | VR2 droop | VR3 droop | VR3 limit | RX1 eye height |
|---|---|---|---|---|---|
| 0 ps | 27.3 mV | 22.1 mV | 26.5 mV | Misses | 996.4 mV |
| 1000 ps | 16.9 mV | 14.8 mV | 16.1 mV | Meets | 995.4 mV |

**The first failure is intentional.** Staggering cuts VR3 droop by about 39%. RX1's ideal eye is about 1000 mV tall. Its coupled eye loses roughly another 1 mV when U2 is delayed. Check both supply and signal limits before selecting a delay. Each eye is centred independently.

For a single-shot check, set U2's **Start delay** directly to 0 or 1000 ps before launching the Transient Simulator. The circuit uses the block's current value for a single run. Use the settings from lesson 1 and compare the first 16 ns.

## Use your own PDN

1. In FYPA, place a probe at each device on the same rail. Export the loaded model to keep package and die effects, or export the board alone to add them in SI Lab. Keep the matching `.ports.json` beside the Touchstone file.
2. In a new SI Lab design, add **Multiport PDN**, select the file and enter the nominal voltage. Use **Create supply rails** to map the ports. Check port numbers, device names and reference points. Leave an unused port open unless you know its termination.
3. Set each IBIS driver's **Supply rail**. Drivers at the same electrical point can share one rail. A mapped rail without drivers works as a voltage monitor. Include only additional local path resistance, inductance and decoupling.
4. Run **Accurate** and review model warnings, frequency coverage and limits before interpreting peaks. The network voltage is relative to a common return. Ground bounce depends on the local return paths you add.

## Reference circuit and files

The trunk is 40 mΩ in series with a 0.50 Ω resistor in parallel with 0.45 nH. Ports 1 and 3 share a further 10 mΩ in series with a 0.30 Ω resistor in parallel with 0.18 nH. The three individual legs add 35, 45 and 25 mΩ. The diagonal of the matrix contains the full path to each port. The off-diagonal contains just the common path.

The driver uses a 40 Ω on-resistance, a 0.5 ns switching ramp, 1 pF die capacitance on the signal pad and a 4 mA peak extra switching current. Each ideal receiver presents 50 Ω and 2 pF. The nominal 1.8 V supply therefore produces a loaded high signal level near 1 V. This synthetic example illustrates coupling. It supplies no device-specific design limits.

**Open example folder** shows the two `.whatif` circuits, `switch.ibs`, `shared.s3p`, its FYPA-compatible `shared.ports.json` and this guide. Copy the whole folder when moving the designs. The three-port file contains complex Z parameters from 1 Hz to 100 GHz with a one-ohm reference. The source checkout includes `tools/make_pdn_examples.py` to regenerate the models and circuits.
