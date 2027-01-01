"""SI Lab topologies: blocks, wires, settings and sweeps, as JSON.

A ``.whatif`` file is the saved SI Lab project. The schematic editor reads
and writes it, and it can equally be written by hand or by a script::

    {
      "format": "fysa-whatif", "version": 1,
      "name": "LVDS link",
      "settings": {"corner": "typ", "engine": "live",
                   "stimulus": {"kind": "prbs", "bit_rate_mbps": 800, "prbs_order": 7}},
      "blocks": [
        {"id": "U1", "type": "driver", "pos": [0, 0],
         "params": {"diff": true, "source": "ideal", "vod_v": 0.7}},
        {"id": "T1", "type": "tline", "params": {"diff": true, "length_mm": 100}},
        {"id": "U2", "type": "receiver", "params": {"diff": true}}
      ],
      "wires": [["U1.out", "T1.a"], ["T1.b", "U2.in"]],
      "sweeps": [{"target": "T1.length_mm", "values": [50, 100, 200]}]
    }

* **Blocks** have an ``id``, a ``type`` (:data:`BLOCK_TYPES`), an optional
  schematic position and ``params``. Every parameter key carries its unit
  (``length_mm``, ``rise_ps``, ``c_pf``); anything left out takes its
  default (:func:`param_specs`). A value may also be a string with a unit,
  ``"2.5 in"`` or ``"1.2ns"``, converted to the key's unit.
* **Pins** are named per type (``out``, ``in``, ``a``/``b`` ...). A
  differential port has two independent pins, e.g. ``T1.b.p`` and ``T1.b.n``.
  A wire between two whole ports is shorthand for P to P and N to N.
* **Wires** join two pins; pins joined directly or through other wires are
  one node (``nets`` - lists of pins - are accepted too and become wires).
  Three or more pins on a node is a multi-drop junction.
* **Sweeps** list values for numeric model parameters (``"target":
  "T1.length_mm"``), as ``values`` or ``start``/``stop``/``points``; several
  sweeps run as every combination.

File paths (IBIS, Touchstone) are stored relative to the ``.whatif`` file
when they sit below its folder, and resolved against it on load.
"""
from __future__ import annotations

import copy
import json
import math
import re
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fysa.atomic_write import write_text
from fysa.safe_paths import refuse_other_share

FORMAT = "fysa-whatif"
VERSION = 1
EXTENSION = ".whatif"

CORNERS = ("typ", "min", "max")
CORNER_LABELS = {"typ": "Typical", "min": "Slow-weak (min)", "max": "Fast-strong (max)",
                 "all": "All corners"}
ENGINES = ("live", "accurate")
ENGINE_LABELS = {"live": "Live (linearised)", "accurate": "Accurate (nonlinear IBIS)"}


# --- parameter specifications ----------------------------------------------------------

@dataclass(frozen=True)
class Param:
    """One block parameter: its JSON key (unit in the name), label, unit,
    SI scale of that unit, kind and default. ``when`` says when it applies
    (other parameters' values); a sweepable parameter is a number."""
    key: str
    label: str
    default: Any
    kind: str = "float"            # float | int | bool | choice | file | text
    unit: str = ""
    scale: float = 1.0             # SI value = JSON value * scale
    choices: tuple[str, ...] = ()
    when: Callable[[dict[str, Any]], bool] | None = None
    help: str = ""
    minimum: float | None = 0.0
    rating: bool = False          # a receiver limit, independent of the sweep
    info: bool = False            # an (i) beside the label shows the help
    ami: bool = False             # does nothing unless the IBIS model has an AMI part

    @property
    def sweepable(self) -> bool:
        return self.kind in ("float", "int") and not self.rating

    def applies(self, params: dict[str, Any]) -> bool:
        return self.when is None or bool(self.when(params))


def _is(key: str, *values: Any) -> Callable[[dict[str, Any]], bool]:
    return lambda p: p.get(key) in values


def _all(*conds: Callable[[dict[str, Any]], bool]) -> Callable[[dict[str, Any]], bool]:
    return lambda p: all(c(p) for c in conds)


def _any(*conds: Callable[[dict[str, Any]], bool]) -> Callable[[dict[str, Any]], bool]:
    return lambda p: any(c(p) for c in conds)


_diff = _is("diff", True)
_single = _is("diff", False)
_ideal = _is("source", "ideal")
_ibis = _is("source", "ibis")

# An RLGC line with dispersion needs the cross-section its formula works on.
_rlgc_dispersion = _all(_is("definition", "rlgc"), _is("diff", False),
                        _is("rlgc_dispersion", True))

# Imported line sections carry layer presets from their board. The inspector
# displays the layer names and applies the entire cross-section in one edit.
_BOARD_LAYER = Param("board_layer", "Layer", "", "text", when=lambda p: False)


def _separate_dimensions() -> tuple[Param, ...]:
    """Width is indexed by conductor, spacing by gap in the physical order."""
    dims = [Param("per_line", "Separate widths and gaps", False, "bool",
                  when=_all(_is("definition", "stackup"), lambda p: bool(p.get("board_layer"))))]
    for i in range(2, 9):
        dims.append(Param(f"width{i}_mm", f"Line {i} width", 0.15, unit="mm",
                          when=_all(_is("definition", "stackup"), _is("per_line", True),
                                    lambda p, i=i: p.get("n_lines", 2) >= i)))
        if i < 8:
            dims.append(Param(f"spacing{i}_mm", f"Gap {i}", 0.2, unit="mm",
                              when=_all(_is("definition", "stackup"), _is("per_line", True),
                                        lambda p, i=i: p.get("n_lines", 2) > i)))
    return tuple(dims)


_PACKAGE = (
    Param("package", "Package", "ibis", "choice", choices=("ibis", "none", "touchstone"),
          when=_ibis, info=True,
          help="The chip's leads and bond wires, between the silicon and your board.\n"
          "ibis: the resistance, inductance and capacitance in the IBIS file, the pin's own "
          "where it gives them.\n"
          "touchstone: a separate S-parameter file, die ports first unless Package port "
          "order says otherwise.\n"
          "none: leaves the package out."),
    Param("ibis_pin", "Package of pin", "", "text", when=_all(_ibis, _is("package", "ibis")),
          info=True,
          help="Which pin's package values to use, because they can differ from pin to pin.\n"
          "Blank uses the first pin that has the chosen model. If you know the real pin, "
          "enter it as the file's [Pin] list gives it. FYSA warns you if the file does not "
          "list that pin, or gives it another model."),
    Param("pkg_file", "Package Touchstone", "", "file",
          when=_all(_ibis, _is("package", "touchstone")),
          help="Typical-corner package model (.s2p single-ended, .s4p a pair)"),
    Param("pkg_file_min", "Package (min corner)", "", "file",
          when=_all(_ibis, _is("package", "touchstone")), help="Blank: the typical file"),
    Param("pkg_file_max", "Package (max corner)", "", "file",
          when=_all(_ibis, _is("package", "touchstone")), help="Blank: the typical file"),
    Param("pkg_ports", "Package port order", "", "text",
          when=_all(_ibis, _is("package", "touchstone")),
          help="Touchstone port numbers for die, then pin: 'die,pin' single-ended or "
          "'die_p,die_n,pin_p,pin_n' for a pair. Blank: 1,2 / 1,2,3,4"),
)

_AMI_PARAMS = Param(
    "ami_params", "AMI parameters", "", "text", when=_ibis, info=True, ami=True,
    help="Overrides for the equaliser settings that some fast serial parts supply, such as "
    "CTLE.Mode=2. Separate several with semicolons.\n"
    "Only matters if the IBIS file includes an AMI model. Leave blank for an ordinary I/O "
    "pin, or to keep the defaults of the part's .ami file.")

