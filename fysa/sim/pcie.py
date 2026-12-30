"""PCI Express links against each generation, 2.5 to 32 GT/s.

Each pair of a link (:mod:`fysa.pcie_links`) is solved once as bare
interconnect, through its AC coupling capacitors, and read at the Nyquist
frequency of each generation:

* **loss** against what this board may use of the channel's budget: all of it
  less the root's package when both ends are on the board, the published share
  of a system board or an add-in card when one end is a connector
  (:data:`ALLOWED`), or a share the user types in;
* **return loss**, **skew** between the two legs and **impedance** against the
  guides of the ``pcie1`` to ``pcie5`` profiles (:mod:`fysa.profiles`);
* **AC coupling capacitors**: one in each leg of every pair when both ends are
  on the board, of one direction of each lane when one end is a connector (the
  other direction's are on the other board; none here is a warning, because a
  module at this end may carry them), and their value.

A generation's verdict is the worst of its checks over the whole link. The
highest generation is the last one, from Gen 1 up, with no failed check.

It is guidance, not compliance: no eye, equaliser, crosstalk or far board is
simulated. ``docs/validation.md`` lists the source of each limit.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from fysa import profiles as prof
from fysa.pcie_links import CARD, SYSTEM, TX, WHOLE, LanePair, Link, PcieSetup, recognise
from fysa.profiles import FAIL, INFO, PASS, WARN
from fysa.sim.channel import export_sparams, pair_sections, pair_stretches
from fysa.sim.netcircuit import active_pins
from fysa.sim.netparams import single_to_mixed
from fysa.sim.settings import SimSettings

log = logging.getLogger(__name__)

UNCHECKED = "UNCHECKED"


@dataclass(frozen=True)
class Generation:
    number: int
    gt_s: float

    @property
    def nyquist_hz(self) -> float:
        return self.gt_s * 0.5e9

    @property
    def profile(self) -> prof.Profile:
        p = prof.get(f"pcie{self.number}")
        assert p is not None
        return p

    @property
    def label(self) -> str:
        return f"Gen {self.number}"

    @property
    def full(self) -> str:
        return f"Gen {self.number} ({self.gt_s:g} GT/s)"


GENERATIONS = (Generation(1, 2.5), Generation(2, 5.0), Generation(3, 8.0), Generation(4, 16.0),
               Generation(5, 32.0))

#: Loss a board may use, dB at Nyquist, by what it is to the link. System board
#: and card: TI SNLA426 (June 2023), table 2-1, and for Gen 4 the smaller
#: figures of Astera Labs, "PCI Express 5.0 Architecture Channel Insertion Loss
#: Budget". No split was found for Gen 1 and 2.
ALLOWED: dict[str, dict[int, float]] = {SYSTEM: {3: 13.0, 4: 13.5, 5: 16.0},
                                        CARD: {3: 6.5, 4: 8.0, 5: 9.5}}
#: The root's package, dB, in the whole channel's budget (the same table).
PACKAGE = {3: 3.5, 4: 5.0, 5: 9.0}
#: AC coupling capacitors, farad: Gen 1 and 2, then Gen 3 and up.
CAPS_F = ((75e-9, 265e-9), (176e-9, 265e-9))
BOARDS = {WHOLE: "the whole link", SYSTEM: "the system board", CARD: "the add-in card"}

ABOUT = ("Guidance, not compliance: the board's copper only, with no crosstalk, eye or "
         "equaliser. From Gen 3 the receiver's equaliser decides much of the result.")


@dataclass
class LinkCheck:
    name: str
    #: ``Lane 0 TX``, or "" for the link as a whole.
    where: str
    value: str
    limit: str
    status: str
    #: How much of the limit is left (0.1 is 10 %), where that means something.
    margin: float | None = None


@dataclass
class PairResult:
    pair: LanePair
    pins: tuple[str, str]
    length_mm: float
    skew_s: float
    delay_s: float
    zdiff: tuple[float, float] | None
    freqs: np.ndarray
    il_db: np.ndarray
    rl_db: np.ndarray
    vias: int
    stub_mm: float
    stub_hz: float | None
    notes: list[str] = field(default_factory=list)

    def at(self, values: np.ndarray, hz: float) -> float:
        return float(np.interp(math.log(hz), np.log(self.freqs), values))


@dataclass
class GenResult:
    gen: Generation
    #: What the board may lose, dB; ``None`` when no figure is known.
    allowed_db: float | None
    allowed_from: str
    verdict: str
    checks: list[LinkCheck]

    @property
    def limited_by(self) -> str:
        """The worst check, in words."""
        for status in (FAIL, WARN):
            bad = [c for c in self.checks if c.status == status]
            if bad:
                c = min(bad, key=lambda c: math.inf if c.margin is None else c.margin)
                return f"{c.name}{f' of {c.where}' if c.where else ''}: {c.value} ({c.limit})"
        return ""


@dataclass
class LinkResult:
    link: Link
    pairs: list[PairResult]
    gens: list[GenResult]
    lane_skew_s: float
    notes: list[str] = field(default_factory=list)

    @property
    def highest(self) -> GenResult | None:
        best = None
        for g in self.gens:
            if g.verdict == FAIL:
                break
            best = g
        return best

    @property
    def next_limit(self) -> str:
        """What stops the generation above the highest one, in words."""
        g = next((g for g in self.gens if g.verdict == FAIL), None)
        return f"{g.gen.label}: {g.limited_by}" if g is not None else ""

    def lane_highest(self, p: LanePair) -> Generation | None:
        """The highest generation at which no check of this pair fails."""
        best = None
        for g in self.gens:
            if any(c.status == FAIL and c.where in (p.name, f"Lane {p.role.lane}")
                   for c in g.checks):
                break
            best = g.gen
        return best

    @property
    def verdict(self) -> str:
        """The wanted generation's, else the highest one's (a fail when there is
        none)."""
        return self.shown.verdict

    @property
    def shown(self) -> GenResult:
        """The generation the verdict is at: the wanted one, else the highest,
        else Gen 1."""
        want = self.link.setup.want
        if want:
            return next(g for g in self.gens if g.gen.number == want)
        return self.highest or self.gens[0]

    @property
    def nets(self) -> list[str]:
        return [n for r in self.pairs for n in (*r.pair.p_nets, *r.pair.n_nets)]


@dataclass
class PcieResult:
    links: list[LinkResult]
    settings: SimSettings
    skipped: list[str] = field(default_factory=list)

    @property
    def flagged(self) -> bool:
        return any(r.verdict != PASS for r in self.links)

    def net_verdicts(self) -> dict[str, str]:
        """Net -> the verdict of its own pair."""
        out: dict[str, str] = {}
        for r in self.links:
            for p in r.link.pairs:
                got = [c.status for c in r.shown.checks
                       if c.where in (p.name, f"Lane {p.role.lane}")]
                v = next((s for s in (FAIL, WARN, UNCHECKED) if s in got), PASS)
                out.update(dict.fromkeys((*p.p_nets, *p.n_nets), v))
        return out


def caps_text(p: LanePair) -> str:
    """``C1, C2: 220 nF``, or ``none``."""
    if not p.caps:
        return "none"
    values = sorted({f"{v * 1e9:g} nF" if v else "value not read" for _d, v in p.caps})
    return f"{', '.join(d for d, _v in p.caps)}: {', '.join(values)}"


def highest_text(r: LinkResult) -> str:
    h = r.highest
    if h is None:
        return "none: Gen 1 fails"
    return h.gen.full + {WARN: ", with warnings", UNCHECKED: ", loss not judged"}.get(
        h.verdict, "")


def allowance(link: Link, gen: Generation) -> tuple[float | None, str]:
    """``(dB, where it is from)`` for this board's part of the link."""
    total = gen.profile.max_il_db
    if total is None:
        return None, "no budget"
    n, board = gen.number, link.board
    if link.setup.share is not None:
        return total * link.setup.share, f"{link.setup.share:.0%} of the channel's {total:g} dB"
    if board == WHOLE:
        pkg = PACKAGE.get(n, 0.0)
        return total - pkg, (f"the channel's {total:g} dB less {pkg:g} dB for the root's package"
                             if pkg else "the whole channel")
    v = ALLOWED[board].get(n)
    return v, "" if v is None else f"{BOARDS[board]}'s part of the channel"


