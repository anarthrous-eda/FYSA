"""Board check: for each check, a small layout that passes and one that does
not, then limits, accepting a finding, and the saved setup."""
from __future__ import annotations

from collections.abc import Callable

import pytest

from fysa.boardcheck import (
    FAIL,
    PASS,
    RULES,
    UNCHECKED,
    WARN,
    CheckResult,
    CheckSetup,
    run_board_check,
)
from fysa.boardcheck.parts import part_kind
from fysa.boardcheck.rules import rule
from fysa.boardcheck.run import CHECKS
from fysa.importers.altium.extract import Pt2D, RawRegion
from fysa.project_file import ProjectFile
from fysa.viewer.copper import build_copper
from tests.design_builder import DesignBuilder
from tests.test_coupling import four_layer_stackup

TOP, L2, L3, BOT = 1, 2, 3, 32
SCK, P, N = "SPI_SCK", "USB_D_P", "USB_D_N"


def design(*, plane: bool = True) -> DesignBuilder:
    """Four layers, 60 by 40 mm, with ground on L2 and L3."""
    b = DesignBuilder(stackup=four_layer_stackup())
    if plane:
        b.pour("GND", 0, 0, 60, 40, L2).pour("GND", 0, 0, 60, 40, L3)
    return b


def cut(b: DesignBuilder, layer: int, holes: list[tuple[float, float, float, float]],
        net: str = "GND") -> DesignBuilder:
    """Copper over the whole board on *layer*, with rectangular holes."""
    def ring(x0, y0, x1, y1):
        return (Pt2D(x0, y0), Pt2D(x1, y0), Pt2D(x1, y1), Pt2D(x0, y1))
    b.regions.append(RawRegion(
        outline=ring(0, 0, 60, 40), holes=tuple(ring(*h) for h in holes), layer_id=layer,
        net_index=b.net(net), kind=0, is_polygon_outline=False, is_keepout=False,
        is_board_cutout=False))
    return b


def run(b: DesignBuilder, rule_id: str, project: ProjectFile | None = None) -> CheckResult:
    board = b.board()
    return run_board_check(board, project or ProjectFile(), copper=build_copper(board),
                           only=[rule_id]).checks[0]


def clock(b: DesignBuilder, y: float = 20.0, x0: float = 5.0, x1: float = 25.0,
          net: str = SCK) -> DesignBuilder:
    """A chip-to-chip trace on the top layer."""
    b.part(f"U{len(b.components) + 1}", "MCU", {"1": net}, at=(x0, y))
    b.part(f"U{len(b.components) + 1}", "FLASH", {"1": net}, at=(x1, y))
    return b.track(net, (x0, y), (x1, y), 0.15)


def pair(b: DesignBuilder, y: float = 20.0, x0: float = 5.0, x1: float = 45.0,
         gap: float = 0.4, p: str = P, n: str = N) -> DesignBuilder:
    """A pair on the top layer, a chip at each end."""
    for x in (x0, x1):
        i = len(b.components) + 1
        b.part(f"U{i}", "PHY", {"1": p}, at=(x, y))
        b.part(f"U{i + 1}", "PHY", {"1": n}, at=(x, y + gap + 0.6))
    for net, yy, yp in ((p, y, y), (n, y + gap, y + gap + 0.6)):
        b.track(net, (x0, yp), (x0 + 1, yy), 0.15)
        b.track(net, (x0 + 1, yy), (x1 - 1, yy), 0.15)
        b.track(net, (x1 - 1, yy), (x1, yp), 0.15)
    return b


def chip(b: DesignBuilder, *nets: str) -> DesignBuilder:
    """A chip at (20, 20), a pin a millimetre."""
    return b.part("U1", "MCU", {f"{i + 1}": n for i, n in enumerate(nets)}, at=(20.0, 20.0))


CASES: dict[str, tuple[Callable[[], DesignBuilder], Callable[[], DesignBuilder], str]] = {}