_SPECS: dict[str, tuple[Param, ...]] = {
    "driver": (
        Param("diff", "Differential", False, "bool", help="Drive a pair, from a P and an N pin"),
        Param("source", "Model", "ideal", "choice", choices=("ideal", "ibis")),
        Param("v_low_v", "Low level", 0.0, unit="V", when=_all(_ideal, _single), minimum=None),
        Param("v_high_v", "High level", 3.3, unit="V", when=_all(_ideal, _single), minimum=None),
        Param("vod_v", "Open-circuit swing |Vp-Vn|", 0.7, unit="V", when=_all(_ideal, _diff),
              help="Differential swing with no load. Into a load R across the pair it is "
              "this times R / (R + 2 Rout): 0.7 V, 40 ohm per leg into 100 ohm gives 0.39 V"),
        Param("vcm_v", "Common mode", 1.2, unit="V", when=_all(_ideal, _diff), minimum=None),
        Param("r_out_ohm", "Output resistance (per leg)", 40.0, unit="ohm", when=_ideal),
        Param("rise_ps", "Rise time 10-90 %", 500.0, unit="ps", scale=1e-12, when=_ideal),
        Param("fall_ps", "Fall time 10-90 %", 500.0, unit="ps", scale=1e-12, when=_ideal),
        Param("ibis_file", "IBIS file", "", "file", when=_ibis),
        Param("ibis_model", "IBIS model", "", "text", when=_ibis),
        *_PACKAGE,
        Param("rail", "Supply rail", "", "text", when=_ibis,
              help="The id of a Supply rail block (e.g. VR1) that feeds this buffer's "
              "pull-up and pull-down, so its supply current makes rail noise (Accurate "
              "engine). Blank: ideal rails"),
        Param("ami", "IBIS-AMI equaliser", "auto", "choice", choices=("auto", "off"),
              when=_ibis, ami=True, help="auto: run the model's algorithmic part (its transmit "
              "equaliser, FFE) when the file has a library for this platform. It runs inside "
              "FYSA: load models from vendors you trust"),
        _AMI_PARAMS,
        Param("enabled", "Driving", True, "bool",
              help="Off: the driver sits in receive mode (an I/O on a multi-drop bus)"),
        Param("invert", "Invert pattern", False, "bool"),
        Param("data", "Data", "main", "choice", choices=("main", "other", "quiet low",
                                                         "quiet high"),
              info=True,
              help="What this driver sends.\n"
              "main: the pattern set for the whole link.\n"
              "other: an unrelated pattern, for a noisy neighbour (aggressor) in a crosstalk "
              "test. Unless the pattern is a PRBS, this is the same one shifted in time.\n"
              "quiet low, quiet high: hold the output still, for a victim."),
        Param("delay_ps", "Start delay", 0.0, unit="ps", scale=1e-12, minimum=None),
        Param("skew_ps", "Skew of N after P", 0.0, unit="ps", scale=1e-12, when=_diff,
              minimum=None, help="Intra-pair skew: the N leg switches this much later. An "
              "IBIS pair's [Diff Pin] tdelay at the corner is added to it"),
    ),
    "receiver": (
        Param("diff", "Differential", False, "bool", help="Receive a pair, on a P and an N pin"),
        Param("source", "Model", "ideal", "choice", choices=("ideal", "ibis")),
        Param("c_in_pf", "Input capacitance", 2.0, unit="pF", scale=1e-12, when=_ideal),
        Param("r_in_ohm", "Input resistance to ground", 0.0, unit="ohm", when=_ideal,
              help="0: none (high impedance)"),
        Param("r_diff_ohm", "On-die termination across the pair", 100.0, unit="ohm",
              when=_all(_ideal, _diff), help="0: none"),
        Param("vinh_v", "Vinh", 2.0, unit="V", when=_all(_ideal, _single), minimum=None),
        Param("vinl_v", "Vinl", 0.8, unit="V", when=_all(_ideal, _single), minimum=None),
        Param("vth_diff_v", "Differential threshold", 0.1, unit="V", when=_all(_ideal, _diff)),
        Param("ibis_file", "IBIS file", "", "file", when=_ibis),
        Param("ibis_model", "IBIS model", "", "text", when=_ibis),
        Param("odt", "On-die termination", "auto", "choice", choices=("auto", "off", "custom"),
              when=_all(_ibis, _diff),
              help="auto: the series model the file maps between the pair's pins"),
        Param("odt_ohm", "Termination across the pair", 100.0, unit="ohm",
              when=_all(_ibis, _diff, _is("odt", "custom"))),
        Param("ami", "IBIS-AMI equaliser", "auto", "choice", choices=("auto", "off"),
              when=_ibis, ami=True, help="auto: run the model's algorithmic part (its DLL / shared "
              "library) after the pad, when the file has one for this platform. It runs "
              "inside FYSA: load models from vendors you trust"),
        _AMI_PARAMS,
        *_PACKAGE,
        Param("vin_max_v", "VIN max", None, unit="V", minimum=None, rating=True,
              help="Highest permitted input voltage at the external pin. Clear to disable."),
        Param("vin_min_v", "VIN min", None, unit="V", minimum=None, rating=True,
              help="Lowest permitted input voltage at the external pin. Clear to disable."),
        Param("vin_allow_ps", "Allowed excursion", 0.0, unit="ps", scale=1e-12, rating=True,
              help="Longest permitted continuous time above VIN max or below VIN min. "
              "Zero flags any excursion."),
    ),
    "tline": (
        Param("diff", "Differential pair", False, "bool",
              help="Two coupled conductors, with P and N pins at each end"),
        Param("definition", "Defined by", "simple", "choice",
              choices=("simple", "stackup", "rlgc", "touchstone")),
        Param("length_mm", "Length", 100.0, unit="mm", scale=1e-3,
              when=lambda p: p.get("definition") != "touchstone"),
        Param("z0_ohm", "Impedance Z0", 50.0, unit="ohm",
              when=_all(_is("definition", "simple"), _single)),
        Param("zdiff_ohm", "Differential impedance", 100.0, unit="ohm",
              when=_all(_is("definition", "simple"), _diff)),
        Param("zcomm_ohm", "Common-mode impedance", 30.0, unit="ohm",
              when=_all(_is("definition", "simple"), _diff),
              help="Zeven / 2; must exceed Zdiff / 4. About 30 ohm is a loosely coupled "
              "100 ohm pair, nearer 25 ohm a tightly coupled one"),
        Param("eps_eff", "Effective Dk", 3.6, when=_is("definition", "simple"),
              help="Sets the delay: sqrt(eps_eff) / c per metre (3.6: 6.33 ps/mm)"),
        Param("loss_db_per_mm", "Loss", 0.0, unit="dB/mm", when=_is("definition", "simple"),
              help="Insertion loss per mm at the frequency below; half conductor "
              "(grows as sqrt f), half dielectric (grows as f)"),
        Param("loss_at_ghz", "Loss quoted at", 1.0, unit="GHz", scale=1e9,
              when=_is("definition", "simple")),
        _BOARD_LAYER,
        Param("structure", "Structure", "microstrip", "choice",
              choices=("microstrip", "stripline"), when=_is("definition", "stackup")),
        Param("rlgc_dispersion", "Microstrip dispersion", False, "bool",
              when=_all(_is("definition", "rlgc"), _single),
              help="L and C are the low-frequency values. On: the effective Dk and impedance "
              "rise with frequency from there, as those of a microstrip with the width, "
              "height and Dk below do (Kirschning and Jansen)"),
        Param("width_mm", "Trace width", 0.15, unit="mm",
              when=_any(_is("definition", "stackup"), _rlgc_dispersion)),
        Param("gap_mm", "Gap (edge to edge)", 0.15, unit="mm",
              when=_all(_is("definition", "stackup"), _diff)),
        Param("thickness_um", "Copper thickness", 35.0, unit="um",
              when=_is("definition", "stackup")),
        Param("height_mm", "Dielectric to the plane", 0.1, unit="mm",
              when=_any(_is("definition", "stackup"), _rlgc_dispersion)),
        Param("height2_mm", "Dielectric to the other plane", 0.1, unit="mm",
              when=_all(_is("definition", "stackup"), _is("structure", "stripline"))),
        Param("er", "Dk", 4.2, when=_any(_is("definition", "stackup"), _rlgc_dispersion)),
        Param("dispersion", "Microstrip dispersion", True, "bool",
              when=_all(_is("definition", "stackup"), _is("structure", "microstrip"), _single),
              help="The effective Dk and impedance rise with frequency (Kirschning and "
              "Jansen). Small below a few GHz, larger over a thick dielectric. A pair and "
              "coupled lines are solved without it. Off: the low-frequency values"),
        Param("df", "Df (loss tangent)", 0.02, when=_is("definition", "stackup")),
        Param("mask_um", "Soldermask thickness", 0.0, unit="um",
              when=_all(_is("definition", "stackup"), _is("structure", "microstrip")),
              help="0: bare trace in air"),
        Param("mask_er", "Soldermask Dk", 3.5,
              when=_all(_is("definition", "stackup"), _is("structure", "microstrip"))),
        Param("roughness_um", "Copper roughness (rms)", 1.0, unit="um",
              when=_is("definition", "stackup")),
        Param("l_nh_per_mm", "L", 0.33, unit="nH/mm", scale=1e-6, when=_is("definition", "rlgc")),
        Param("c_pf_per_mm", "C", 0.13, unit="pF/mm", scale=1e-9, when=_is("definition", "rlgc")),
        Param("lm_nh_per_mm", "Mutual L", 0.03, unit="nH/mm", scale=1e-6,
              when=_all(_is("definition", "rlgc"), _diff)),
        Param("cm_pf_per_mm", "Mutual C", 0.01, unit="pF/mm", scale=1e-9,
              when=_all(_is("definition", "rlgc"), _diff)),
        Param("r_ohm_per_mm", "R (DC)", 0.005, unit="ohm/mm", scale=1e3,
              when=_is("definition", "rlgc")),
        Param("rs_ohm_per_mm", "Rs (skin, at 1 GHz)", 0.02, unit="ohm/mm", scale=1e3,
              when=_is("definition", "rlgc"), help="Skin-effect resistance at 1 GHz; "
              "scales as sqrt(f)"),
        Param("tand", "Loss tangent", 0.0, when=_is("definition", "rlgc")),
        Param("sparam_file", "Touchstone file", "", "file", when=_is("definition", "touchstone")),
        Param("port_map", "Port order", "", "text", when=_is("definition", "touchstone"),
              help="Touchstone port numbers for a, b (single) or a.p, a.n, b.p, b.n "
              "(pair). Blank: 1,2 / 1,2,3,4 (ports 1, 2 at end a)"),
    ),
    "coupled": (
        Param("n_lines", "Lines", 2, "int", minimum=2,
              help="Single-ended conductors side by side (2 to 8). Pins a1..aN at one end, "
              "b1..bN at the other; a pair is two of them (wire its legs)"),
        Param("definition", "Defined by", "simple", "choice",
              choices=("simple", "stackup", "rlgc")),
        Param("length_mm", "Coupled length", 100.0, unit="mm", scale=1e-3),
        Param("z0_ohm", "Impedance Z0 (each)", 50.0, unit="ohm",
              when=_is("definition", "simple")),
        Param("eps_eff", "Effective Dk", 3.6, when=_is("definition", "simple")),
        Param("next_pct", "Near-end crosstalk Kb", 3.0, unit="%",
              when=_is("definition", "simple"),
              help="Backward (NEXT) coefficient between neighbours, (kL + kC) / 4: the "
              "share of an aggressor's step seen at the victim's near end on a long, "
              "matched line. Homogeneous (stripline-like): no far-end crosstalk"),
        Param("loss_db_per_mm", "Loss", 0.0, unit="dB/mm", when=_is("definition", "simple")),
        Param("loss_at_ghz", "Loss quoted at", 1.0, unit="GHz", scale=1e9,
              when=_is("definition", "simple")),
        _BOARD_LAYER,
        Param("structure", "Structure", "microstrip", "choice",
              choices=("microstrip", "stripline"), when=_is("definition", "stackup")),
        Param("width_mm", "Trace width", 0.15, unit="mm", when=_is("definition", "stackup")),
        Param("spacing_mm", "Spacing (edge to edge)", 0.2, unit="mm",
              when=_is("definition", "stackup")),
        *_separate_dimensions(),
        Param("thickness_um", "Copper thickness", 35.0, unit="um",
              when=_is("definition", "stackup")),
        Param("height_mm", "Dielectric to the plane", 0.1, unit="mm",
              when=_is("definition", "stackup")),
        Param("height2_mm", "Dielectric to the other plane", 0.1, unit="mm",
              when=_all(_is("definition", "stackup"), _is("structure", "stripline"))),
        Param("er", "Dk", 4.2, when=_is("definition", "stackup")),
        Param("df", "Df (loss tangent)", 0.02, when=_is("definition", "stackup")),
        Param("mask_um", "Soldermask thickness", 0.0, unit="um",
              when=_all(_is("definition", "stackup"), _is("structure", "microstrip"))),
        Param("mask_er", "Soldermask Dk", 3.5,
              when=_all(_is("definition", "stackup"), _is("structure", "microstrip"))),
        Param("roughness_um", "Copper roughness (rms)", 1.0, unit="um",
              when=_is("definition", "stackup")),
        Param("l_matrix", "L matrix (nH/mm)", "0.33 0.03; 0.03 0.33", "text",
              when=_is("definition", "rlgc"),
              help="Rows separated by ';', N x N, symmetric"),
        Param("c_matrix", "C matrix (pF/mm)", "0.13 -0.01; -0.01 0.13", "text",
              when=_is("definition", "rlgc"),
              help="Maxwell form (off-diagonals negative); positive off-diagonals are "
              "taken as mutual capacitances"),
        Param("r_ohm_per_mm", "R (DC, each)", 0.005, unit="ohm/mm", scale=1e3,
              when=_is("definition", "rlgc")),
        Param("rs_ohm_per_mm", "Rs (skin, at 1 GHz)", 0.02, unit="ohm/mm", scale=1e3,
              when=_is("definition", "rlgc")),
        Param("tand", "Loss tangent", 0.0, when=_is("definition", "rlgc")),
    ),
    "via": (
        Param("diff", "Differential pair", False, "bool",
              help="One barrel per leg, with no coupling between the two"),
        Param("definition", "Defined by", "geometry", "choice",
              choices=("geometry", "impedance")),
        Param("length_mm", "Length between the two layers", 1.6, unit="mm", scale=1e-3,
              help="The part of the barrel the signal travels: the height from the layer "
              "of pin a to the layer of pin b"),
        Param("stub_a_mm", "Stub beyond a", 0.0, unit="mm", scale=1e-3,
              help="Unused barrel past the layer of pin a, left open. 0: none"),
        Param("stub_b_mm", "Stub beyond b", 0.0, unit="mm", scale=1e-3,
              help="Unused barrel past the layer of pin b, left open. 0: none, or "
              "back-drilled away"),
        Param("drill_mm", "Drilled hole diameter", 0.3, unit="mm",
              when=_is("definition", "geometry")),
        Param("antipad_mm", "Antipad diameter", 0.9, unit="mm",
              when=_is("definition", "geometry"),
              help="The clearance hole in the planes the via passes through"),
        Param("z0_ohm", "Barrel impedance Z0", 35.0, unit="ohm",
              when=_is("definition", "impedance"), help="For a pair: of each leg"),
        Param("er", "Dk", 4.2, help="Of the board material around the barrel"),
    ),
    "resistor": (Param("r_ohm", "Resistance", 33.0, unit="ohm"),),
    "capacitor": (
        Param("c_pf", "Capacitance", 100000.0, unit="pF", scale=1e-12),
        Param("esr_ohm", "ESR", 0.01, unit="ohm"),
        Param("esl_nh", "ESL", 0.5, unit="nH", scale=1e-9),
    ),
    "inductor": (
        Param("l_nh", "Inductance", 10.0, unit="nH", scale=1e-9),
        Param("r_ohm", "Series resistance", 0.05, unit="ohm"),
    ),
    "termination": (
        Param("mode", "Termination", "ground", "choice",
              choices=("ground", "vtt", "thevenin", "rc", "diff", "split")),
        Param("r_ohm", "R", 50.0, unit="ohm",
              help="ground / vtt / rc: R to the rail; thevenin: R to Vcc; diff: across "
              "the pair; split: total across the pair (two halves, centre tap)"),
        Param("vtt_v", "Vtt", 1.65, unit="V", when=_is("mode", "vtt"), minimum=None),
        Param("r2_ohm", "R to ground", 50.0, unit="ohm", when=_is("mode", "thevenin")),
        Param("vcc_v", "Vcc", 3.3, unit="V", when=_is("mode", "thevenin"), minimum=None),
        Param("c_pf", "C", 100.0, unit="pF", scale=1e-12, when=_is("mode", "rc", "split"),
              help="rc: in series with R to ground; split: centre tap to ground"),
    ),
    "nport": (
        Param("sparam_file", "Touchstone file", "", "file"),
        Param("n_ports", "Ports (when no file)", 2, "int", minimum=1),
    ),
    "pdn": (
        Param("pdn_file", "PDN Touchstone", "", "file",
              help="Select one shared impedance network. Keep the FYPA .ports.json beside it."),
        Param("voltage_v", "Nominal voltage", 1.0, unit="V",
              help="Supply voltage shared by all ports. Enter a positive voltage."),
        Param("terminations", "Unused ports", "", "text",
              help="Unused ports are open by default. Enter resistances in ohms, "
                   "for example 2=50, 3=short. Only set ports without a supply rail."),
    ),
    "rail": (
        Param("pdn_group", "Shared PDN", "", "text",
              help="Select a Multiport PDN to share impedance with other rails. "
                   "Choose Independent to use a separate source."),
        Param("voltage_v", "Rail voltage", 0.0, unit="V",
              help="Zero uses the shared PDN nominal voltage, or the first buffer's "
                   "reference voltage for an independent rail."),
        Param("r_vdd_mohm", "Power path R", 0.0, unit="mohm", scale=1e-3,
              help="Series resistance from the supply to the buffers' power node "
              "(package and board)"),
        Param("l_vdd_nh", "Power path L", 0.0, unit="nH", scale=1e-9,
              help="Series inductance of that path (bond wires, package pins, vias)"),
        Param("r_vss_mohm", "Ground path R", 0.0, unit="mohm", scale=1e-3,
              help="Series resistance from the buffers' ground node to board ground"),
        Param("l_vss_nh", "Ground path L", 0.0, unit="nH", scale=1e-9),
        Param("c_decap_nf", "Decoupling C", 0.0, unit="nF", scale=1e-9,
              help="Capacitance between the buffers' power and ground nodes (on-die or "
              "in-package decoupling). 0: none"),
        Param("esr_mohm", "Decoupling ESR", 10.0, unit="mohm", scale=1e-3),
        Param("esl_nh", "Decoupling ESL", 0.0, unit="nH", scale=1e-9),
        Param("pdn_file", "PDN Touchstone", "", "file",
              when=lambda p: not p.get("pdn_group") or bool(p.get("pdn_file")),
              help="A rail's impedance as a Touchstone file (FYPA's export-z, or any "
              ".sNp): the self impedance at the port below is put in series with the "
              "power path. Keep FYPA's .ports.json beside it. Enter only extra path R, L "
              "and decoupling C here. Run to check for matching values. Blank: none"),
        Param("pdn_port", "PDN port", 1, "int", minimum=1,
              help="The Touchstone port at the part these buffers are in"),
        Param("limit_mv", "Rail noise limit", 0.0, unit="mV", scale=1e-3,
              help="Pass / fail limit on the worst excursion of either node from its "
              "supply value (droop, bounce). 0: no limit"),
        Param("compare_ideal", "Compare with ideal rails", True, "bool",
              help="Also run with ideal rails (Accurate engine) and list how much "
              "later the outputs on this rail switch"),
    ),
    "ground": (),
}

