"""The checks, their limits, and where each limit comes from.

A limit is **sourced** when a published document gives the figure (or says
the thing is not allowed at all). A finding against a sourced limit is a
fail. Where a document only names the check, or FYSA chose the figure, the
source says so and the finding is a warning, until the user types a limit of
their own.

Sources, as written in the table:

* **TI SPRAAR7**: SPRAAR7J, High-Speed Interface Layout Guidelines. Written
  for TI processors and high-speed pairs; on other nets it is borrowed.
* **TI SLVA680**: SLVA680A, ESD Protection Layout Guide.
* **TI SWRA495**: SWRA495L, crystal selection and layout.
* **LearnEMC**: its EMC design guidelines and decoupling pages.
* **Telian**: D. Telian, "Fixing the Problem of Stubs", Signal Integrity
  Journal.
* **Ansys, HyperLynx, PollEx**: other tools' lists of checks. They name the
  check and give no figure.
"""
from __future__ import annotations

from dataclasses import dataclass

REFERENCE = "Signal reference"
CROSSTALK = "Crosstalk and spacing"
ROUTING = "Trace and via routing"
PAIRS = "Differential pairs"
POWER = "Power and ground"
PORTS = "Connectors, ESD and clocks"
GROUPS = (REFERENCE, CROSSTALK, ROUTING, PAIRS, POWER, PORTS)

FYSA = "FYSA's starting value, no published source"


@dataclass(frozen=True)
class Limit:
    key: str
    label: str
    #: None: not set, so what needs it is left unchecked until it is typed in.
    value: float | None
    unit: str
    source: str
    #: The figure itself is published (see the module docstring).
    sourced: bool = False


@dataclass(frozen=True)
class Rule:
    id: str
    group: str
    title: str
    #: What it flags, and on which nets.
    about: str
    #: What to do about it.
    advice: str
    limits: tuple[Limit, ...] = ()
    #: Where the rule itself comes from.
    source: str = ""
    #: The source allows none at all, so a finding with no figure is a fail.
    sourced: bool = False
    #: The tab that has the real figure ("" for none).
    tab: str = ""


def _own(key: str, label: str, value: float | None, unit: str) -> Limit:
    return Limit(key, label, value, unit, FYSA)


_RUN = _own("run", "Shorter runs are ignored", 5.0, "mm")
_BOTH = "Checked on high-speed pairs and critical nets."