def case(rule_id: str, status: str):
    def deco(f):
        CASES[rule_id] = (lambda: f(False), lambda: f(True), status)
        return f
    return deco


# --- signal reference ------------------------------------------------------------------------

@case("S1", FAIL)
def _s1(bad):
    b = design(plane=False)
    cut(b, L2, [(14, 5, 15, 35)] if bad else [(30, 5, 31, 35)])
    return clock(b)


@case("S2", FAIL)
def _s2(bad):
    b = clock(design(), x1=15)
    b.via(SCK, 15, 20).track(SCK, (15, 20), (30, 20), 0.15, BOT)
    # From L2 to L3, 8 mm and 2 mm from the signal's via.
    return b.via("GND", 15, 28 if bad else 22)


@case("S3", FAIL)
def _s3(bad):
    return clock(design(), y=0.1 if bad else 5.0)


@case("S4", FAIL)
def _s4(bad):
    b = design(plane=False)
    y = 20.1 if bad else 21.0
    return clock(cut(b, L2, [(10, y, 14, y + 1)]))


@case("S5", WARN)
def _s5(bad):
    b = design(plane=False).pour("GND", 0, 0, 12 if bad else 60, 40, L2)
    return clock(b)


@case("S6", FAIL)
def _s6(bad):
    return pair(design(plane=False).pour("+3V3" if bad else "GND", 0, 0, 60, 40, L2))


@case("S8", WARN)
def _s8(bad):
    b = design(plane=False)
    x = 21.5 if bad else 40.0
    b.pour("GND", 0, 0, x - 0.2, 40, L2).pour("+3V3", x + 0.2, 0, 60, 40, L2)
    return chip(b, "A", "B", "C", "GND")


@case("S9", WARN)
def _s9(bad):
    b = design(plane=False)
    cut(b, L2, [(15, 14, 16, 26)] if bad else [(15, y, 16, y + 1) for y in range(14, 26, 2)])
    for y in range(14, 26, 2):
        if y != 20:
            b.via("LED", 15.5, y + 0.5)
    return clock(b, y=20.5, net="LED2")


@case("S10", FAIL)
def _s10(bad):
    b = design()
    b.via(P, 20, 20).via(N, 20, 20.8)
    b.track(P, (5, 20), (20, 20), 0.15).track(N, (5, 20.8), (20, 20.8), 0.15)
    b.via("GND", 20, 21.8)
    return b if bad else b.via("GND", 20, 19)


# --- crosstalk --------------------------------------------------------------------------------

@case("X1", FAIL)
def _x1(bad):
    b = clock(design())
    y = 20.3 if bad else 22.0
    b.part("J1", "HDR", {"1": "LED"}, at=(4, y)).part("U9", "MCU", {"1": "LED"}, at=(26, y))
    return b.track("LED", (4, y), (26, y), 0.15)


@case("X2", FAIL)
def _x2(bad):
    b = clock(design())
    y = 20.3 if bad else 22.0
    return b.track("LED", (5, y), (25, y), 0.15)


@case("X3", FAIL)
def _x3(bad):
    b = pair(design())
    y = 19.6 if bad else 18.0
    return b.track("LED", (5, y), (45, y), 0.15)


@case("X4", WARN)
def _x4(bad):
    b = clock(design(plane=False))
    y = 20.0 if bad else 24.0
    return b.track("LED", (5, y), (25, y), 0.15, L2)


@case("X5", WARN)
def _x5(bad):
    b = clock(design(), x0=5, x1=55)
    y = 20.2 if bad else 24.0
    return b.track("LED", (5, y), (55, y), 0.15)


@case("X7", WARN)
def _x7(bad):
    b = design()
    y = 21.0 if bad else 26.0
    b.part("U1", "BUCK", {"1": "NODE", "2": "GND"}, at=(10, y))
    b.part("L1", "4.7uH", {"1": "NODE", "2": "+3V3"}, at=(12, y))
    b.track("NODE", (10, y), (12, y), 0.5)
    return b.track("AIN", (5, 20), (25, 20), 0.15)