BLOCK_TYPES = tuple(_SPECS)
BLOCK_LABELS = {"driver": "Driver", "receiver": "Receiver", "tline": "Transmission line",
                "coupled": "Coupled lines", "via": "Via",
                "resistor": "Resistor", "capacitor": "Capacitor", "inductor": "Inductor",
                "termination": "Termination", "nport": "S-parameter block",
                "rail": "Supply rail", "pdn": "Multiport PDN", "ground": "Ground"}
_ID_PREFIX = {"driver": "U", "receiver": "U", "tline": "T", "coupled": "X", "via": "V",
              "resistor": "R",
              "capacitor": "C", "inductor": "L", "termination": "RT", "nport": "S",
              "rail": "VR", "pdn": "PDN", "ground": "GND"}


def param_specs(block_type: str) -> tuple[Param, ...]:
    return _SPECS[block_type]


def spec(block_type: str, key: str) -> Param:
    for p in _SPECS[block_type]:
        if p.key == key:
            return p
    raise KeyError(f"{block_type} has no parameter {key!r}")


def default_params(block_type: str) -> dict[str, Any]:
    return {p.key: p.default for p in _SPECS[block_type]}


# --- units ------------------------------------------------------------------------------

_LENGTH_M = {"m": 1.0, "mm": 1e-3, "um": 1e-6, "cm": 1e-2, "in": 0.0254, "inch": 0.0254,
             "mil": 25.4e-6, "mils": 25.4e-6, "thou": 25.4e-6, "ft": 0.3048}
