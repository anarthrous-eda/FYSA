"""What each part is, from its designator, value and footprint. A first
guess: the user corrects it on the Board check tab."""
from __future__ import annotations

import re

from fysa.board import Board, Component

CONNECTOR = "connector"
CRYSTAL = "crystal"
ESD = "ESD part"
INDUCTOR = "inductor"
TRANSFORMER = "transformer"
CAPACITOR = "capacitor"
RESISTOR = "resistor"
TEST_POINT = "test point"
CHIP = "chip"
OTHER = "other"
KINDS = (CHIP, CONNECTOR, CRYSTAL, ESD, INDUCTOR, TRANSFORMER, CAPACITOR, RESISTOR, TEST_POINT,
         OTHER)

_BY_PREFIX = {
    "C": CAPACITOR, "R": RESISTOR, "RN": RESISTOR, "RA": RESISTOR, "L": INDUCTOR,
    "J": CONNECTOR, "P": CONNECTOR, "CN": CONNECTOR, "CON": CONNECTOR, "USB": CONNECTOR,
    "XA": CONNECTOR, "Y": CRYSTAL, "XTAL": CRYSTAL, "U": CHIP, "IC": CHIP, "TP": TEST_POINT,
    "T": TRANSFORMER, "TR": TRANSFORMER, "TVS": ESD, "ESD": ESD}
#: Families of ESD parts, and the words for them.
_ESD = re.compile(r"(?<![A-Z])(?:TPD\d|TPS?ESD|P?ESD\d*|USBLC|SP05|SP30|SP40|RCLAMP|PRTR|IP42|"
                  r"NUP\d|CDSOT|TVS|D5V0|SMAJ|SMBJ|SMF\d)", re.IGNORECASE)
_CRYSTAL = re.compile(r"XTAL|CRYSTAL|\d\s*[MK]HZ|RESONATOR", re.IGNORECASE)
_FERRITE = re.compile(r"FERRITE|BEAD|BLM\d|@\s*100\s*M|OHM|Ω|\d+R(?!\w)", re.IGNORECASE)
_TEST = re.compile(r"TEST.?(?:POINT|PAD)|PROBE", re.IGNORECASE)


def _text(c: Component) -> str:
    return " ".join([c.footprint, c.value_text, *(
        str(v) for k, v in c.parameters.items()
        if str(k).strip().lower() in ("description", "comment", "part number", "mpn",
                                      "manufacturer part number", "partnumber"))])


def part_kind(c: Component) -> str:
    kind = _BY_PREFIX.get(c.prefix, OTHER)
    text = _text(c)
    if _TEST.search(text):
        return TEST_POINT
    if c.prefix in ("X", "Y", "XTAL", "OSC"):
        # An X is a crystal in one library and a connector in another.
        return CRYSTAL if c.prefix != "X" or _CRYSTAL.search(text) else CONNECTOR
    if c.prefix in ("D", "U", "IC", "Q", "Z", "CR", "VR", "F") and _ESD.search(text):
        return ESD
    if kind == INDUCTOR and _FERRITE.search(text):
        return OTHER                                    # a bead is no source of field here
    return kind


def part_kinds(board: Board, by_hand: dict[str, str] | None = None) -> dict[str, str]:
    """Designator -> kind of every fitted part."""
    by_hand = by_hand or {}
    return {c.designator: by_hand.get(c.designator) or part_kind(c)
            for c in board.components if c.fitted}
