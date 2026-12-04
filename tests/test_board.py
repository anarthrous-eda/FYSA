"""The board model: parts, pins, values, net roles."""
from __future__ import annotations

import pytest

from fysa.board import NET_GROUND, NET_POWER, NET_SIGNAL, net_role, value_text
from fysa.units import parse_si_value

from .design_builder import DesignBuilder


@pytest.mark.parametrize("text,value", [
    ("4k7", 4700.0), ("100nF", 100e-9), ("10 kR", 10e3), ("0R", 0.0),
    ("22R", 22.0), ("10µF", 10e-6), ("261 R", 261.0), ("1K", 1e3),
    ("0Ω", 0.0), ("33", 33.0),
])
def test_part_values(text, value):
    assert parse_si_value(text) == pytest.approx(value)


def test_value_text_order_and_redirect():
    assert value_text({"Comment": "=Value", "Value": "10k"}) == "10k"
    assert value_text({"comment": "LM358", "VALUE": "*"}) == "LM358"
    assert value_text({"Val": "100n", "Comment": "CAP"}) == "100n"
    assert value_text({}) == ""


@pytest.mark.parametrize("name,role", [
    ("GND", NET_GROUND), ("AGND", NET_GROUND), ("+3V3", NET_POWER),
    ("VDD_IO", NET_POWER), ("SCLK_CODEC", NET_SIGNAL), ("MOSI_FLASH", NET_SIGNAL),
    ("SW_P3V3", NET_SIGNAL),
])
def test_net_roles(name, role):
    assert net_role(name) == role


def test_plane_and_power_port_nets_are_power():
    b = DesignBuilder(power_ports=["AVCC_REF"])
    b.part("U1", "X", {"1": "AVCC_REF", "2": "FOO"})
    board = b.board()
    assert board.net_role("AVCC_REF") == NET_POWER
    assert board.net_role("FOO") == NET_SIGNAL


def test_sandbox_components(sandbox):
    j22 = sandbox.component("J22")
    assert [(p.designator, p.net) for p in j22.pins] == [
        ("1", "P1V_SINGLE_NET"), ("2", "GND")]
    assert j22.value_text == "test_connector"
    assert j22.fitted
    # The plane layer nets are power from the design, not just by name.
    assert sandbox.net_role("P1V_PLANE_TEST") == NET_POWER
    assert sandbox.net_role("GND") == NET_GROUND


def test_duplicate_net_names_stay_separate():
    b = DesignBuilder()
    b.part("U1", "X", {"1": "NRST"})
    b.nets.append("NRST")        # a second, different net with the same name
    b.part("U2", "X", {"1": "OTHER"})
    board = b.board()
    # Re-point U2's pad at the second NRST net.
    from dataclasses import replace
    pads = list(board.extract.pads)
    pads[-1] = replace(pads[-1], net_index=len(b.nets) - 2)
    board = type(board)(path=board.path, kind=board.kind,
                        extract=replace(board.extract, pads=tuple(pads)))
    assert board.nets == ("NRST", "NRST#2", "OTHER")
    assert board.component("U1").pins[0].net == "NRST"
    assert board.component("U2").pins[0].net == "NRST#2"


def test_variant_not_fitted_parts():
    from fysa.importers.altium.variants import Variant, VariantChoice
    b = DesignBuilder()
    b.part("R1", "0R", {"1": "A", "2": "B"})
    b.part("R2", "0R", {"1": "B", "2": "C"}, fitted=False)   # design's own DNP
    board = b.board()
    board.variant = VariantChoice(requested=None, altium_current="Lite",
                                  variant=Variant("Lite", not_fitted=frozenset({"R1"})))
    assert board.not_fitted == {"R1", "R2"}
    assert not board.component("R1").fitted and not board.component("R2").fitted


def test_altium_power_ports_from_compiled_netlist():
    from dataclasses import replace
    from types import SimpleNamespace as NS

    b = DesignBuilder()
    b.part("U1", "X", {"1": "BIAS_A", "2": "SIG"})
    board = b.board()
    netlist = NS(nets=[NS(name="bias_a", graphical=NS(power_ports=[object()])),
                       NS(name="SIG", graphical=NS(power_ports=[]))])
    board = type(board)(path=board.path, kind=board.kind,
                        extract=replace(board.extract, compiled_netlist=netlist))
    assert board.net_role("BIAS_A") == NET_POWER
    assert board.net_role("SIG") == NET_SIGNAL


def test_sandbox_variant(sandbox):
    # The Sandbox defines an empty "Bringup" variant and selects none.
    assert sandbox.variant is not None
    assert sandbox.variant.available == ("Bringup",)
    assert sandbox.not_fitted == frozenset()