_UNIT_RE = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([A-Za-zµμΩ/%]*)\s*$")


def coerce(p: Param, value: Any) -> Any:
    """*value* as parameter *p* stores it: a number in the key's unit, a
    bool, a choice. Strings with units are converted ("2 in" for a
    ``_mm`` key, "1.2ns" for a ``_ps`` key). Raises ValueError."""
    if p.kind == "bool":
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if p.kind == "choice":
        v = str(value)
        if v not in p.choices:
            raise ValueError(f"{p.label}: {v!r} is not one of {', '.join(p.choices)}")
        return v
    if p.kind in ("file", "text"):
        return "" if value is None else str(value)
    if p.rating and (value is None or isinstance(value, str) and not value.strip()):
        return p.default
    if isinstance(value, bool):
        raise ValueError(f"{p.label}: expected a number")
    if isinstance(value, (int, float)):
        out = float(value)
    else:
        out = _parse_with_unit(p, str(value))
    if not math.isfinite(out):
        raise ValueError(f"{p.label}: not a finite number")
    if p.minimum is not None and out < p.minimum:
        raise ValueError(f"{p.label}: must be at least {p.minimum:g} {p.unit}".rstrip())
    return int(round(out)) if p.kind == "int" else out


def _parse_with_unit(p: Param, text: str) -> float:
    m = _UNIT_RE.match(text.replace(",", ""))
    if m is None:
        raise ValueError(f"{p.label}: {text!r} is not a number")
    num, unit = float(m.group(1)), m.group(2)
    if not unit or unit == p.unit:
        return num
    if p.rating:
        base, expected = ("[Vv]", "a voltage") if p.unit == "V" else ("s", "a time")
        if not re.fullmatch(r"[fpnuµμmkKMGT]?" + base, unit):
            raise ValueError(f"{p.label}: expected {expected}")
    if p.unit == "mm" and unit.lower() in _LENGTH_M:
        return num * _LENGTH_M[unit.lower()] / 1e-3
    from fysa.units import parse_si_value
    try:
        si = parse_si_value(f"{m.group(1)}{unit}")
    except ValueError:
        si = None
    if si is None:
        # A unit we don't know with a prefix we do: "1.2ns" -> strip the base unit.
        stripped = re.sub(r"(s|Hz|F|H|V|ohm|Ω)$", "", unit)
        try:
            si = parse_si_value(f"{m.group(1)}{stripped}") if stripped != unit else None
        except ValueError:
            si = None
    if si is None:
        raise ValueError(f"{p.label}: unknown unit {unit!r}")
    return si / p.scale


def si(p: Param, value: Any) -> float:
    """A stored value in SI units."""
    return float(value) * p.scale


# --- the topology ------------------------------------------------------------------------

@dataclass
class Block:
    id: str
    type: str
    params: dict[str, Any] = field(default_factory=dict)
    pos: tuple[float, float] | None = None
    # Source copper, pins and cross-section. Independent of the editable
    # electrical parameters so a rename or a length change keeps its link.
    origin: dict[str, Any] = field(default_factory=dict)

    def board_nets(self, pin: str = "") -> tuple[str, ...]:
        """Original board net names, in electrical pin order, even on a mirrored block."""
        nets = self.origin.get("nets")
        if not isinstance(nets, list) or not all(isinstance(n, str) for n in nets):
            return ()
        if pin and len(nets) > 1:
            if self.type == "coupled":
                for i in range(len(nets)):
                    if pin in (f"a{i + 1}", f"b{i + 1}"):
                        return (nets[i],)
                return ()
            if self.type in ("resistor", "capacitor", "inductor") and pin in ("a", "b"):
                return (nets[0 if pin == "a" else 1],)
            if pin.endswith((".p", ".n")):
                return (nets[0 if pin.endswith(".p") else 1],)
        return tuple(nets)

    def p(self, key: str) -> Any:
        """A parameter's stored value (default when unset)."""
        if key in self.params:
            return self.params[key]
        return spec(self.type, key).default

    def si(self, key: str) -> float:
        return si(spec(self.type, key), self.p(key))

    @property
    def is_diff(self) -> bool:
        if self.type in ("driver", "receiver", "tline", "via"):
            return bool(self.p("diff"))
        if self.type == "termination":
            return self.p("mode") in ("diff", "split")
        return False

    def pins(self, n_ports: int | None = None) -> list[tuple[str, int]]:
        """``(pin name, width)``: width 2 is a differential pair."""
        w = 2 if self.is_diff else 1
        t = self.type
        if t == "driver":
            return [("out", w)]
        if t == "receiver":
            return [("in", w)]
        if t in ("tline", "via"):
            return [("a", w), ("b", w)]
        if t == "coupled":
            n = max(2, min(8, int(self.p("n_lines"))))
            return [(f"a{i + 1}", 1) for i in range(n)] + [(f"b{i + 1}", 1) for i in range(n)]
        if t in ("resistor", "capacitor", "inductor"):
            return [("a", 1), ("b", 1)]
        if t == "termination":
            return [("a", w)]
        if t == "nport":
            n = n_ports if n_ports is not None else int(self.p("n_ports"))
            return [(f"p{i + 1}", 1) for i in range(max(1, n))]
        if t == "pdn":
            # Each port is accessed via its assigned rail's vdd/vss pair.
            return []
        if t == "rail":
            return [("vdd", 1), ("vss", 1)]
        return [("g", 1)]