# --- one pair --------------------------------------------------------------------------

def _pin(board, nets: Sequence[str], part: str) -> tuple[str, str] | None:
    return next(((d, p) for n in nets for d, p in active_pins(board, n) if d == part), None)


def solve_pair(board, xnets, pair: LanePair, s: SimSettings, curves=None) -> PairResult | None:
    """*pair* from one end to the other, or ``None`` when its copper does not
    join them."""
    from fysa.sim.ddr import _length_adj, _series_links, _shortest
    from fysa.sim.netgraph import ViaOptions, build_graph
    from fysa.sim.si import path_delays, via_stubs
    a, b = pair.ends
    pins = [_pin(board, nets, part) for part in (a, b) for nets in (pair.p_nets, pair.n_nets)]
    if any(p is None for p in pins):
        return None
    ports = [p for p in pins if p is not None]
    delays, lengths, vias, stubs = [], [], 0, []
    for leg, nets in enumerate((pair.p_nets, pair.n_nets)):
        g = build_graph(board, nets, via_options=ViaOptions.from_settings(s), pads=s.pads,
                        sides=s.side_copper)
        start, end = g.pins.get(ports[leg]), g.pins.get(ports[leg + 2])
        if start is None or end is None:
            return None
        joined = _series_links(board, xnets.of(nets[0]), g)
        d = path_delays(board, g, start, joined).get(end)
        if d is None:
            return None
        delays.append(d)
        lengths.append(_shortest(_length_adj(g), start, joined)[end])
        vias = max(vias, len(g.vias))
        stubs += via_stubs(g, s, 10e-12)
    stretches = [x for p, n in pair.segments for x in pair_stretches(board, p, n, curves)]
    freqs = np.union1d(np.geomspace(50e6, 20e9, 160), [g.nyquist_hz for g in GENERATIONS])
    sp = export_sparams(board, [*pair.p_nets, *pair.n_nets], ports, None, freqs=freqs,
                        stretches=stretches, settings=s)
    mm = single_to_mixed(sp.s, [(0, 1), (2, 3)])

    def db(x: np.ndarray) -> np.ndarray:
        return -20 * np.log10(np.maximum(np.abs(x), 1e-12))
    # The worse end: the receiver of one direction is the sender's side of the board.
    rl = np.minimum(db(mm.sdd[:, 0, 0]), db(mm.sdd[:, 1, 1]))
    z = [x.zdiff for x in pair_sections(board, stretches)]
    worst = min(stubs, key=lambda v: v.f_res_hz, default=None)
    return PairResult(pair, (f"{ports[0][0]}.{ports[0][1]}", f"{ports[2][0]}.{ports[2][1]}"),
                      sum(lengths) / 2, abs(delays[0] - delays[1]), sum(delays) / 2,
                      (min(z), max(z)) if z else None, freqs, db(mm.sdd[:, 1, 0]), rl, vias,
                      worst.stub_mm if worst else 0.0, worst.f_res_hz if worst else None)


