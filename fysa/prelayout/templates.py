"""Starting points for a new What-if topology.

Each uses ideal drivers and receivers, so it runs before any IBIS file is
chosen; set a block's *Model* to IBIS to use a vendor's buffer.
"""
from __future__ import annotations

from collections.abc import Callable

from fysa.prelayout.topology import Topology, auto_layout


def _lvds_link(name: str) -> Topology:
    t = Topology(name=name)
    t.settings["stimulus"].update(kind="prbs", bit_rate_mbps=800.0, prbs_order=7, n_bits=127)
    t.add_block("driver", params={"diff": True, "vod_v": 0.7, "vcm_v": 1.2,
                                  "r_out_ohm": 40.0, "rise_ps": 250.0, "fall_ps": 250.0},
                block_id="TX")
    t.add_block("tline", params={"diff": True, "zdiff_ohm": 100.0, "zcomm_ohm": 30.0,
                                 "length_mm": 150.0, "eps_eff": 3.6,
                                 "loss_db_per_mm": 0.008, "loss_at_ghz": 1.0}, block_id="T1")
    t.add_block("receiver", params={"diff": True, "r_diff_ohm": 100.0, "c_in_pf": 1.5,
                                    "vth_diff_v": 0.1}, block_id="RX")
    return t


def lvds() -> Topology:
    t = _lvds_link("LVDS point to point")
    t.connect("TX.out", "T1.a")
    t.connect("T1.b", "RX.in")
    auto_layout(t)
    return t


def split() -> Topology:
    """An LVDS link with independently editable breakouts at both ends."""
    t = _lvds_link("LVDS with breakouts")
    for leg in ("p", "n"):
        for left, right, prefix in (("TX.out", "T1.a", "TX"), ("T1.b", "RX.in", "RX")):
            line = t.add_block("tline", params={"z0_ohm": 50.0, "length_mm": 8.0},
                               block_id=f"{prefix}_{leg.upper()}")
            t.connect(f"{left}.{leg}", f"{line.id}.a")
            t.connect(f"{line.id}.b", f"{right}.{leg}")
    auto_layout(t)
    return t


def cmos() -> Topology:
    t = Topology(name="Single-ended point to point")
    t.settings["stimulus"].update(kind="step", window_ns=0.0)
    t.add_block("driver", params={"v_high_v": 3.3, "r_out_ohm": 20.0, "rise_ps": 800.0,
                                  "fall_ps": 800.0}, block_id="U1")
    t.add_block("resistor", params={"r_ohm": 33.0}, block_id="R1")
    t.add_block("tline", params={"z0_ohm": 50.0, "length_mm": 120.0}, block_id="T1")
    t.add_block("receiver", params={"c_in_pf": 4.0, "vinh_v": 2.0, "vinl_v": 0.8},
                block_id="U2")
    t.connect("U1.out", "R1.a")
    t.connect("R1.b", "T1.a")
    t.connect("T1.b", "U2.in")
    auto_layout(t)
    return t


def multidrop() -> Topology:
    t = Topology(name="Multi-drop bus")
    t.settings["stimulus"].update(kind="pattern", pattern="0011010011", bit_rate_mbps=200.0)
    t.add_block("driver", params={"v_high_v": 3.3, "r_out_ohm": 25.0, "rise_ps": 700.0,
                                  "fall_ps": 700.0}, block_id="U1")
    prev = "U1.out"
    for i in range(1, 4):
        seg = t.add_block("tline", params={"z0_ohm": 50.0, "length_mm": 40.0},
                          block_id=f"T{i}")
        stub = t.add_block("tline", params={"z0_ohm": 55.0, "length_mm": 8.0},
                           block_id=f"S{i}")
        rx = t.add_block("receiver", params={"c_in_pf": 5.0, "vinh_v": 2.0, "vinl_v": 0.8},
                         block_id=f"U{i + 1}")
        t.connect(prev, f"{seg.id}.a")
        t.connect(f"{seg.id}.b", f"{stub.id}.a")
        t.connect(f"{stub.id}.b", f"{rx.id}.in")
        prev = f"{seg.id}.b"
    t.add_block("termination", params={"mode": "thevenin", "r_ohm": 100.0, "r2_ohm": 100.0,
                                       "vcc_v": 3.3}, block_id="RT1")
    t.connect(prev, "RT1.a")
    auto_layout(t)
    return t


def crosstalk() -> Topology:
    t = Topology(name="Crosstalk between two lines")
    t.settings["stimulus"].update(kind="prbs", bit_rate_mbps=400.0, prbs_order=7, n_bits=127)
    t.add_block("driver", params={"v_high_v": 3.3, "r_out_ohm": 30.0, "rise_ps": 500.0,
                                  "fall_ps": 500.0}, block_id="AGG")
    t.add_block("driver", params={"v_high_v": 3.3, "r_out_ohm": 30.0, "rise_ps": 500.0,
                                  "fall_ps": 500.0, "data": "quiet low"}, block_id="VIC")
    t.add_block("coupled", params={"n_lines": 2, "definition": "stackup",
                                   "structure": "microstrip", "width_mm": 0.15,
                                   "spacing_mm": 0.15, "height_mm": 0.1, "length_mm": 150.0},
                block_id="X1")
    t.add_block("receiver", params={"c_in_pf": 3.0, "vinh_v": 2.0, "vinl_v": 0.8},
                block_id="AGG_RX")
    t.add_block("receiver", params={"c_in_pf": 3.0, "vinh_v": 2.0, "vinl_v": 0.8},
                block_id="VIC_RX")
    t.connect("AGG.out", "X1.a1")
    t.connect("VIC.out", "X1.a2")
    t.connect("X1.b1", "AGG_RX.in")
    t.connect("X1.b2", "VIC_RX.in")
    auto_layout(t)
    return t


def blank() -> Topology:
    return Topology(name="Untitled")


TEMPLATES: dict[str, tuple[str, str, Callable[[], Topology]]] = {
    "lvds": ("LVDS point to point",
             "Differential driver, 100 ohm pair, terminated receiver; PRBS eye", lvds),
    "split": ("LVDS with breakouts",
              "Separate 50 ohm lines on P and N at each end of a 100 ohm differential pair", split),
    "cmos": ("Single-ended point to point",
             "CMOS driver, series resistor, 50 ohm line, receiver; step response", cmos),
    "multidrop": ("Multi-drop bus",
                  "One driver, three receivers on stubs, Thevenin end termination", multidrop),
    "crosstalk": ("Crosstalk", "An aggressor beside a quiet victim on coupled microstrip; "
                  "near- and far-end noise", crosstalk),
    "blank": ("Blank", "An empty schematic", blank),
}


def make(name: str) -> Topology:
    if name not in TEMPLATES:
        raise KeyError(f"no template {name!r} (templates: {', '.join(TEMPLATES)})")
    return TEMPLATES[name][2]()