def physical_pins(pins: list[tuple[str, int]]) -> list[tuple[str, int]]:
    """Expand a block's logical ports into individual wire endpoints."""
    return [(name + suffix, 1) for name, width in pins
            for suffix in ((".p", ".n") if width == 2 else ("",))]


def port_ref(ref: str) -> str:
    """Strip only a leg suffix. Coupled channels such as X1.a2 stay distinct."""
    return ref[:-2] if ref.endswith((".p", ".n")) else ref


def mate_wire(a: str, b: str) -> tuple[str, str] | None:
    """The other wire of a straight-through pair, if this could be one."""
    if not a.endswith((".p", ".n")) or not b.endswith(a[-2:]):
        return None
    other = ".n" if a.endswith(".p") else ".p"
    return a[:-2] + other, b[:-2] + other


@dataclass
class Sweep:
    """Values for one numeric parameter, ``target`` = ``"BLOCK.key"``."""
    target: str
    values: list[float]

    @property
    def block(self) -> str:
        return self.target.split(".", 1)[0]

    @property
    def key(self) -> str:
        return self.target.split(".", 1)[1] if "." in self.target else ""


#: A file may also hold ``eye_mask`` (fysa.sim.eye_mask.MaskChoice.to_dict): the
#: mask its eyes are held to. Without it there is none.
DEFAULT_SETTINGS: dict[str, Any] = {
    "corner": "typ",              # typ | min | max | all
    "engine": "live",             # live | accurate
    "stimulus": {
        "kind": "prbs",           # prbs | clock | step | pattern
        "bit_rate_mbps": 800.0,   # prbs / pattern
        "prbs_order": 7,
        "n_bits": 127,
        "clock_mhz": 100.0,       # clock
        "duty_pct": 50.0,
        "pattern": "0110",        # pattern
        "window_ns": 0.0,         # step: 0 = automatic
    },
    "max_runs": 200,
    "samples_per_edge": 12,       # time step: samples on the fastest 10-90 % edge
    "max_samples": 131072,        # samples per pattern at most
    "ami_enabled": True,          # run IBIS-AMI libraries where blocks allow it
}