@case("X8", FAIL)
def _x8(bad):
    b = clock(design())
    y = 20.0 if bad else 24.0
    return b.part("Y1", "25MHz", {"1": "XIN", "2": "XOUT"}, at=(14, y))


@case("X9", WARN)
def _x9(bad):
    b = design()
    step = 0.3 if bad else 1.0
    b.track(SCK, (5, 20), (10, 20), 0.15)
    x, y = 10.0, 20.0
    for _ in range(4):
        up = 23.0 if y == 20.0 else 20.0
        b.track(SCK, (x, y), (x, up), 0.15).track(SCK, (x, up), (x + step, up), 0.15)
        x, y = x + step, up
    return b


# --- routing -------------------------------------------------------------------------------------

@case("R1", WARN)
def _r1(bad):
    return clock(design(), x0=2, x1=55 if bad else 12)


@case("R2", FAIL)
def _r2(bad):
    b = design()
    end = 25.0
    b.part("U1", "MCU", {"1": SCK}, at=(2, 5)).part("U2", "FLASH", {"1": SCK + "_R"}, at=(2, 30))
    b.part("R1", "33" if not bad else "0", {"1": SCK, "2": SCK + "_R"}, at=(5, end))
    b.track(SCK, (2, 5), (58, 5), 0.15).track(SCK, (58, 5), (58, 15), 0.15)
    b.track(SCK, (58, 15), (5, 15), 0.15).track(SCK, (5, 15), (5, end), 0.15)
    return b.track(SCK + "_R", (6, end), (2, 30), 0.15)


@case("R3", WARN)
def _r3(bad):
    b = clock(design(), x0=2, x1=58)
    return b.track(SCK, (30, 20), (30, 39 if bad else 22), 0.15).track(
        SCK, (30, 39 if bad else 22), (55 if bad else 30.5, 39 if bad else 22), 0.15)


@case("R4", FAIL)
def _r4(bad):
    b = design()
    y0, y1, out = 20, 20.5, L2 if bad else BOT
    for net, y in (("SATA_TX_P", y0), ("SATA_TX_N", y1)):
        b.part(f"U{y}", "PHY", {"1": net}, at=(5, y)).part(f"J{y}", "HDR", {"1": net}, at=(40, y))
        b.track(net, (5, y), (20, y), 0.15).via(net, 20, y, diameter=0.4, hole=0.2)
        b.track(net, (20, y), (30, y), 0.15, out).via(net, 30, y, diameter=0.4, hole=0.2)
        b.track(net, (30, y), (40, y), 0.15)
    return b


@case("R5", WARN)
def _r5(bad):
    b = design()
    n = 6 if bad else 2
    b.part("U1", "MCU", {"1": SCK}, at=(5, 20)).part(
        "U2", "FLASH", {"1": SCK}, at=(5 + 3 * (n + 1), 20))
    for i in range(n + 1):
        b.track(SCK, (5 + 3 * i, 20), (8 + 3 * i, 20), 0.15, BOT if i % 2 else TOP)
        if i < n:
            b.via(SCK, 8 + 3 * i, 20)
    return b


@case("R6", FAIL)
def _r6(bad):
    b = pair(design(), x1=30)
    if bad:
        for net, y in ((P, 30), (N, 30.4)):
            b.track(net, (5, y), (15, y), 0.15).track(net, (15, y), (25, y), 0.25)
    return b


@case("R7", WARN)
def _r7(bad):
    b = design()
    return b.track(SCK, (5, 20), (25, 20), 0.6 if bad else 0.163)