RULES: tuple[Rule, ...] = (
    # --- signal reference -------------------------------------------------------------
    Rule("S1", REFERENCE, "Crossing a split or gap",
         f"A trace passes over a gap in its reference copper, or from one supply's copper to "
         f"another's. {_BOTH}",
         "Route round the gap, close it, or put a capacitor across a split between two supplies "
         "beside the crossing.",
         (_own("gap", "Gaps up to this are ignored", 0.3, "mm"),),
         "TI SPRAAR7 2.4", True),
    Rule("S2", REFERENCE, "Changing reference",
         f"A via takes the signal to another reference plane with no ground via, or no capacitor "
         f"between the two planes, close by. {_BOTH}",
         "Add a ground via beside the signal via. Between a ground and a supply plane, add a "
         "capacitor between the two.",
         (Limit("via", "Ground via within", 5.08, "mm", "TI SPRAAR7 2.4 (200 mil)", True),
          _own("cap", "Capacitor within", 5.0, "mm")), "TI SPRAAR7 2.4", True),
    Rule("S3", REFERENCE, "Near the edge of the reference",
         f"A trace runs along the edge of the copper under it, too close to it. {_BOTH}",
         "Move the trace in from the edge, or extend the copper.",
         (Limit("height", "Distance to the edge, critical nets", 2.0, "× height",
                "LearnEMC (written for the board's edge)", True),
          Limit("pair", "Distance to the edge, high-speed pairs", 2.29, "mm",
                "TI SPRAAR7 3.2 (90 mil)", True)), "LearnEMC; TI SPRAAR7 3.2", True),
    Rule("S4", REFERENCE, "Close to a hole in the reference",
         f"A trace runs beside a void or a row of via clearances in the copper under it. The "
         f"clearances of its own vias don't count. {_BOTH}",
         "Move the trace away from the hole, or make the clearances smaller.",
         (Limit("width", "Distance to the hole", 1.5, "× trace width", "TI SPRAAR7 3.2", True),
          _own("run", "Shorter stretches are ignored", 1.0, "mm")), "TI SPRAAR7 3.2", True),
    Rule("S5", REFERENCE, "Missing reference",
         f"Too little ground or supply copper on the layers beside the trace's own. {_BOTH}",
         "Fill the layer beside the trace with ground.",
         (_own("cover", "Length with copper beside it, at least", 90.0, "%"),
          _own("run", "Less than this missing is ignored", 1.0, "mm")), tab="Impedance"),
    Rule("S6", REFERENCE, "Pair referenced to a supply",
         "A high-speed pair has supply copper beside its layer, and no ground.",
         "Reference the pair to ground.",
         (_own("run", "Shorter stretches are ignored", 1.0, "mm"),), "TI SPRAAR7 2.4", True),
    Rule("S8", REFERENCE, "Part over a split",
         "A chip sits across a gap in the plane below it.",
         "Move the split out from under the chip, or check that each signal leaves over its own "
         "plane.",
         (_own("share", "A part of the plane counts from this share of the chip's area", 15.0,
               "%"),), "HyperLynx names the check (IC Over Splits)"),
    Rule("S9", REFERENCE, "Via clearances joined into a slot",
         "The clearances of a row of vias or pins have merged and cut the plane, and a signal "
         "crosses the slot with no whole copper on its other side.",
         "Space the vias out, or make their clearances smaller, so copper runs between them.",
         (_own("slot", "Slot longer than", 5.0, "mm"),)),
    Rule("S10", REFERENCE, "Ground vias on one side of a pair",
         "A high-speed pair changes layer with ground vias beside one leg only.",
         "Place the ground vias in the same way on both sides of the pair.",
         (Limit("via", "Ground vias looked for within", 5.08, "mm",
                "TI SPRAAR7 2.4 (200 mil)", True),), "TI SPRAAR7 2.4", True),
    # --- crosstalk ----------------------------------------------------------------------
    Rule("X1", CROSSTALK, "Critical net beside a connector net",
         "A critical trace runs beside one that leaves the board through a connector.",
         "Space them out, or put them on layers with a plane between.",
         (Limit("height", "Spacing", 3.0, "× height", "LearnEMC, 3H spacing", True), _RUN),
         "Rule: Ansys. Figure: LearnEMC", True, "Coupling"),
    Rule("X2", CROSSTALK, "Single-ended spacing",
         "Two single-ended traces run too close together, at least one of them critical or "
         "sensitive. The traces between the same two parts are one finding.",
         "Space them out, or shorten the stretch they share.",
         (Limit("height", "Spacing", 3.0, "× height",
                "LearnEMC, 3H spacing (about -20 dB on microstrip)", True), _RUN),
         "LearnEMC", True, "Coupling"),
    Rule("X3", CROSSTALK, "Pair spacing",
         "Another trace runs too close to a high-speed pair.",
         "Space it away from the pair.",
         (Limit("pair", "To another pair", 5.0, "× trace width", "TI SPRAAR7 3.1", True),
          Limit("other", "To other traces", 0.76, "mm", "TI SPRAAR7 3.1 (30 mil)", True),
          Limit("clock", "To clocks", 1.27, "mm", "TI SPRAAR7 3.1 (50 mil)", True), _RUN),
         "TI SPRAAR7 3.1", True, "Coupling"),
    Rule("X4", CROSSTALK, "Parallel on neighbouring layers",
         "Two traces lie over each other along their length on neighbouring layers with no plane "
         "between, one of them critical, sensitive or in a pair.",
         "Route neighbouring signal layers at right angles.",
         (_own("overlap", "Overlap", 5.0, "mm"),), "Rule: TI SPRAAR7 table 3-1", tab="Coupling"),
    Rule("X5", CROSSTALK, "Estimated crosstalk",
         "FYSA's coupling estimate, added up along the net. The signals are those of the Coupling "
         "tab.",
         "See the Coupling tab for where it comes from, and Noise for the simulated figure.",
         (_own("swing", "Of the aggressor's swing", 5.0, "%"),), tab="Coupling"),
    Rule("X7", CROSSTALK, "Sensitive net near a switching node",
         "A sensitive trace runs near a converter's switch net or its inductor.",
         "Move the trace away, or put a ground plane between them.",
         (_own("gap", "Distance", 2.0, "mm"),), "Rule: TI SPRAAR7 3.2"),
    Rule("X8", CROSSTALK, "Trace under a crystal or magnetics",
         "A high-speed pair or critical trace passes under a crystal, inductor or transformer it "
         "is not connected to, with no plane between.",
         "Route round the part.", (), "TI SPRAAR7 3.2", True),
    Rule("X9", CROSSTALK, "Meander too tight",
         f"The legs of a length-matching meander couple to each other. {_BOTH}",
         "Open the meander up.",
         (_own("height", "Gap", 3.0, "× height"),
          _own("run", "Shorter legs are ignored", 1.0, "mm")),
         "PollEx names the check"),
    # --- routing --------------------------------------------------------------------------
    Rule("R1", ROUTING, "Exposed trace length",
         "The length of a critical single-ended net on the outer layers.",
         "Move the long part to an inner layer between planes.",
         (_own("edge", "Delay on the outer layers", 1 / 6, "× edge time"),),
         "Rule: Ansys"),
    Rule("R2", ROUTING, "Long net with no termination",
         "A critical single-ended net is long for its edge and has no resistor that could match "
         "it. A termination inside a chip can't be seen.",
         "Add a series resistor at the driver, or accept the finding if a chip terminates it.",
         (Limit("edge", "One-way delay", 0.5, "× edge time", "LearnEMC", True),
          _own("ohm", "Resistors up to this count as a termination", 200.0, "Ω")),
         "LearnEMC", True, "Signal Integrity"),
    Rule("R3", ROUTING, "Branch or stub",
         f"Copper leaves the main path to a pin, or to nowhere. {_BOTH}",
         "Route the net from pin to pin, and remove the branch.",
         (_own("edge", "Delay of the branch", 1 / 6, "× edge time"),), tab="Signal Integrity"),
    Rule("R4", ROUTING, "Via stub",
         "The part of a pair's via barrel past the last layer it uses.",
         "Use a layer further from the via's start, a blind via, or back-drilling.",
         (Limit("rate", "Stub, in inches: this divided by the rate in Gb/s", 0.3, "in·Gb/s",
                "Telian, Signal Integrity Journal (1.5 mm at 5 Gb/s)", True),
          Limit("stub", "One limit for every pair (empty: use the rate). TI SPRAAR7 3.6 asks for "
                "0.38 mm", None, "mm", "TI SPRAAR7 3.6 (15 mil)", True)),
         "Telian; TI SPRAAR7 3.6", True, "Signal Integrity"),
    Rule("R5", ROUTING, "Via count",
         "Many vias on one critical single-ended net. Pairs are judged on their Interfaces page.",
         "Plan the route with fewer layer changes.",
         (_own("vias", "Vias", 4.0, ""),)),
    Rule("R6", ROUTING, "Width changes",
         "A high-speed pair's trace changes width away from its pins.",
         "Keep one width on each layer.",
         (_own("pin", "Changes this close to a pin are ignored", 2.0, "mm"),),
         "TI SPRAAR7 3.2", True, "Impedance"),
    Rule("R7", ROUTING, "Impedance off target",
         "Length outside the target impedance of the net's class.",
         "Change the width, or the gap of a pair, on the layers the Impedance tab shows.",
         (_own("within", "Length on target, at least", 95.0, "%"),), tab="Impedance"),
    Rule("R8", ROUTING, "Tight bend",
         "A high-speed pair turns a corner that is too sharp.",
         "Use two 45° bends or an arc.",
         (Limit("angle", "Inside angle, at least", 135.0, "°", "TI SPRAAR7 3.11", True),),
         "TI SPRAAR7 3.11", True),
    Rule("R9", ROUTING, "Loose trace end",
         "A trace stops with no pad, via or copper at its end. Checked on every net.",
         "Remove the leftover trace, or finish it."),
    Rule("R10", ROUTING, "Via that goes nowhere",
         "A via joins copper on one layer only. Checked on every net.",
         "Remove the via, or connect it."),
    Rule("R11", ROUTING, "Loop in a signal",
         "A signal net's traces form a ring. Checked on every signal net.",
         "Remove one of the two ways round.",
         (_own("round", "Smaller loops are ignored (length round)", 3.0, "mm"),),
         "PollEx names the check (Net Loop)"),
    Rule("R12", ROUTING, "Test point on a pair",
         "A probe pad sits on a high-speed pair.",
         "Remove it, or test the pair at one of its ends.", (), "TI SPRAAR7 3.2", True),
    # --- pairs -------------------------------------------------------------------------------
    Rule("P1", PAIRS, "Leg matching",
         "The two legs of a pair differ in length. A pair with an Interfaces page is judged there.",
         "Add length to the shorter leg, close to where the mismatch arises.",
         (Limit("fast", "USB 3, SATA, PCIe and HDMI", 0.127, "mm",
                "TI SPRAAR7 appendix A (5 mil)", True),
          Limit("usb2", "USB 2", 1.27, "mm", "TI SPRAAR7 appendix A (50 mil)", True),
          _own("other", "Other pairs (empty: not checked)", None, "mm")),
         "TI SPRAAR7 appendix A", True, "Interfaces"),
    Rule("P3", PAIRS, "Legs split apart",
         "The legs of a pair stop running side by side, away from its pins.",
         "Keep the legs together up to the package.",
         (Limit("pin", "Allowed this close to a pin", 6.35, "mm", "TI SPRAAR7 3.3 (0.25 in)", True),
          _own("run", "Shorter stretches are ignored", 1.0, "mm")), "TI SPRAAR7 3.3", True,
         "Impedance"),
    Rule("P4", PAIRS, "Unequal vias", "One leg of a pair has more vias than the other.",
         "Give both legs the same vias.", (), "TI SPRAAR7 3.9", True),
    Rule("P5", PAIRS, "Series parts out of line",
         "The two legs' capacitors or resistors are not side by side.",
         "Line the two parts up across the pair.",
         (_own("offset", "Out of line by", 0.5, "mm"),), "Rule: TI SPRAAR7 3.10"),
    Rule("P6", PAIRS, "Something between the legs",
         "A via, pad or trace of another net sits between the two legs of a pair.",
         "Move it out from between the legs."),
    # --- power ---------------------------------------------------------------------------------
    Rule("G1", POWER, "Narrow supply or ground copper",
         "A thin neck joins two wide areas of a supply or ground, and no other layer joins them.",
         "Widen the neck, or join the areas on another layer.",
         (_own("width", "Neck narrower than", 0.5, "mm"),
          _own("ratio", "And than this share of the copper either side", 0.25, "×")),
         "HyperLynx names the check"),
    Rule("G2", POWER, "Supply pin with no capacitor",
         "A chip's supply has no capacitor to ground near the chip.",
         "Add a capacitor at the chip.",
         (Limit("count", "Capacitors per chip and supply, at least", 1.0, "", "LearnEMC", True),
          _own("near", "Near means within", 25.0, "mm")), "LearnEMC", True),
    Rule("G3", POWER, "Capacitor far from its pin",
         "The distance from a chip's supply pin to the nearest capacitor on that supply.",
         "Move the capacitor closer.",
         (Limit("far", "Distance", 10.2, "mm",
                "HyperLynx's example for one TI DDR supply (400 mil), not a general rule"),)),
    Rule("G4", POWER, "Trace from a capacitor to its via",
         "A decoupling capacitor reaches its plane through a trace.",
         "Put the via at the pad.",
         (_own("trace", "Trace longer than", 1.0, "mm"),), "Rule: LearnEMC"),
    Rule("G5", POWER, "Shared capacitor via",
         "A decoupling capacitor and a chip's pin reach the plane through the same via.",
         "Give each its own via.", (), "LearnEMC", True),
    Rule("G6", POWER, "No bulk capacitor",
         "A supply has no bulk capacitor, or less bulk than its small capacitors add up to.",
         "Add bulk capacitance to the supply.",
         (Limit("ratio", "Bulk, of the sum of the small ones", 1.0, "×", "LearnEMC", True),
          _own("bulk", "Bulk means at least", 4.7, "µF")), "LearnEMC", True),
    Rule("G7", POWER, "Ground pin on a trace",
         "A chip's ground pin reaches the plane through a trace.",
         "Put the via at the pin.",
         (_own("trace", "Trace longer than", 1.0, "mm"),), "Rule: LearnEMC"),
    Rule("G8", POWER, "Copper island",
         "A piece of copper joins no pad and no via. Checked on every net.",
         "Remove it, or join it to ground.",
         (_own("area", "Smaller pieces are ignored", 0.5, "mm²"),),
         "PollEx names the check (Stability Copper)"),
    Rule("G9", POWER, "Ground area held at one point",
         "A ground area reaches far beyond its last via to the plane.",
         "Add ground vias along the area and at its ends.",
         (_own("arm", "Reach, at the edge's knee frequency", 0.05, "× wavelength"),
          _own("area", "Smaller areas are ignored", 25.0, "mm²"))),
    # --- ports ----------------------------------------------------------------------------------
    Rule("E1", PORTS, "Interface chip far from its connector",
         "The chip at the other end of a connector's high-speed pair or critical net is far away.",
         "Place the chip by the connector.",
         (Limit("far", "Distance", 20.0, "mm", "LearnEMC (2 cm)", True),), "LearnEMC", True),
    Rule("E3", PORTS, "ESD part not first",
         "The net from a connector reaches another part before its ESD part.",
         "Put the ESD part between the connector and everything else.", (), "TI SLVA680 2.2", True),
    Rule("E4", PORTS, "Via before the ESD part",
         "A via sits between the connector and the ESD part.",
         "Keep that stretch on the connector's layer.", (), "TI SLVA680 2.3", True),
    Rule("E6", PORTS, "Sharp corner before the ESD part",
         "The trace turns sharply between the connector and the ESD part.",
         "Use bends of 45° or less there.",
         (Limit("turn", "Turn", 45.0, "°", "TI SLVA680 2.2", True),), "TI SLVA680 2.2", True),
    Rule("E7", PORTS, "Crystal far from its chip",
         "The trace from a crystal to its chip.",
         "Place the crystal by the chip.",
         (_own("trace", "Trace longer than", 10.0, "mm"),), "Rule: TI SWRA495"),
)

_BY_ID = {r.id: r for r in RULES}


def rule(rule_id: str) -> Rule:
    return _BY_ID[rule_id]