@dataclass
class Topology:
    name: str = "Untitled"
    blocks: list[Block] = field(default_factory=list)
    wires: list[tuple[str, str]] = field(default_factory=list)
    sweeps: list[Sweep] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(DEFAULT_SETTINGS))
    notes: str = ""
    #: the file this topology was read from / saved to (resolves relative paths)
    path: Path | None = None
    board_key: str = ""
    board_reference: Topology | None = None

    def keep_board_reference(self, board_key: str) -> None:
        """Capture the circuit once, without serialising waveforms or a nested history."""
        self.board_key = board_key
        self.board_reference = None
        self.board_reference = self.copy()

    # --- lookups -------------------------------------------------------------------

    def block(self, block_id: str) -> Block:
        for b in self.blocks:
            if b.id == block_id:
                return b
        raise KeyError(f"no block {block_id!r}")

    def has_block(self, block_id: str) -> bool:
        return any(b.id == block_id for b in self.blocks)

    def new_id(self, block_type: str) -> str:
        prefix = _ID_PREFIX.get(block_type, "X")
        used = {b.id for b in self.blocks}
        i = 1
        while f"{prefix}{i}" in used:
            i += 1
        return f"{prefix}{i}"

    def setting(self, key: str) -> Any:
        return self.settings.get(key, DEFAULT_SETTINGS.get(key))

    def stimulus(self) -> dict[str, Any]:
        out = dict(DEFAULT_SETTINGS["stimulus"])
        out.update(self.settings.get("stimulus") or {})
        return out

    def resolve(self, file_value: str) -> Path | None:
        """A stored file path as an absolute path (relative to this file)."""
        if not file_value:
            return None
        p = Path(file_value)
        if not p.is_absolute() and self.path is not None:
            p = self.path.parent / p
        return p

    # --- nets ------------------------------------------------------------------------

    def net_names(self) -> dict[str, str]:
        """The board nets each block (``"U2_3"``) and pin (``"U2_3.in"``) of an
        opened board circuit came from, by reference."""
        out = {}
        for b in self.blocks:
            if nets := b.board_nets():
                out[b.id] = " / ".join(nets)
                for pin, _w in [*b.pins(), *physical_pins(b.pins())]:
                    if own := b.board_nets(pin):
                        out[f"{b.id}.{pin}"] = " / ".join(own)
        return out

    def physical_wires(self) -> list[tuple[str, str]]:
        """Resolve pair shorthand without changing the saved connections.

        Leave unmatched endpoints intact so an incomplete drawing can still
        show the offending wire and let the user remove it.
        """
        pairs = {f"{b.id}.{pin}" for b in self.blocks if b.is_diff
                 for pin, width in b.pins() if width == 2}
        return [(a + suffix, c + suffix) for a, c in self.wires
                for suffix in ((".p", ".n") if a in pairs and c in pairs else ("",))]

    def nets(self) -> list[list[str]]:
        """Connected pin groups (``"BLOCK.pin"`` or ``"BLOCK.pin.leg"``), in
        wire order; every pin of every block appears in exactly one."""
        parent: dict[str, str] = {}

        def find(x: str) -> str:
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for b in self.blocks:
            for pin, _w in physical_pins(self.pins_of(b)):
                find(f"{b.id}.{pin}")
        for a, c in self.physical_wires():
            ra, rc = find(a), find(c)
            if ra != rc:
                parent[ra] = rc
        groups: dict[str, list[str]] = {}
        for x in list(parent):
            groups.setdefault(find(x), []).append(x)
        return list(groups.values())

    def pins_of(self, b: Block) -> list[tuple[str, int]]:
        if b.type == "nport":
            n = self.nport_count(b)
            return b.pins(n)
        return b.pins()

    def nport_count(self, b: Block) -> int:
        f = self.resolve(b.p("sparam_file"))
        if f is not None:
            m = re.search(r"\.s(\d+)p$", f.name, re.IGNORECASE)
            if m:
                return int(m.group(1))
        return int(b.p("n_ports"))

    # --- validation ----------------------------------------------------------------

    def problems(self) -> list[str]:
        """What stops this topology simulating, as sentences."""
        out: list[str] = []
        ids = [b.id for b in self.blocks]
        groups = {b.id for b in self.blocks if b.type == "pdn"}
        mapped: dict[tuple[str, int], str] = {}
        for d in sorted(i for i, count in Counter(ids).items() if count > 1):
            out.append(f"Two blocks are called {d}.")
        for b in self.blocks:
            if b.type not in _SPECS:
                out.append(f"{b.id}: unknown block type {b.type!r}.")
                continue
            params = {**default_params(b.type), **b.params}
            checked = {}
            for p in _SPECS[b.type]:
                if not p.applies(params):
                    continue
                try:
                    checked[p.key] = coerce(p, b.p(p.key))
                except ValueError as e:
                    out.append(f"{b.id}: {e}")
            if b.type == "receiver":
                low, high = checked.get("vin_min_v"), checked.get("vin_max_v")
                if low is not None and high is not None and low >= high:
                    out.append(f"{b.id}: VIN min must be below VIN max. "
                               "Clear either field to disable that limit.")
            if b.type in ("driver", "receiver") and b.p("source") == "ibis":
                if not b.p("ibis_file") or not b.p("ibis_model"):
                    out.append(f"{b.id}: choose an IBIS file and model, or set Model to ideal.")
                elif not (self.resolve(b.p("ibis_file")) or Path()).exists():
                    out.append(f"{b.id}: IBIS file not found: {b.p('ibis_file')}")
            if b.type == "tline" and b.p("definition") == "touchstone":
                f = self.resolve(b.p("sparam_file"))
                if f is None or not f.exists():
                    out.append(f"{b.id}: Touchstone file not found: {b.p('sparam_file')!r}")
            if (b.type == "tline" and b.p("definition") == "simple" and b.is_diff
                    and float(b.p("zcomm_ohm")) <= float(b.p("zdiff_ohm")) / 4):
                out.append(f"{b.id}: common-mode impedance must exceed Zdiff / 4 "
                           f"({float(b.p('zdiff_ohm')) / 4:g} ohm).")
            if b.type in ("tline", "coupled") and b.p("definition") == "stackup":
                if checked.get("er", 1) < 1:
                    out.append(f"{b.id}: Dk must be at least 1.")
                for key, value in checked.items():
                    if value == 0 and key.startswith(("width", "height", "gap", "spacing",
                                                     "thickness")):
                        out.append(f"{b.id}: {spec(b.type, key).label} must be above zero.")
                if checked.get("mask_um", 0) > 0 and checked.get("mask_er", 1) < 1:
                    out.append(f"{b.id}: soldermask Dk must be at least 1.")
            if b.type == "via":
                if checked.get("length_mm") == 0:
                    out.append(f"{b.id}: the length between the two layers must be above 0.")
                if checked.get("drill_mm") == 0:
                    out.append(f"{b.id}: the drilled hole must be above 0.")
                elif checked.get("antipad_mm", math.inf) <= checked.get("drill_mm", 0.0):
                    out.append(f"{b.id}: the antipad must be wider than the drilled hole.")
                if checked.get("z0_ohm") == 0:
                    out.append(f"{b.id}: the barrel impedance must be above 0.")
                if checked.get("er", 1.0) < 1:
                    out.append(f"{b.id}: Dk must be at least 1.")
            if b.type == "coupled":
                n = int(b.p("n_lines"))
                if not 2 <= n <= 8:
                    out.append(f"{b.id}: 2 to 8 coupled lines.")
                elif b.p("definition") == "rlgc":
                    from fysa.prelayout.lines import parse_matrix
                    for key in ("l_matrix", "c_matrix"):
                        try:
                            parse_matrix(str(b.p(key)), n)
                        except ValueError as e:
                            out.append(f"{b.id}: {spec(b.type, key).label}: {e}")
                elif b.p("definition") == "simple" and not 0 <= float(b.p("next_pct")) < 25:
                    out.append(f"{b.id}: Kb must be between 0 and 25 %.")
            if b.type == "nport":
                f = self.resolve(b.p("sparam_file"))
                if f is None or not f.exists():
                    out.append(f"{b.id}: Touchstone file not found: {b.p('sparam_file')!r}")
            if b.type == "driver" and b.p("source") == "ibis" and str(b.p("rail")).strip():
                rail = str(b.p("rail")).strip()
                if not any(r.id == rail and r.type == "rail" for r in self.blocks):
                    out.append(f"{b.id}: there is no supply rail block called {rail}.")
            if b.type == "pdn" and checked.get("voltage_v") == 0:
                out.append(f"{b.id}: the nominal voltage must be positive.")
            if b.type == "rail" and (group := str(b.p("pdn_group")).strip()):
                if b.p("pdn_file"):
                    out.append(f"{b.id}: clear the independent PDN file before using {group}.")
                if group not in groups:
                    out.append(f"{b.id}: there is no Multiport PDN called {group}.")
                elif "pdn_port" in checked:
                    port = checked["pdn_port"]
                    owner = mapped.setdefault((group, port), b.id)
                    if owner != b.id:
                        out.append(f"{b.id}: {group} port {port} already feeds {owner}. "
                                   "Assign drivers at the same port to one supply rail.")
            elif b.type == "pdn" or (b.type == "rail" and b.p("pdn_file")):
                f = self.resolve(b.p("pdn_file"))
                if f is None or not f.is_file():
                    out.append(f"{b.id}: PDN Touchstone file not found: {b.p('pdn_file')!r}")
        widths: dict[str, int] = {}
        for b in self.blocks:
            if b.type in _SPECS:
                for pin, w in self.pins_of(b):
                    widths[f"{b.id}.{pin}"] = w
        for a, c in self.wires:
            wa, wc = self._pin_width(a, widths), self._pin_width(c, widths)
            if wa is None or wc is None:
                bad = a if wa is None else c
                out.append(f"Wire {a} - {c}: there is no pin {bad}.")
            elif wa != wc:
                out.append(f"Wire {a} - {c} joins a pair to a single-ended pin. "
                           "Match the pin types or connect one leg (.p / .n) of the pair.")
        if not any(b.type == "driver" and b.p("enabled") for b in self.blocks):
            out.append("There is no driving driver.")
        for sw in self.sweeps:
            if not self.has_block(sw.block):
                out.append(f"Sweep {sw.target}: no block {sw.block}.")
                continue
            b = self.block(sw.block)
            try:
                p = spec(b.type, sw.key)
            except KeyError:
                out.append(f"Sweep {sw.target}: {b.type} has no parameter {sw.key!r}.")
                continue
            if p.rating:
                out.append(f"Sweep {sw.target}: receiver limits apply to every run.")
            elif not p.sweepable:
                out.append(f"Sweep {sw.target}: {p.label} is not a number.")
            elif not sw.values:
                out.append(f"Sweep {sw.target}: no values.")
        return out

    @staticmethod
    def _pin_width(ref: str, widths: dict[str, int]) -> int | None:
        if ref in widths:
            return widths[ref]
        base, _, leg = ref.rpartition(".")
        if leg in ("p", "n") and widths.get(base) == 2:
            return 1
        return None

    # --- editing helpers --------------------------------------------------------------

    def add_block(self, block_type: str, pos: tuple[float, float] | None = None,
                  params: dict[str, Any] | None = None, block_id: str | None = None) -> Block:
        b = Block(block_id or self.new_id(block_type), block_type,
                  dict(params or {}), pos)
        self.blocks.append(b)
        return b

    def remove_block(self, block_id: str) -> None:
        self.blocks = [b for b in self.blocks if b.id != block_id]
        self.wires = [(a, c) for a, c in self.wires
                      if a.split(".")[0] != block_id and c.split(".")[0] != block_id]
        self.sweeps = [s for s in self.sweeps if s.block != block_id]

    def rename_block(self, old: str, new: str) -> None:
        if old == new:
            return
        if self.has_block(new):
            raise ValueError(f"there is already a block {new}")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", new):
            raise ValueError("a block name is letters, digits and _")
        self.block(old).id = new

        def ren(ref: str) -> str:
            head, dot, rest = ref.partition(".")
            return f"{new}{dot}{rest}" if head == old else ref
        self.wires = [(ren(a), ren(c)) for a, c in self.wires]
        for s in self.sweeps:
            s.target = ren(s.target)
        for b in self.blocks:
            # Drivers name their supply rail block.
            if b.type == "driver" and b.params.get("rail") == old:
                b.params["rail"] = new
            if b.type == "rail" and b.params.get("pdn_group") == old:
                b.params["pdn_group"] = new

    def connect(self, a: str, c: str) -> None:
        if a == c or (a, c) in self.wires or (c, a) in self.wires:
            return
        # A leg already included in a whole-port connection is not a tap.
        if mate_wire(a, c):
            if (a[:-2], c[:-2]) in self.wires or (c[:-2], a[:-2]) in self.wires:
                return
        elif port_ref(a) == a and port_ref(c) == c:
            # Completing a partial pair via the whole-port shortcut replaces
            # only direct P-P and N-N wires, leaving any taps intact.
            for suffix in (".p", ".n"):
                edge = (a + suffix, c + suffix)
                if edge in self.wires:
                    self.wires.remove(edge)
                if edge[::-1] in self.wires:
                    self.wires.remove(edge[::-1])
        self.wires.append((a, c))

    def disconnect(self, a: str, c: str) -> None:
        """Remove a drawn wire, preserving the other leg of a stored pair."""
        mate = mate_wire(a, c)
        kept = []
        for left, right in self.wires:
            if (left, right) in ((a, c), (c, a)):
                continue
            if mate and (left, right) in ((a[:-2], c[:-2]), (c[:-2], a[:-2])):
                kept.append(mate if left == a[:-2] else mate[::-1])
            else:
                kept.append((left, right))
        self.wires = kept

    def drop_dangling_wires(self) -> None:
        """Drop removed ports, but never silently lose a pair on a mode change.

        If both legs were drawn by hand, a whole pair can follow the same
        conversion as a compact wire. Independent routes stay visibly invalid
        until the user reconnects them or restores differential mode.
        """
        widths: dict[str, int] = {}
        for b in self.blocks:
            for pin, w in self.pins_of(b):
                widths[f"{b.id}.{pin}"] = w
        edges = set(self.wires)
        kept = []
        for a, c in self.wires:
            if port_ref(a) not in widths or port_ref(c) not in widths:
                continue
            mate = mate_wire(a, c)
            if (mate and (widths[port_ref(a)] == 1 or widths[port_ref(c)] == 1)
                    and (mate in edges or mate[::-1] in edges)):
                if a.endswith(".p"):
                    kept.append((port_ref(a), port_ref(c)))
            else:
                kept.append((a, c))
        self.wires = kept

    # --- JSON ------------------------------------------------------------------------

    def to_dict(self, *, relative_to: Path | None = None) -> dict[str, Any]:
        base = relative_to or (self.path.parent if self.path is not None else None)
        blocks = []
        for b in self.blocks:
            params = {}
            for k, v in b.params.items():
                try:
                    p = spec(b.type, k)
                except KeyError:
                    params[k] = v
                    continue
                if p.kind == "file" and v and base is not None:
                    v = _relative(self.resolve(v) or Path(v), base)
                params[k] = v
            d: dict[str, Any] = {"id": b.id, "type": b.type, "params": params}
            if b.origin:
                d["origin"] = copy.deepcopy(b.origin)
            if b.pos is not None:
                d["pos"] = [round(b.pos[0], 1), round(b.pos[1], 1)]
            blocks.append(d)
        return {
            "format": FORMAT, "version": VERSION, "name": self.name,
            "notes": self.notes,
            **({"board_key": self.board_key} if self.board_key else {}),
            **({"board_reference": self.board_reference.to_dict(relative_to=base)}
               if self.board_reference is not None else {}),
            "settings": copy.deepcopy(self.settings),
            "blocks": blocks,
            "wires": [list(w) for w in self.wires],
            "sweeps": [{"target": s.target, "values": list(s.values)} for s in self.sweeps],
        }

    def to_json(self, *, relative_to: Path | None = None) -> str:
        return json.dumps(self.to_dict(relative_to=relative_to), indent=2)

    @classmethod
    def from_dict(cls, d: dict[str, Any], path: Path | None = None) -> Topology:
        if not isinstance(d, dict):
            raise ValueError("an SI Lab file holds one JSON object")
        if d.get("format", FORMAT) != FORMAT:
            raise ValueError(f"not an SI Lab file (format {d.get('format')!r})")
        if int(d.get("version", VERSION)) > VERSION:
            raise ValueError(f"written by a newer FYSA (version {d.get('version')}); "
                             "update FYSA to open it")
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        for k, v in (d.get("settings") or {}).items():
            if k == "stimulus" and isinstance(v, dict):
                settings["stimulus"].update(v)
            else:
                settings[k] = v
        topo = cls(name=str(d.get("name") or (path.stem if path else "Untitled")),
                   settings=settings, notes=str(d.get("notes") or ""), path=path)
        topo.board_key = str(d.get("board_key") or "")
        ref = d.get("board_reference")
        if ref is not None:
            if not isinstance(ref, dict) or "board_reference" in ref:
                raise ValueError("Invalid board reference in SI Lab file")
            topo.board_reference = cls.from_dict(ref, path)
        for raw in d.get("blocks") or []:
            btype = str(raw.get("type", ""))
            if btype not in _SPECS:
                raise ValueError(f"block {raw.get('id')!r}: unknown type {btype!r} "
                                 f"(types: {', '.join(BLOCK_TYPES)})")
            params: dict[str, Any] = {}
            for k, v in (raw.get("params") or {}).items():
                try:
                    p = spec(btype, k)
                except KeyError:
                    raise ValueError(f"block {raw.get('id')!r}: {btype} has no parameter "
                                     f"{k!r}") from None
                params[k] = coerce(p, v) if p.kind not in ("file", "text") else str(v)
            pos = raw.get("pos")
            origin = raw.get("origin", {})
            if not isinstance(origin, dict):
                raise ValueError(f"block {raw.get('id')!r}: invalid board origin")
            topo.blocks.append(Block(str(raw.get("id") or topo.new_id(btype)), btype, params,
                                     (float(pos[0]), float(pos[1])) if pos else None,
                                     copy.deepcopy(origin)))
        for w in d.get("wires") or []:
            if len(w) != 2:
                raise ValueError(f"a wire joins two pins: {w!r}")
            topo.wires.append((str(w[0]), str(w[1])))
        for net in d.get("nets") or []:
            pins = [str(x) for x in net]
            for a, c in zip(pins, pins[1:], strict=False):
                topo.wires.append((a, c))
        for s in d.get("sweeps") or []:
            topo.sweeps.append(Sweep(str(s.get("target", "")), sweep_values(s)))
        return topo

    @classmethod
    def load(cls, path: str | Path) -> Topology:
        p = Path(path)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise ValueError(f"{p.name} is not valid JSON: {e}") from None
        topo = cls.from_dict(data, p.resolve())
        for b in [*topo.blocks, *(topo.board_reference.blocks if topo.board_reference else ())]:
            for k, v in b.params.items():
                if v and spec(b.type, k).kind == "file":
                    refuse_other_share(str(v), p)
        if any(b.pos is None for b in topo.blocks):
            auto_layout(topo, only_missing=True)
        return topo

    def save(self, path: str | Path | None = None) -> Path:
        p = Path(path) if path is not None else self.path
        if p is None:
            raise ValueError("no file to save to")
        p = p.resolve()
        text = self.to_json(relative_to=p.parent)
        write_text(p, text + "\n")
        # File params now resolve against the new folder: store them as written.
        for circuit in (self, self.board_reference):
            if circuit is None:
                continue
            for b in circuit.blocks:
                for k, v in list(b.params.items()):
                    try:
                        if spec(b.type, k).kind == "file" and v:
                            b.params[k] = _relative(circuit.resolve(v) or Path(v), p.parent)
                    except KeyError:
                        pass
            circuit.path = p
        return p

    def copy(self) -> Topology:
        t = Topology.from_dict(json.loads(self.to_json()), self.path)
        for b, src in zip(t.blocks, self.blocks, strict=True):
            b.pos = src.pos
        return t