@case("R8", FAIL)
def _r8(bad):
    b = design()
    for net, d in ((P, 0.0), (N, 0.4)):
        b.track(net, (5, 20 + d), (20 - d, 20 + d), 0.15)
        if bad:
            b.track(net, (20 - d, 20 + d), (20 - d, 30), 0.15)
        else:
            b.track(net, (20 - d, 20 + d), (22 - d, 22 + d), 0.15)
    return b


@case("R9", WARN)
def _r9(bad):
    b = clock(design())
    return b.track(SCK, (15, 20), (15, 23), 0.15) if bad else b


@case("R10", WARN)
def _r10(bad):
    b = clock(design(), x1=15).via(SCK, 15, 20)
    return b if bad else b.track(SCK, (15, 20), (20, 20), 0.15, BOT)


@case("R11", WARN)
def _r11(bad):
    b = clock(design())
    b.track(SCK, (10, 20), (10, 23), 0.15).track(SCK, (10, 23), (20, 23), 0.15)
    return b.track(SCK, (20, 23), (20, 20 if bad else 21), 0.15)


@case("R12", FAIL)
def _r12(bad):
    b = pair(design())
    return b.part("TP1", "", {"1": P if bad else "LED"}, at=(25, 20))


# --- pairs -----------------------------------------------------------------------------------------

@case("P1", FAIL)
def _p1(bad):
    b = pair(design())
    d = 2.0 if bad else 0.2
    b.tracks = [t for t in b.tracks if not (t.net_index == b.net(N) and t.b.x == 44)]
    b.track(N, (6, 20.4), (20, 20.4), 0.15).track(N, (20, 20.4), (20, 20.4 + d), 0.15)
    b.track(N, (20, 20.4 + d), (22, 20.4 + d), 0.15).track(N, (22, 20.4 + d), (22, 20.4), 0.15)
    return b.track(N, (22, 20.4), (44, 20.4), 0.15)


@case("P3", FAIL)
def _p3(bad):
    b = pair(design())
    if bad:
        b.tracks = [t for t in b.tracks if not (t.net_index == b.net(N) and t.b.x == 44)]
        b.track(N, (6, 20.4), (20, 20.4), 0.15).track(N, (20, 20.4), (22, 24), 0.15)
        b.track(N, (22, 24), (28, 24), 0.15).track(N, (28, 24), (30, 20.4), 0.15)
        b.track(N, (30, 20.4), (44, 20.4), 0.15)
    return b


@case("P4", FAIL)
def _p4(bad):
    b = design()
    for net, y in ((P, 20.0), (N, 20.8)):
        two = net == P or not bad
        b.track(net, (5, y), (15, y), 0.15)
        if two:
            b.via(net, 15, y).track(net, (15, y), (25, y), 0.15, BOT)
        else:
            b.track(net, (15, y), (25, y), 0.15)
    return b


@case("P5", WARN)
def _p5(bad):
    b = design()
    for i, (net, y) in enumerate((("PCIE_TX0", 20.0), ("PCIE_TX0", 21.0))):
        leg = "PN"[i]
        x = 20 + (2 if bad and i else 0)
        a, c = f"{net}_C_{leg}", f"{net}_{leg}"
        b.part(f"U{i + 1}", "PHY", {"1": a}, at=(5, y)).part(f"J{i + 1}", "HDR", {"1": c},
                                                              at=(40, y))
        b.part(f"C{i + 1}", "220nF", {"1": a, "2": c}, at=(x, y))
        b.track(a, (5, y), (x, y), 0.15).track(c, (x + 1, y), (40, y), 0.15)
    return b


@case("P6", WARN)
def _p6(bad):
    b = pair(design(), gap=0.8)
    return b.via("GND", 25, 20.4, diameter=0.3, hole=0.15) if bad else b


# --- power -------------------------------------------------------------------------------------------

@case("G1", WARN)
def _g1(bad):
    b = design(plane=False)
    b.pour("+3V3", 0, 0, 20, 20, TOP).pour("+3V3", 22, 0, 42, 20, TOP)
    h = 0.3 if bad else 4.0
    return b.pour("+3V3", 19, 10, 23, 10 + h, TOP)