# --- judging ---------------------------------------------------------------------------

def _window(gen: Generation, target) -> tuple[float, float, str]:
    """The differential impedance window. 85 and 100 ohm are both in use up to
    Gen 2, so either passes there."""
    if target is not None and target.diff:
        lo, hi = (target.z_ohm * (1 + k * target.tol_pct / 100) for k in (-1, 1))
        return lo, hi, f"{target.z_ohm:g} Ω ± {target.tol_pct:g} %"
    if gen.number <= 2:
        return 85 * 0.85, 100 * 1.15, "85 or 100 Ω ± 15 %"
    p = gen.profile
    return p.z_ohm * (1 - p.tol_pct / 100), p.z_ohm * (1 + p.tol_pct / 100), \
        f"{p.z_ohm:g} Ω ± {p.tol_pct:g} %"


def _pair_checks(r: PairResult, gen: Generation, allowed: float | None, target
                 ) -> list[LinkCheck]:
    p, where, hz = gen.profile, r.pair.name, gen.nyquist_hz
    il, rl = r.at(r.il_db, hz), r.at(r.rl_db, hz)
    out = []
    whole = p.max_il_db
    if allowed is not None:
        out.append(LinkCheck("Loss", where, f"{il:.1f} dB", f"at most {allowed:.1f} dB",
                             prof._upper(il, allowed), 1 - il / allowed))
    elif whole is not None and il > whole:
        out.append(LinkCheck("Loss", where, f"{il:.1f} dB",
                             f"at most {whole:g} dB for the whole channel", FAIL, 1 - il / whole))
    else:
        out.append(LinkCheck("Loss", where, f"{il:.1f} dB", "this board's part is not known",
                             UNCHECKED))
    if p.min_rl_db is not None:
        out.append(LinkCheck("Return loss", where, f"{rl:.1f} dB", f"at least {p.min_rl_db:g} dB",
                             prof._lower(rl, p.min_rl_db), rl / p.min_rl_db - 1))
    if p.max_skew_s is not None:
        out.append(LinkCheck("Skew in the pair", where, f"{r.skew_s * 1e12:.2f} ps",
                             f"at most {p.max_skew_s * 1e12:g} ps",
                             prof._upper(r.skew_s, p.max_skew_s), 1 - r.skew_s / p.max_skew_s))
    if r.zdiff is not None:
        lo, hi, text = _window(gen, target)
        ok = lo <= r.zdiff[0] and r.zdiff[1] <= hi
        out.append(LinkCheck("Impedance", where, f"{r.zdiff[0]:.0f} to {r.zdiff[1]:.0f} Ω", text,
                             PASS if ok else WARN))
    return out