def _relative(p: Path, base: Path) -> str:
    try:
        return p.resolve().relative_to(base.resolve()).as_posix()
    except (ValueError, OSError):
        return str(p)


def sweep_values(s: dict[str, Any]) -> list[float]:
    """A sweep's values: ``values``, or ``start``/``stop``/``points``
    (linear; ``"log": true`` for log spacing)."""
    if s.get("values") is not None:
        return [float(v) for v in s["values"]]
    start, stop = float(s.get("start", 0)), float(s.get("stop", 0))
    n = max(1, int(s.get("points", 2)))
    if n == 1:
        return [start]
    if s.get("log") and start > 0 and stop > 0:
        r = (stop / start) ** (1.0 / (n - 1))
        return [start * r ** i for i in range(n)]
    return [start + (stop - start) * i / (n - 1) for i in range(n)]


# --- layout ---------------------------------------------------------------------------

GRID = 20.0
COL_STEP = 200.0
ROW_STEP = 160.0


def bundle_pitch(n: int) -> float:
    """Column pitch with space to fan out the outer conductors of a bundle."""
    return COL_STEP + ((n - 1) // 2) * GRID


def _parallel_positions(topo: Topology) -> dict[str, tuple[float, float]]:
    """Centre shared symbols between independent, possibly unequal runs.

    Walk each conductor from its driver. Pair and coupled sections
    must occur on all paths in the same order. Branches and unrelated parts
    are left to the general layout.
    """
    starts = [f"{b.id}.{pin}" for b in topo.blocks if b.type == "driver"
              for pin, _ in physical_pins(b.pins())]
    n = len(starts)
    if not 2 <= n <= 8:
        return {}
    blocks = {b.id: b for b in topo.blocks}
    shared = {b.id: 2 if b.is_diff else b.p("n_lines")
              for b in topo.blocks if b.is_diff or b.type == "coupled"}
    if not shared or set(shared.values()) != {n}:
        return {}
    links: dict[str, str] = {}
    for a, c in topo.physical_wires():
        if a in links or c in links:
            return {}
        links[a], links[c] = c, a

    def follow(start: str) -> dict[str, str]:
        path: dict[str, str] = {}
        ref = start
        while ref:
            name, _, pin = ref.partition(".")
            if name in path or name not in blocks:
                return {}
            path[name] = pin
            if ref != start:
                if blocks[name].type in ("receiver", "termination"):
                    break
                # Imported lines or series parts can face either way.
                if not pin.startswith(("a", "b")):
                    return {}
                ref = name + (".b" if pin.startswith("a") else ".a") + pin[1:]
            ref = links.get(ref, "")
        return path

    runs = [follow(start) for start in starts]
    common = [k for k in runs[0] if k in shared]
    if len(common) != len(shared) or any([k for k in run if k in shared] != common for run in runs):
        return {}
    # Opposite-direction neighbours need a driver on each side, even when
    # there is just one coupled section and both paths visit it in order.
    if any(len({run[k][:1] for run in runs}) != 1 for k in common):
        return {}
    # P before N, or channel 1 through N, independent of block or wire order.
    pins = physical_pins(blocks[common[0]].pins())
    order = {pin: i % n for i, (pin, _) in enumerate(pins)}
    paths = {order.get(run[common[0]]): iter(run) for run in runs}
    if paths.keys() != set(range(n)):
        return {}

    # Expand each split to a full row pitch so titles and values stay clear.
    # Rejoin after the longer run, even if the other leg is a direct wire.
    pos: dict[str, tuple[float, float]] = {}
    x = 0.0
    centre = (n - 2) * GRID   # additional coupled conductors have a two-grid pitch
    pitch = bundle_pitch(n)
    for end in [*common, None]:
        next_x = x
        for i in range(n):
            row = centre + (i - (n - 1) / 2) * ROW_STEP
            col = x
            for name in paths[i]:
                if name == end:
                    break
                if name in pos:
                    return {}
                pos[name] = (col, row)
                col += pitch
            next_x = max(next_x, col)
        if end is not None:
            pos[end] = (next_x, 0.0)
            x = next_x + pitch
    return pos if len(pos) == len(topo.blocks) else {}


def _bus_positions(topo: Topology) -> dict[str, tuple[float, float]]:
    """Keep a regular bus on one row, its receiver drops on a second.

    A drop is a receiver, optionally preceded by a stub. Follow pin direction
    through each junction, independent of wire order or component names. If
    the trunk is ambiguous, leave the whole drawing to the general layout.
    """
    kind = {b.id: b.type for b in topo.blocks}
    drivers = [k for k in kind if kind[k] == "driver"]
    if len(drivers) != 1 or sum(t == "receiver" for t in kind.values()) < 2:
        return {}
    paired = all(b.is_diff for b in topo.blocks)
    n_wires = len(topo.physical_wires()) if paired else len(topo.wires)
    if len(kind) != len(topo.blocks) or n_wires != (len(kind) - 1) * (2 if paired else 1):
        return {}
    if set(kind.values()) - {"driver", "tline", "via", "receiver", "termination", "resistor",
                             "capacitor", "inductor"}:
        return {}

    outputs: dict[str, list[str]] = {}
    for net in topo.nets():
        sources = []
        sinks = []
        for ref in net:
            name, _, pin = ref.partition(".")
            if name not in kind:
                return {}
            if paired:
                pin = pin.partition(".")[0]
            if pin in ("out", "b"):
                sources.append(name)
            elif pin in ("in", "a"):
                sinks.append(name)
            else:
                return {}
        if len(sources) != 1 or not sinks:
            return {}
        if sources[0] in outputs and set(outputs[sources[0]]) != set(sinks):
            return {}     # the two legs don't have matching taps
        outputs[sources[0]] = sinks

    # Each tap needs enough horizontal space for its stub, receiver and
    # margin badge before the next vertical wire descends from the trunk.
    pitch = 10 * GRID
    stub_pitch = 20 * GRID
    drop_y = ROW_STEP + GRID if paired else ROW_STEP
    pos: dict[str, tuple[float, float]] = {}
    current = drivers[0]
    x = 0.0
    while current not in pos:
        pos[current] = (x, 0.0)
        children = outputs.get(current, [])
        direct = [k for k in children if kind[k] == "receiver"]
        stubs = [k for k in children if kind[k] == "tline" and len(outputs.get(k, [])) == 1
                 and kind[outputs[k][0]] == "receiver"]
        drop = direct or stubs
        trunk = [k for k in children if k not in drop]
        if len(drop) > 1 or len(trunk) > 1:
            return {}
        if drop:
            pos[drop[0]] = (x + pitch, drop_y)
            if not direct:
                pos[outputs[drop[0]][0]] = (x + 2 * pitch, drop_y)
        if not trunk:
            return pos if len(pos) == len(kind) else {}
        current = trunk[0]
        x += stub_pitch if drop and not direct else pitch
    return {}


def auto_layout(topo: Topology, *, only_missing: bool = False) -> None:
    """Align split pairs, regular buses and channels of coupled lines.
    Otherwise grow a tree from the drivers. Each block goes one column
    right of its parent. The longest branch continues along its parent's
    row and others start new rows below. Ground symbols sit under their block."""
    from fysa.prelayout.layout import channel_positions
    structured = _parallel_positions(topo) or _bus_positions(topo) or channel_positions(topo)
    if structured:
        for b in topo.blocks:
            if not only_missing or b.pos is None:
                b.pos = structured[b.id]
        return
    adj: dict[str, list[str]] = {b.id: [] for b in topo.blocks}
    for a, c in topo.wires:
        ba, bc = a.split(".")[0], c.split(".")[0]
        if ba in adj and bc in adj and ba != bc:
            if bc not in adj[ba]:
                adj[ba].append(bc)
            if ba not in adj[bc]:
                adj[bc].append(ba)
    is_gnd = {b.id: b.type == "ground" for b in topo.blocks}
    roots = [b.id for b in topo.blocks if b.type == "driver"]
    # A spanning tree by breadth-first search from the drivers, then any
    # blocks not reached (each its own root).
    parent: dict[str, str | None] = {}

    def grow(starts: list[str]) -> None:
        queue = deque(starts)
        for s0 in starts:
            parent[s0] = None
        while queue:
            cur = queue.popleft()
            for nb in adj[cur]:
                if nb not in parent and not is_gnd[nb]:
                    parent[nb] = cur
                    queue.append(nb)
    # Every driver is a root (column 0), grown together; then anything not
    # reached from a driver.
    grow([r for r in roots if not is_gnd[r]])
    for b in topo.blocks:
        if b.id not in parent and not is_gnd[b.id]:
            grow([b.id])
    children: dict[str, list[str]] = {k: [] for k in parent}
    for k, p in parent.items():
        if p is not None:
            children[p].append(k)
    reach: dict[str, int] = {}

    # Parents entered the breadth-first traversal before their children.
    # Avoid recursion limits on boards with a long run of unmerged segments.
    for n in reversed(parent):
        reach[n] = 1 + max((reach[c] for c in children[n]), default=0)
    pos: dict[str, tuple[float, float]] = {}
    next_row = 0
    pending: list[tuple[str, int, int | None]] = [
        (k, 0, None) for k in reversed(parent) if parent[k] is None]
    while pending:
        n, col, row = pending.pop()
        if row is None:
            row = next_row
            next_row += 1
        pos[n] = (col * COL_STEP, row * ROW_STEP)
        kids = sorted(children[n], key=lambda c: -reach[c])
        if kids:
            # Place stubs first, then continue along the longest branch.
            pending.append((kids[0], col + 1, row))
            pending.extend((c, col + 1, None) for c in reversed(kids[1:]))
    for b in topo.blocks:
        if only_missing and b.pos is not None:
            continue
        if b.id in pos:
            b.pos = pos[b.id]
    for b in topo.blocks:
        if not is_gnd[b.id] or (only_missing and b.pos is not None):
            continue
        host = next(iter(adj[b.id]), None)
        hp = topo.block(host).pos if host else None
        b.pos = (hp[0] + 20.0, hp[1] + 100.0) if hp else (0.0, next_row * ROW_STEP)