@case("G2", FAIL)
def _g2(bad):
    b = chip(design(), "+3V3", "+3V3", "GND", "LED")
    return b.part("C1", "100nF", {"1": "+3V3", "2": "GND"}, at=(55 if bad else 20, 22))


@case("G3", WARN)
def _g3(bad):
    b = chip(design(), "+3V3", "+3V3", "GND", "LED")
    return b.part("C1", "100nF", {"1": "+3V3", "2": "GND"}, at=(20, 34 if bad else 22))


@case("G4", WARN)
def _g4(bad):
    b = design().part("C1", "100nF", {"1": "+3V3", "2": "GND"}, at=(20, 20))
    y = 23 if bad else 20.6
    return b.track("GND", (21, 20), (21, y), 0.2).via("GND", 21, y)


@case("G5", FAIL)
def _g5(bad):
    b = chip(design(), "LED", "LED2", "LED3", "GND")
    b.part("C1", "100nF", {"1": "+3V3", "2": "GND"}, at=(22, 22))
    b.track("GND", (23, 22), (23, 21), 0.2).via("GND", 23, 21, diameter=0.4)
    if bad:
        return b.track("GND", (23, 20), (23, 21), 0.2)
    return b.track("GND", (23, 20), (23, 19), 0.2).via("GND", 23, 19, diameter=0.4)


@case("G6", FAIL)
def _g6(bad):
    b = design()
    for i in range(4):
        b.part(f"C{i + 1}", "100nF", {"1": "+3V3", "2": "GND"}, at=(5 + 4 * i, 20))
    return b if bad else b.part("C9", "10uF", {"1": "+3V3", "2": "GND"}, at=(30, 20))


@case("G7", WARN)
def _g7(bad):
    b = chip(design(), "LED", "LED2", "LED3", "GND")
    y = 23 if bad else 20.7
    return b.track("GND", (23, 20), (23, y), 0.2).via("GND", 23, y)


@case("G8", WARN)
def _g8(bad):
    b = design().pour("GND", 10, 10, 13, 13, TOP).via("GND", 30, 30)
    return b if bad else b.via("GND", 11, 11)


@case("G9", WARN)
def _g9(bad):
    b = design(plane=False).pour("GND", 0, 0, 60, 40, L2)
    b.pour("GND", 2, 2, 58, 6, TOP).via("GND", 4, 4)
    return b if bad else b.via("GND", 20, 4).via("GND", 38, 4).via("GND", 56, 4)


# --- ports ---------------------------------------------------------------------------------------------

@case("E1", FAIL)
def _e1(bad):
    b = design()
    x = 45 if bad else 15
    for i, (net, y) in enumerate(((P, 20.0), (N, 21.0))):
        b.part(f"J{i + 1}", "USB", {"1": net}, at=(5, y)).part(f"U{i + 1}", "HUB", {"1": net},
                                                              at=(x, y))
        b.track(net, (5, y), (x, y), 0.15)
    return b


def _esd(order: tuple[float, float], turn: float = 0.0, via: bool = False) -> DesignBuilder:
    """A connector at 5 mm, an ESD part and a chip along one trace."""
    b = design()
    b.part("J1", "USB", {"1": "LED"}, at=(5, 20)).part("D1", "TPD1E10B06", {
        "1": "LED", "2": "GND"}, at=(order[0], 20 + turn))
    b.part("U1", "MCU", {"1": "LED"}, at=(order[1], 20 + turn))
    if via:
        b.track("LED", (5, 20), (8, 20), 0.15).via("LED", 8, 20)
        b.track("LED", (8, 20), (11, 20), 0.15, BOT).via("LED", 11, 20)
        b.track("LED", (11, 20), (30, 20), 0.15)
    elif turn:
        b.track("LED", (5, 20), (10, 20), 0.15).track("LED", (10, 20), (10, 20 + turn), 0.15)
        b.track("LED", (10, 20 + turn), (30, 20 + turn), 0.15)
    else:
        b.track("LED", (5, 20), (30, 20), 0.15)
    return b