def _has_caps(p: LanePair) -> bool:
    """A capacitor in both legs."""
    return len(p.caps) >= 2


def cap_checks(link: Link, gen: Generation) -> list[LinkCheck]:
    out = []
    lo, hi = CAPS_F[0 if gen.number <= 2 else 1]
    name = "AC coupling"
    if link.board == WHOLE:
        for p in link.pairs:
            if not _has_caps(p):
                out.append(LinkCheck(name, p.name, "no capacitor in each leg", "one in each leg",
                                     FAIL))
    else:
        for lane, ways in link.lanes.items():
            n = sum(_has_caps(p) for p in ways.values())
            if len(ways) == 2 and n != 1:
                out.append(LinkCheck(
                    name, f"Lane {lane}", "none in either direction" if n == 0
                    else "in both directions", "one direction here, the other on the other board",
                    WARN))
    for p in link.pairs:
        for d, v in p.caps:
            if v is None:
                out.append(LinkCheck(name, p.name, f"{d}: value not read",
                                     f"{lo * 1e9:.0f} to {hi * 1e9:.0f} nF", WARN))
            elif not lo <= v <= hi:
                out.append(LinkCheck(name, p.name, f"{d} {v * 1e9:g} nF",
                                     f"{lo * 1e9:.0f} to {hi * 1e9:.0f} nF", WARN))
    if not out and any(p.caps for p in link.pairs):
        out.append(LinkCheck(name, "", ", ".join(sorted({f"{v * 1e9:g} nF" for p in link.pairs
                                                         for _d, v in p.caps if v})),
                             f"{lo * 1e9:.0f} to {hi * 1e9:.0f} nF", PASS))
    return out


def _lane_checks(link: Link) -> list[LinkCheck]:
    lanes, n = link.lanes, link.width
    half = [f"{'RX' if TX in ways else 'TX'} of lane {k}" for k, ways in lanes.items()
            if len(ways) < 2]
    out = []
    if half:
        out.append(LinkCheck("Lanes", "", f"no {', '.join(half)}", "both directions of each lane",
                             WARN))
    if n not in (1, 2, 4, 8, 16) and not half:
        out.append(LinkCheck("Lanes", "", f"{n} from lane 0 up", "1, 2, 4, 8 or 16", WARN))
    if not out:
        out.append(LinkCheck("Lanes", "", f"x{n}", "both directions of each lane", PASS))
    out.append(LinkCheck("Reference clock", "", "not found by name" if link.clock is None
                         else " / ".join(link.clock.nets), "not judged", INFO))
    return out


def judge(link: Link, pairs: list[PairResult], unsolved: Sequence[str], targets
          ) -> list[GenResult]:
    gens = []
    for gen in GENERATIONS:
        allowed, source = allowance(link, gen)
        checks = [*_lane_checks(link), *cap_checks(link, gen)]
        checks += [LinkCheck("Route", u, "not joined from end to end", "joined", FAIL)
                   for u in unsolved]
        for r in pairs:
            t = next((targets[n] for n in (*r.pair.p_nets, *r.pair.n_nets) if n in targets), None)
            checks += _pair_checks(r, gen, allowed, t)
        verdict = next((s for s in (FAIL, WARN, UNCHECKED)
                        if any(c.status == s for c in checks)), PASS)
        gens.append(GenResult(gen, allowed, source, verdict, checks))
    return gens


def _targets(board, project) -> dict[str, Any]:
    """The nets with an impedance target the user set (one read from a PCIe
    class name is the profile's own, which :func:`_window` has)."""
    from fysa.targets import net_targets
    try:
        return {n: t for n, t in net_targets(board, project).items()
                if t.diff and not (t.profile or "").startswith("pcie")}
    except Exception as e:  # noqa: BLE001 - targets are optional
        log.debug("No class targets: %s", e)
        return {}


