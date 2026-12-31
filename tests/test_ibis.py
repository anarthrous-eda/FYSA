"""IBIS reader: parsing, scale letters, selectors and linearisation, on a
synthetic file whose buffers are ideal resistors (so the answers are known)."""
from __future__ import annotations

import numpy as np
import pytest

from fysa.sim.ibis import (
    driver_model,
    find_model_for_pin,
    load_ibis,
    parse_ibis,
    parse_number,
    pin_parasitics,
    receiver_model,
)

VCC = 3.3
R_PD, R_PU, R_CLAMP = 25.0, 30.0, 10.0


def _rows(fn) -> str:
    """Table rows from -Vcc to 2 Vcc; currents written in mA to exercise 'm'."""
    lines = []
    for v in np.linspace(-VCC, 2 * VCC, 34):
        i = fn(v)
        lines.append(f"{v:8.4f}V  {i * 1e3:10.4f}mA  NA  {i * 1e3:10.4f}m")
    return "\n".join(lines)


def _clamp(v: float) -> float:
    return (v + 0.6) / R_CLAMP if v < -0.6 else 0.0


IBS = f"""\
|  Synthetic IBIS file for the FYSA tests
[IBIS Ver]   4.2
[File Name]  synth.ibs
[Date]       30 Nov 2026
[Comment Char] #_char
# From here on '#' is the comment character, so '|' is ordinary text.
[Component]  SYNTH_PART
[Manufacturer] Example | Parts   # trailing comment
[Package]
# variable typ     min     max
R_pkg      250m    200m    300m
L_pkg      2.5nH   2nH     NA
C_pkg      1pF     NA      NA
[Pin]  signal_name  model_name  R_pin   L_pin   C_pin
1      DATA0        IO_33       50mohm  1.2nH   0.5pF
2      DATA1        IO_SEL      NA      NA      NA
3      IN0          INPUT_A     2Mohm   1.0nH   0.4pF
4      VDD          POWER
[Comment Char] |_char
[Model Selector] IO_SEL
IO_33        Full drive, 3.3 V
IO_33_WEAK   Reduced drive

[model]  IO_33     | keywords are case-insensitive
Model_type   I/O
Polarity     Non-Inverting
Enable       Active-High
Vinl = 0.8V
Vinh = 2.0V
C_comp       3pF   2pF   4pF
[Voltage Range]  3.3V  3.0V  3.6V
[Pulldown]
| voltage   I(typ)   I(min)   I(max)
{_rows(lambda v: v / R_PD)}
[Pullup]
{_rows(lambda v: -v / R_PU)}
[GND_Clamp]
{_rows(_clamp)}
[Ramp]
| 20-80 % of 3.3 V into 50 ohm
dV/dt_r   1.584/0.6n   1.5/0.75n   NA
dV/dt_f   1.584/0.45n  1.5/0.6n    NA
R_load = 50ohm
[Rising Waveform]
R_fixture = 50
0.0  0.0  0.0  0.0
1n   3.3  3.0  3.6

[Model]  IO_33_WEAK
Model_type   3-state
C_comp       3pF   NA    NA
[Voltage Range]  3.3V  NA  NA
[Pulldown]
{_rows(lambda v: v / 50.0)}
[Pullup]
{_rows(lambda v: -v / 50.0)}

[Submodel]  IGNORED_SUB
Submodel_type  Dynamic_clamp
[Pulldown]
-1.0  -1.0  NA  NA
 1.0   1.0  NA  NA

[Model]  INPUT_A
Model_type   Input
C_comp       2pF  1.8pF  2.2pF
[Voltage Range]  3.3V  3.0V  3.6V
[GND Clamp]
{_rows(_clamp)}
[End]
"""


@pytest.fixture(scope="module")
def ibis():
    return parse_ibis(IBS)


def test_parse_number_scale_letters():
    assert parse_number("1.2nH") == pytest.approx(1.2e-9)
    assert parse_number("50mohm") == pytest.approx(0.05)
    assert parse_number("2Mohm") == pytest.approx(2e6)
    assert parse_number("3.3V") == pytest.approx(3.3)
    assert parse_number("50ohm") == pytest.approx(50.0)
    assert parse_number("10fF") == pytest.approx(1e-14)
    assert parse_number("1e-3") == pytest.approx(1e-3)
    assert parse_number("-.5k") == pytest.approx(-500.0)
    assert parse_number("1T") == pytest.approx(1e12)
    assert parse_number("NA") is None
    with pytest.raises(ValueError):
        parse_number("abc")


def test_header_component_and_package(ibis):
    assert ibis.version == "4.2"
    assert ibis.file_name == "synth.ibs"
    assert set(ibis.components) == {"SYNTH_PART"}
    comp = ibis.components["SYNTH_PART"]
    # '|' is plain text while '#' is the comment character
    assert comp.manufacturer == "Example | Parts"
    assert comp.package.r.typ == pytest.approx(0.25)
    assert comp.package.l.get("min") == pytest.approx(2e-9)
    assert comp.package.l.max is None
    assert comp.package.l.get("max") == pytest.approx(2.5e-9)  # NA -> typ
    assert len(comp.pins) == 4
    assert comp.pins["1"].r_pin == pytest.approx(0.05)
    assert comp.pins["3"].r_pin == pytest.approx(2e6)
    assert comp.pins["2"].l_pin is None