@case("E3", FAIL)
def _e3(bad):
    return _esd((30, 15) if bad else (15, 30))


@case("E4", FAIL)
def _e4(bad):
    return _esd((15, 30), via=bad)


@case("E6", FAIL)
def _e6(bad):
    return _esd((15, 30), turn=5.0 if bad else 0.0)


@case("E7", WARN)
def _e7(bad):
    b = design().part("Y1", "25MHz", {"1": "XIN", "2": "XOUT"}, at=(5, 20))
    x = 25 if bad else 10
    b.part("U1", "MCU", {"1": "XOUT", "2": "XIN"}, at=(x, 20))
    return b.track("XOUT", (6, 20), (x, 20), 0.15)


def project_for(rule_id: str) -> ProjectFile:
    p = ProjectFile()
    if rule_id == "X7":
        p.net_tags = {"AIN": "victim"}
    if rule_id == "R7":
        p.targets = {"fallback_ohm": 50.0, "fallback_tol_pct": 10.0}
    return p


def test_every_check_has_its_layouts():
    assert set(CASES) == set(CHECKS) == {r.id for r in RULES}
    assert len(RULES) == 48


@pytest.mark.parametrize("rule_id", [r.id for r in RULES])
def test_check(rule_id):
    good, bad, status = CASES[rule_id]
    ok = run(good(), rule_id, project_for(rule_id))
    assert (ok.status, ok.findings) == (PASS, []), (ok.missing, ok.findings)
    r = run(bad(), rule_id, project_for(rule_id))
    assert r.status == status, (r.status, r.missing, r.findings)
    f = r.findings[0]
    assert f.measured and f.limit and f.source and f.nets
    assert -1 <= f.x <= 61 and -1 <= f.y <= 41


# --- limits, accepting, saving ----------------------------------------------------------------

def test_a_limit_with_no_source_only_warns_until_it_is_typed():
    p = ProjectFile()
    assert run(_g4(True), "G4", p).status == WARN
    setup = CheckSetup.of(p)
    setup.set_limit("G4", "trace", 2.0)
    p.board_check = setup.to_dict()
    r = run(_g4(True), "G4", p)
    assert r.status == FAIL and r.findings[0].source == "Yours"
    setup.set_limit("G4", "trace", 5.0)
    p.board_check = setup.to_dict()
    assert run(_g4(True), "G4", p).status == PASS


def test_what_can_not_be_checked_is_not_a_pass():
    empty = design()
    for rule_id in ("S1", "X1", "R4", "P1", "G2", "E3", "E7"):
        r = run(empty, rule_id)
        assert r.status == UNCHECKED and r.missing, rule_id


def test_a_check_that_breaks_does_not_stop_the_others(monkeypatch):
    def broken(_c, _r):
        raise RuntimeError("no")
    monkeypatch.setitem(CHECKS, "R9", broken)
    board = _r10(True).board()
    out = run_board_check(board, ProjectFile(), copper=build_copper(board), only=["R9", "R10"])
    assert [c.status for c in out.checks] == [UNCHECKED, WARN]
    assert "no" in out.checks[0].missing[0]


def _accepted(b: DesignBuilder, rule_id: str) -> ProjectFile:
    from fysa.boardcheck.setup import Accepted
    f = run(b, rule_id).findings[0]
    assert f.copper
    p = ProjectFile()
    p.board_check = CheckSetup(accepted={f.key: Accepted("fine here", f.copper)}).to_dict()
    return p