def run_pcie(board, project, xnets=None, *, settings: SimSettings | None = None,
             only: str | None = None, progress: Callable[[str], None] | None = None
             ) -> PcieResult:
    """Every PCIe link on *board* (or the one named *only*)."""
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    say = progress or (lambda _m: None)
    if xnets is None:
        from fysa.xnets import build_extended_nets
        xnets = build_extended_nets(board)
    links, left = recognise(board, PcieSetup.of(project), xnets)
    links = [k for k in links if only in (None, k.name)]
    if not links:
        return PcieResult([], s, left)
    from fysa.solver2d.coupling_xsec import load_curves
    curves = load_curves(board.stackup, None)
    targets = _targets(board, project)
    s = replace(s, losses=True)
    out = []
    total, done = sum(len(k.pairs) for k in links), 0
    for link in links:
        pairs, unsolved, notes = [], [], list(link.notes)
        for p in link.pairs:
            done += 1
            say(f"PCIe: pair {done} of {total} ({link.name}, {p.name})")
            try:
                r = solve_pair(board, xnets, p, s, curves)
            except Exception as e:  # noqa: BLE001 - one bad pair must not stop the rest
                log.exception("PCIe pair failed: %s %s", link.name, p.name)
                notes.append(f"{p.name}: {type(e).__name__}: {e}")
                r = None
            if r is None:
                unsolved.append(p.name)
            else:
                pairs.append(r)
            if p.others:
                notes.append(f"{p.name}: runs through {', '.join(p.others)}.")
        skew = max((max(d) - min(d) for k in ("tx", "rx")
                    if (d := [r.delay_s for r in pairs if r.pair.role.kind == k])), default=0.0)
        if link.connector and not link.setup.board and link.setup.share is None:
            notes.append(f"{link.connector} is a connector, so this is taken as the system board "
                         "of the link. For an add-in card, or another split of the loss, set it.")
        if link.board != WHOLE and not any(p.caps for p in link.pairs):
            notes.append("No AC coupling capacitors were found. If a part at one end is a module, "
                         "it may carry them: check its datasheet.")
        if link.board == WHOLE and link.setup.share is None:
            notes.append("Both ends are on this board. The loss allowed has the root's package "
                         "taken off from Gen 3; the other end's package is not known.")
        out.append(LinkResult(link, pairs, judge(link, pairs, unsolved, targets), skew, notes))
    return PcieResult(out, s, left)


# --- JSON ------------------------------------------------------------------------------

def link_doc(r: LinkResult) -> dict[str, Any]:
    h = r.highest
    return {
        "name": r.link.name, "ends": list(r.link.ends), "width": r.link.width,
        "board": r.link.board, "wanted_generation": r.link.setup.want or None,
        "verdict": r.verdict, "highest_generation": h.gen.number if h else None,
        "highest": highest_text(r), "lane_skew_ps": r.lane_skew_s * 1e12,
        "reference_clock": list(r.link.clock.nets) if r.link.clock else None,
        "pairs": [{
            "name": p.pair.name, "role": p.pair.role.text, "nets": list(p.pair.nets),
            "pins": list(p.pins), "length_mm": p.length_mm, "skew_ps": p.skew_s * 1e12,
            "zdiff_ohm": list(p.zdiff) if p.zdiff else None,
            "capacitors": [{"part": d, "farad": v} for d, v in p.pair.caps], "vias": p.vias,
            "longest_stub_mm": p.stub_mm, "stub_resonance_hz": p.stub_hz,
            "loss_db": {g.label: p.at(p.il_db, g.nyquist_hz) for g in GENERATIONS},
            "return_loss_db": {g.label: p.at(p.rl_db, g.nyquist_hz) for g in GENERATIONS},
        } for p in r.pairs],
        "generations": [{
            "generation": g.gen.number, "gt_s": g.gen.gt_s, "verdict": g.verdict,
            "loss_allowed_db": g.allowed_db, "loss_allowed_from": g.allowed_from,
            "limited_by": g.limited_by,
            "checks": [vars(c) for c in g.checks]} for g in r.gens],
        "notes": list(r.notes)}


def result_doc(res: PcieResult) -> dict[str, Any]:
    return {"about": ABOUT, "links": [link_doc(r) for r in res.links],
            "skipped": list(res.skipped), "settings": res.settings.to_dict()}
