# Demo board

A small four-layer KiCad board that gives every analysis something to work on.
Open it from *File > Open Example* and press **Run** at the right of the tabs.

The board is made up. It has not been built or measured, so it shows what FYSA
reports, not how accurate it is. For that, see
[`Validation_FR4_Microstrip`](../Validation_FR4_Microstrip), which has
measurements.

| Tab | What to look at |
|---|---|
| Impedance | The SPI bus against 50 ohm and the LVDS pair against 100 ohm, from the board's net classes. `STEPPED` runs from `J4` to `J5` on one layer and changes width three times, about 51, 73, 62 and 51 ohm: click it on the board, then **Impedance Tab**, to see the steps and the TDR. |
| Coupling | `SPI_SCK` runs 0.2 mm from the analogue input `AIN` for 16 mm. `SPI_CS` changes layer with no capacitor nearby for its return current. |
| Noise | What `AIN` picks up from the bus and from the supply. |
| SI | `SPI_MOSI` overshoots. `SPI_SCK` has the same driver and a 33 ohm series resistor, and does not. |
| Channels | The LVDS link from `U1` to `J2`: loss, skew and eye. |

The setup (tags, driver and receiver pins, driver models) is
`Demo_Board.example.fysa`. FYSA reads it when the board has no `Demo_Board.fysa`
yet, and saves your changes to `Demo_Board.fysa`. Delete that file to start
again.

`tools/make_example_board.py` writes the board, the setup and the part models.