def test_an_accepted_finding_stays_accepted_until_the_copper_changes():
    p = _accepted(_g4(True), "G4")
    r = run(_g4(True), "G4", p)
    assert r.status == PASS and r.findings[0].accepted == "fine here"
    far = _g4(True).track("LED", (50, 5), (55, 5), 0.2)
    assert run(far, "G4", p).status == PASS
    near = _g4(True).track("LED", (20, 21), (20, 23), 0.2)
    r = run(near, "G4", p)
    assert r.status == WARN and r.findings[0].reopened


def test_traces_over_one_gap_are_one_finding():
    b = cut(design(plane=False), L2, [(14, 5, 15, 35)])
    for i in range(6):
        clock(b, y=18 + i * 0.8, net=f"SPI{i}_SCK")
    r = run(b, "S1")
    assert len(r.findings) == 1 and len(r.findings[0].nets) == 6


def test_a_switched_off_check_is_left_out_and_listed():
    p = ProjectFile()
    p.board_check = CheckSetup(off={"R9"}).to_dict()
    board = clock(design()).board()
    out = run_board_check(board, p, copper=build_copper(board))
    assert [r.id for r in out.off] == ["R9"] and len(out.checks) == 47


def test_a_net_and_a_part_can_be_sorted_by_hand():
    from fysa.boardcheck.context import Context
    from fysa.xnets import build_extended_nets
    board = clock(design(), net="LED").part("J1", "HDR", {"1": "LED"}, at=(40, 5)).board()
    p = ProjectFile()
    for setup, group, kind in ((CheckSetup(), "other", "connector"),
                               (CheckSetup(nets={"LED": "critical"}, parts={"J1": "chip"}),
                                "critical", "chip")):
        c = Context(board, p, build_extended_nets(board), build_copper(board), setup)
        assert c.groups.of["LED"][0] == group and c.kinds["J1"] == kind


@pytest.mark.parametrize("name, group", [
    ("SPI_SCK", "critical"), ("PCIE_CLKREQ", "other"), ("LED", "other"), ("OSC_CLK_EN", "other")])
def test_net_groups(name, group):
    from fysa.boardcheck.context import Context
    from fysa.xnets import build_extended_nets
    board = clock(design(), net=name).board()
    c = Context(board, ProjectFile(), build_extended_nets(board), build_copper(board),
                CheckSetup())
    assert c.groups.of[name][0] == group


@pytest.mark.parametrize("p, n, fast", [
    ("USB_D_P", "USB_D_N", True), ("ISENSE_P", "ISENSE_N", False), ("CAN_P", "CAN_N", False),
    ("LANE0_P", "LANE0_N", True)])
def test_slow_pairs_are_no_high_speed_pairs(p, n, fast):
    r = run(pair(design(), p=p, n=n), "P4")
    assert (r.status == PASS) is fast


@pytest.mark.parametrize("des, value, kind", [
    ("U1", "STM32F4", "chip"), ("U2", "TPD4E05U06", "ESD part"), ("D1", "PESD5V0", "ESD part"),
    ("D2", "1N4148", "other"), ("X1", "25MHz", "crystal"), ("X2", "HDR-10", "connector"),
    ("Y1", "", "crystal"), ("L1", "4.7uH", "inductor"), ("L2", "FERRITE 600R", "other"),
    ("J3", "", "connector"), ("TP4", "", "test point"), ("C1", "100nF", "capacitor")])
def test_part_kinds(des, value, kind):
    b = DesignBuilder().part(des, value, {"1": "A"})
    assert part_kind(b.board().component(des)) == kind


def test_the_setup_is_kept_in_the_project_file(tmp_path):
    from fysa.boardcheck.setup import Accepted
    s = CheckSetup({"S1.gap": 0.5}, {"R9"}, {"LED": "critical"}, {"J1": "chip"},
                   {"S1|A||1.00,2.00": Accepted("why", "abc")})
    p = ProjectFile()
    p.board_check = s.to_dict()
    p.save(tmp_path / "x.fysa")
    assert CheckSetup.of(ProjectFile.load(tmp_path / "x.fysa")) == s
    assert "board_check" not in ProjectFile().to_dict(tmp_path)


