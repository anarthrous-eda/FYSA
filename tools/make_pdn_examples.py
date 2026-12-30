"""Regenerate the shared SI Lab PDN tutorial models from a source checkout.

Run python tools/make_pdn_examples.py. The distributed examples only need
the files in ExampleDesigns/Multiport_PDN. No vendor models are used.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests import prelayout_ibis as synth  # noqa: E402

OUT = ROOT / "ExampleDesigns" / "Multiport_PDN"
NAMES = ("U1", "U2", "U3")


def impedance(f: np.ndarray) -> np.ndarray:
    """Three taps on an RL tree. Each shared path carries a sum of currents."""
    jw = 2j * np.pi * f
    trunk = 0.040 + 0.50 * (jw * 0.45e-9) / (0.50 + jw * 0.45e-9)
    spur = 0.010 + 0.30 * (jw * 0.18e-9) / (0.30 + jw * 0.18e-9)
    shared = np.array([1., 0., 1.])
    return (np.diag([0.035, 0.045, 0.025]) + trunk[:, None, None]
            + spur[:, None, None] * np.outer(shared, shared))


def network() -> str:
    lines = [
        "! Synthetic SI Lab three-port RL tree. See README.md for the circuit.",
        "! FYPA model v2: board_only, reference: plane",
        *(f"! Port[{i}] = {name}" for i, name in enumerate(NAMES, 1)),
        "# Hz Z RI R 1",
    ]
    f = np.geomspace(1, 100e9, 441)
    for hz, matrix in zip(f, impedance(f), strict=True):
        for i, row in enumerate(matrix):
            prefix = f"{hz:.11e} " if i == 0 else "  "
            lines.append(prefix + " ".join(f"{z.real:.10e} {z.imag:.10e}" for z in row))
    return "\n".join(lines) + "\n"


def port_map() -> dict:
    return {
        "rail": "1V8", "level": "synthetic", "model_version": 2,
        "model": "board_only", "reference_plane": "plane",
        "case": "Shared RL tree", "parameter": "Z", "unit": "ohm",
        "ports": [
            {"port": i, "name": name, "designator": name, "kind": "component",
             "reference_plane": "plane", "included_elements": [],
             "via_l_h": 0.0, "package_r_ohm": 0.0, "package_l_h": 0.0, "package_c_f": 0.0}
            for i, name in enumerate(NAMES, 1)
        ],
    }


def driver() -> str:
    """Just the synthetic power-aware output model, with no AMI libraries."""
    model = "[Model]  drv_pa"
    return """[IBIS Ver]  6.1
[File Name]  switch.ibs
[File Rev]  1.0
[Component]  SWITCH
[Manufacturer]  FYSA synthetic tutorial
[Package]
R_pkg  0  0  0
L_pkg  0  0  0
C_pkg  0  0  0
[Pin]  signal_name  model_name  R_pin  L_pin  C_pin
1  OUT  drv_pa
2  VDD  POWER
3  VSS  GND
[Pin Mapping]  pulldown_ref  pullup_ref  gnd_clamp_ref  power_clamp_ref
1  GNDBUS  PWRBUS  GNDBUS  PWRBUS
2  NC  PWRBUS
3  GNDBUS  NC
""" + model + synth.text().split(model, 1)[1]


def topology(both: bool) -> dict:
    blocks = []
    wires = []

    def block(name, kind, x, y, **params):
        blocks.append({"id": name, "type": kind, "params": params, "pos": [x, y]})

    block("PDN1", "pdn", 0, 180, pdn_file="shared.s3p", voltage_v=1.8)
    for i in range(1, 4):
        y = (i - 1) * 180
        block(f"VR{i}", "rail", 220, y, pdn_group="PDN1", pdn_port=i,
              compare_ideal=both, limit_mv=25.0)
        block(f"G{i}", "ground", 340, y + 60)
        wires.append([f"VR{i}.vss", f"G{i}.g"])
        if i == 3:  # Unloaded supply probe. No local switching current.
            continue
        block(f"U{i}", "driver", 460, y, source="ibis", ibis_file="switch.ibs",
              ibis_model="drv_pa", package="none", rail=f"VR{i}", delay_ps=0.0,
              data="main" if i == 1 or both else "quiet low")
        block(f"RX{i}", "receiver", 680, y, c_in_pf=2.0, r_in_ohm=50.0,
              vinl_v=0.35, vinh_v=0.65)
        wires.append([f"U{i}.out", f"RX{i}.in"])
    stimulus = ({"kind": "prbs", "bit_rate_mbps": 500.0, "prbs_order": 7, "n_bits": 127}
                if both else {"kind": "step", "window_ns": 16.0})
    return {
        "format": "fysa-whatif", "version": 1,
        "name": "PDN 2 - Simultaneous switching" if both else "PDN 1 - Quiet victim",
        "notes": ("Run Accurate and compare VR3 with U2 delayed by 0 and 1000 ps."
                  if both else "Run Accurate. U1 switches, U2 stays low and VR3 is unloaded.")
                 + " See README.md beside this circuit for the tutorial.",
        "settings": {"corner": "typ", "engine": "accurate", "stimulus": stimulus,
                     "samples_per_edge": 12, "ami_enabled": False},
        "blocks": blocks, "wires": wires,
        "sweeps": [{"target": "U2.delay_ps", "values": [0.0, 1000.0]}] if both else [],
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "shared.s3p").write_text(network(), encoding="ascii")
    (OUT / "switch.ibs").write_text(driver(), encoding="ascii")
    for name, data in (("shared.ports.json", port_map()),
                       ("01_Quiet_Victim.whatif", topology(False)),
                       ("02_Simultaneous_Switching.whatif", topology(True))):
        (OUT / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