def test_a_pin_the_file_offers_no_model_can_have_any(ibis):
    for pin in ("99", "4"):                     # not in the file; a supply
        assert find_model_for_pin(ibis, "SYNTH_PART", pin, "IO_33").name == "IO_33"
    assert find_model_for_pin(ibis, "SYNTH_PART", "3", "IO_33").name == "INPUT_A"
    with pytest.raises(KeyError):
        find_model_for_pin(ibis, "SYNTH_PART", "99", "GONE")


def test_pin_parasitics(ibis):
    comp = ibis.components["SYNTH_PART"]
    r, l, c = pin_parasitics(comp, "1")
    assert (r, l, c) == pytest.approx((0.05, 1.2e-9, 0.5e-12))
    assert pin_parasitics(comp, "2") == pytest.approx((0.25, 2.5e-9, 1e-12))
    assert pin_parasitics(comp, "2", "min") == pytest.approx((0.2, 2e-9, 1e-12))


def test_models_and_tables(ibis):
    assert set(ibis.models) == {"IO_33", "IO_33_WEAK", "INPUT_A"}  # sub-model skipped
    m = ibis.models["IO_33"]
    assert m.model_type == "I/O"
    assert m.enable == "Active-High"
    assert (m.c_comp.typ, m.c_comp.min, m.c_comp.max) == pytest.approx((3e-12, 2e-12, 4e-12))
    assert m.voltage_range.get("max") == pytest.approx(3.6)
    assert m.vinl == pytest.approx(0.8) and m.vinh == pytest.approx(2.0)
    assert m.pulldown is not None and m.pullup is not None and m.power_clamp is None
    assert m.pulldown.voltage.size == 34
    assert np.all(np.isnan(m.pulldown.min))
    assert np.allclose(m.pulldown.current("min"), m.pulldown.typ)
    assert m.ramp is not None and m.ramp.r_load == pytest.approx(50.0)
    assert m.ramp.dv_r.typ == pytest.approx(1.584)
    assert m.ramp.dt_r.max is None


def test_model_selector(ibis):
    assert ibis.model_selectors["IO_SEL"][0] == ("IO_33", "Full drive, 3.3 V")
    assert find_model_for_pin(ibis, "SYNTH_PART", "2").name == "IO_33"
    assert find_model_for_pin(ibis, "synth_part", "3").name == "INPUT_A"
    assert find_model_for_pin(ibis, "SYNTH_PART", "4") is None
    with pytest.raises(KeyError):
        find_model_for_pin(ibis, "SYNTH_PART", "99")


def test_driver_linearisation(ibis):
    d = driver_model(ibis.models["IO_33"])
    assert d.v_high == pytest.approx(3.3) and d.v_low == 0.0
    assert d.r_pulldown == pytest.approx(R_PD, rel=0.02)
    assert d.r_pullup == pytest.approx(R_PU, rel=0.02)
    assert d.r_out == pytest.approx((R_PD + R_PU) / 2, rel=0.02)
    # 20-80 % in 0.6 ns -> 10-90 % in 0.8 ns
    assert d.t_rise_s == pytest.approx(0.8e-9)
    assert d.t_fall_s == pytest.approx(0.6e-9)
    assert d.c_comp == pytest.approx(3e-12)

    slow = driver_model(ibis.models["IO_33"], "min")
    assert slow.v_high == pytest.approx(3.0)
    assert slow.t_rise_s == pytest.approx(1.0e-9)
    assert slow.c_comp == pytest.approx(2e-12)
    fast = driver_model(ibis.models["IO_33"], "max")
    assert fast.t_rise_s == pytest.approx(0.8e-9)  # NA -> typ

    weak = driver_model(ibis.models["IO_33_WEAK"], "max")
    assert weak.r_out == pytest.approx(50.0, rel=0.02)
    assert weak.v_high == pytest.approx(3.3) and weak.t_rise_s is None


def test_input_only_driver_raises(ibis):
    with pytest.raises(ValueError, match="INPUT_A.*driver"):
        driver_model(ibis.models["INPUT_A"])


def test_receiver_model(ibis):
    rx = receiver_model(ibis.models["INPUT_A"], "max")
    assert rx.c_comp == pytest.approx(2.2e-12)
    assert rx.r_clamp_lo == pytest.approx(R_CLAMP, rel=0.02)
    assert rx.v_clamp_lo == pytest.approx(-0.6, abs=0.02)
    assert rx.r_clamp_hi is None
    assert receiver_model(ibis.models["IO_33_WEAK"]).r_clamp_lo is None


def test_load_ibis_cache(tmp_path):
    path = tmp_path / "synth.ibs"
    path.write_text(IBS, encoding="latin-1")
    first = load_ibis(path)
    assert load_ibis(path) is first
    assert "IO_33" in first.models