@pytest.mark.parametrize("bad", [
    None, [], {"limits": [1]}, {"limits": {"S1.gap": "x", "S1.none": 1, "R9.gap": -1}},
    {"off": "R9"}, {"off": ["ZZ"]}, {"nets": {"A": "nonsense"}}, {"parts": {"J1": 4}},
    {"accepted": {"k": "x"}}, {"limits": {"S1.gap": float("nan")}}])
def test_a_damaged_setup_is_dropped(bad):
    assert CheckSetup.from_dict(bad) == CheckSetup()


def test_every_limit_says_where_it_comes_from():
    for r in RULES:
        assert r.about and r.advice
        for k in r.limits:
            assert k.source, (r.id, k.key)
            assert not k.sourced or "no published source" not in k.source


# --- the command line and the report --------------------------------------------------


def _demo(tmp_path):
    import shutil
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "ExampleDesigns" / "Demo_Board"
    shutil.copytree(src, tmp_path / "D")
    (tmp_path / "D" / "Demo_Board.fysa").unlink(missing_ok=True)
    return tmp_path / "D" / "Demo_Board.kicad_pcb"


def test_check_command(tmp_path, capsys):
    import json

    from fysa.cli import main
    board = _demo(tmp_path)
    assert main(["check", str(board), "--rules"]) == 0
    out = capsys.readouterr().out
    assert "X2.height = 3" in out and "no published source" in out
    assert main(["check", str(board), "--only", "E1", "--json", "--fail-exit"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["verdict"] == "FAIL" and [c["id"] for c in doc["checks"]] == ["E1"]
    assert doc["findings"][0]["check"] == "E1"
    assert main(["check", str(board), "--only", "E1", "--limit", "E1.far=100", "--off", "R1",
                 "--save", "--fail-exit"]) == 0
    saved = json.loads(board.with_suffix(".fysa").read_text(encoding="utf-8"))["board_check"]
    assert saved["limits"] == {"E1.far": 100.0} and saved["off"] == ["R1"]
    assert main(["check", str(board), "--only", "E1", "--all"]) == 0
    assert "PASS" in capsys.readouterr().out
    for bad in (["--only", "Z9"], ["--limit", "E1.width=1"], ["--limit", "E1"],
                ["--limit", "E1.far=long"]):
        with pytest.raises(SystemExit):
            main(["check", str(board), *bad])


def test_report_command_includes_the_check(tmp_path, capsys):
    import json

    from fysa.cli import main
    assert main(["report", str(_demo(tmp_path)), "--check", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert "board_check_list" in json.dumps(doc)


def test_one_of_a_thing_is_not_plural():
    from fysa.boardcheck.run import _one
    assert _one("1 pairs, 11 nets, 1 chip supplies") == "1 pair, 11 nets, 1 chip supply"
    assert _one("1 pairs are judged on 1 pages") == "1 pair is judged on 1 page"


def test_a_check_that_was_not_made_says_only_why():
    r = CheckResult(rule("P5"), UNCHECKED, looked_at="1 pair", missing=["No series part."])
    assert r.remarks == "No series part."
    r = CheckResult(rule("P1"), PASS, looked_at="2 pairs", notes=["1 pair is on its page."])
    assert r.remarks == "2 pairs. 1 pair is on its page."


def test_a_usb_pair_is_left_to_its_page():
    from fysa.boardcheck.groups import sort_nets
    from fysa.boardcheck.parts import part_kinds
    from fysa.xnets import build_extended_nets

    from .pair_board import LVDS, USB2, pair_design
    board = pair_design(USB2 | LVDS).board()
    g = sort_nets(board, ProjectFile(), build_extended_nets(board), part_kinds(board))
    assert {p.page for p in g.pairs if "USB" in p.p} == {"USB"}
    assert {p.page for p in g.pairs if "LVDS" in p.p} == {""}, "LVDS has no skew budget"
