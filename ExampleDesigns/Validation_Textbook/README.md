# Validation: worked cases from a signal-integrity textbook

A board and six What-if designs built from the worked cases in Eric Bogatin,
*Signal and Power Integrity - Simplified*, 3rd edition. The tables give the
section of the book each case comes from. No text or figures from the book are
copied here. The author and publisher have not reviewed or endorsed FYSA.

The values come in three kinds, and only the first two test FYSA closely:

* **exact**: follows from circuit theory, so FYSA should match it.
* **solver**: the book's own field-solver or SPICE result, rounded. The book
  does not give every dimension, so allow about 1 percentage point of
  crosstalk and 5 % of impedance or noise.
* **estimate**: a rule of thumb. Expect the trend, not the number.

## Board: `Textbook_Lines.kicad_pcb`

Six layers, Dk 4, 0.7 mil copper, no soldermask, lines 4 in long. The dielectric
heights that make a 5 mil line 50 ohm were found with FYSA, so its 50.0 ohm
results are by construction.

| Nets | What they are |
|---|---|
| `MS_W2H` | 10 mil microstrip, 5 mil over its plane |
| `MS_ALONE`, `SL_ALONE` | 5 mil microstrip and stripline |
| `MS_S1W_*` ... `MS_S3W_*` | two microstrips 5, 10 and 15 mil apart; `_A` is tagged aggressor, `_B` victim |
| `SL_S1W_*` ... `SL_S3W_*` | the same in stripline |
| `MS_PAIR_*`, `SL_PAIR_*` | differential pairs, 5 mil apart |

    python FYSA.py impedance ExampleDesigns/Validation_Textbook/Textbook_Lines.kicad_pcb
    python FYSA.py coupling ExampleDesigns/Validation_Textbook/Textbook_Lines.kicad_pcb

| Case | Book | FYSA | Kind | Section |
|---|---|---|---|---|
| `MS_W2H` impedance | about 50 ohm | 48.8 ohm | solver | 7.16 |
| Microstrip near end, 5 / 10 / 15 mil apart | 5 / 2 / 1 % | 4.3 / 1.8 / 1.0 % | solver | 10.11 |
| Stripline near end, 5 / 10 / 15 mil apart | 6 / 2 / 0.5 % | 6.3 / 1.8 / 0.5 % | solver | 10.11 |
| Microstrip far end, 5 / 10 / 15 mil apart | 2.3 / 1.2 / 0.9 % | 2.3 / 1.2 / 0.7 % | solver | 10.12 |
| Stripline far end | 0 | 0 | exact | 10.13 |

The book gives the far end as a coefficient, 4 / 2 / 1.5 %, to multiply by line
delay over rise time. The table uses FYSA's 0.578 ns delay and 1 ns edge.

## What-if designs: `WhatIf/`

Open one from the What-if window, or run it:

    python FYSA.py whatif run ExampleDesigns/Validation_Textbook/WhatIf/01_Ringing_Open_Line.whatif

| Design | Read off | Reference | FYSA | Kind | Section |
|---|---|---|---|---|---|
| 01 Ringing | far-end steps | 1.667, 0.556, 1.296, 0.803 V | 1.655, 0.563, 1.291, 0.806 V | exact | 8.5 |
| 02 Capacitive receiver | 20-80 % rise time at 2 / 5 / 10 pF | 139 / 347 / 693 ps | 139 / 346 / 693 ps | exact | 8.13 |
| 03 Mid-line capacitor | added delay at 2 / 5 / 10 pF | 35 / 87 / 173 ps | 38 / 88 / 174 ps | exact | 8.15 |
| | the book's estimate | 50 / 125 / 250 ps | | estimate | 8.15 |
| 04 Loaded line | delay | 2.32 ns | 2.30 ns | exact | 8.17 |
| 05 Bus noise, one aggressor | peak on `RX3` | 195 mV | 202 mV | solver | 10.14 |
| 06 Bus noise, four aggressors | peak on `RX3` | 410 mV | 433 mV | solver | 10.14 |

The exact values are for an ideal step (design 01 has a 50 ps edge, 03 a 50 ps
one, so FYSA differs slightly). In 02 the book quotes 10-90 %, which is 2.2 x
50 ohm x C; What-if reports 20-80 %, which is 1.386 x 50 ohm x C.

## Files

`reference/make_designs.py` writes the board, its setup file and the What-if
designs. `tests/test_textbook_validation.py` checks the tables above.
