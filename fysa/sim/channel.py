"""Phase 5: high-speed channels, differential pairs and S-parameter export.

* **Differential pairs** come from the design (Altium's declared pairs,
  else ``X_P``/``X_N`` and ``X+``/``X-`` names; :mod:`fysa.importers.netclasses`).
  The two legs are scanned against each other (:mod:`fysa.coupling`) so the
  coupled stretches carry their real gap, and the pair is simulated as
  coupled lines with losses (:mod:`fysa.sim.loss`: skin effect, rough
  copper, wideband dielectric). Reported per pair: the differential
  impedance of each coupled stretch (field solver at the measured gap),
  how much of the route is uncoupled, intra-pair skew, differential
  insertion and return loss at Nyquist, and the eye.
* **Channel simulation**: the transmitter is a Thevenin source per leg
  (``tx_r_ohm``, ``tx_swing_v``, ``tx_rise_s``) driving opposite edges, the
  receiver a differential termination of twice ``tx_r_ohm``. The
  differential pulse response at the receiver gives a PRBS eye
  (superposition) and a peak-distortion worst case, optionally with
  transmit FFE taps and a receiver CTLE (:mod:`fysa.sim.eye`) and DFE
  (:mod:`fysa.sim.dfe`). The same pulse response gives the statistical eye
  (:mod:`fysa.sim.stateye`): the eye for random data at a target BER, its
  bathtub curves and a jitter budget. A
  single-ended net is the same with one leg terminated to ground.
* **Interface profiles**: a channel whose net class has a profile
  (:mod:`fysa.profiles`, through :mod:`fysa.targets`) runs at the profile's
  data rate, edge, swing and impedance, and is judged against its guide
  limits on loss, return loss, skew and the eye: PASS, WARN (within 10 % of
  a limit, or the impedance outside its window) or FAIL. Without a profile
  it runs with the simulation settings and fails only on a closed eye.
* **Mode conversion** (Scd21) of a pair is reported at Nyquist and plotted;
  it is information, not judged.
* **S-parameters**: the bare interconnect (no pin models) between chosen
  pins, as a Touchstone file (:mod:`fysa.sim.touchstone`) in 50 ohm per
  port. A pair exports as a 4-port (P and N at the transmitter, then at the
  receiver); any net as a 2-port (driver, receiver).
"""
from __future__ import annotations

import contextlib
import logging
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from fysa.sim import eye as eyemod
from fysa.sim import waveform as wf
from fysa.sim.circuit import GROUND
from fysa.sim.dfe import DfeResult
from fysa.sim.driver_setup import LegDrive
from fysa.sim.eye_mask import (
    FAIL,
    NOT_JUDGED,
    MaskChoice,
    MaskResult,
    judge_choice,
    judge_contour,
)
from fysa.sim.jitter import JitterBudget
from fysa.sim.models import DRIVER, RECEIVER, ModelSet
from fysa.sim.netcircuit import active_pins, build_net_circuit
from fysa.sim.netparams import single_to_mixed, z_to_s
from fysa.sim.settings import SimSettings
from fysa.sim.stimulus import DATA
from fysa.sim.stateye import StatEye, ber_contour
from fysa.sim.touchstone import Network, write_touchstone
from fysa.solver2d.batch import Count, run_all
from fysa.solver2d.board_xsec import pair_impedance, trace_impedance

log = logging.getLogger(__name__)


@dataclass
class PairSection:
    layer_id: int
    width_mm: float
    gap_mm: float
    length_mm: float
    zdiff: float


@dataclass
class ChannelResult:
    name: str
    kind: str                         # "pair" | "single"
    nets: tuple[str, ...]
    tx: str
    rx: str
    data_rate: float
    sections: list[PairSection] = field(default_factory=list)
    uncoupled_mm: float = 0.0
    length_mm: float = 0.0
    skew_s: float = 0.0
    il_db_nyquist: float = 0.0
    rl_db_nyquist: float = 0.0
    eye: eyemod.EyeMetrics | None = None
    pda: eyemod.PdaResult | None = None
    eye_wave: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    eye_spu: int = 32
    freqs: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    sdd21: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    sdd11: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    #: Differential to common mode conversion through the pair (Scd21);
    #: empty for a single-ended channel.
    scd21: np.ndarray = field(repr=False, default_factory=lambda: np.zeros(0))
    mode_conv_db_nyquist: float | None = None
    flagged: bool = False
    notes: list[str] = field(default_factory=list)
    #: Interface profile the channel was run and judged with (fysa.profiles).
    profile: str = ""
    profile_label: str = ""
    #: The impedance target of its class, if any (ohm, tolerance %).
    z_target: float | None = None
    z_tol_pct: float = 10.0
    #: PASS / WARN / FAIL, each check behind it, and what to keep in mind.
    verdict: str = "PASS"
    #: ``(page, verdict)`` of the Interfaces page that checks this pair against
    #: its own interface's limits (:func:`defer`).
    own: tuple[str, str] | None = None
    checks: list = field(default_factory=list)
    verdict_notes: list[str] = field(default_factory=list)
    #: The eye against its eye mask, if it has one (:func:`judge_mask`).
    mask: MaskResult | None = None
    #: The transmitter swing it was run with. A pair's Vp - Vn is +/- this.
    swing_v: float = 0.0
    #: The driver setup it was run with, in words ("" without one).
    driver_setup: str = ""
    #: The eye for random data at a BER (:class:`fysa.sim.stateye.StatEye`):
    #: ``stat_eye.contour`` is its boundary at the target BER, with FFE, CTLE
    #: and DFE in it (:func:`fysa.sim.stateye.ber_contour`). ``None`` when the
    #: setting is off.
    stat_eye: StatEye | None = None
    #: The receive DFE that was set (:class:`fysa.sim.dfe.DfeResult`), if any.
    dfe: DfeResult | None = None
    #: RJ, DJ and TJ at the target BER (:class:`fysa.sim.jitter.JitterBudget`).
    jitter: JitterBudget | None = None
    #: The receive equaliser in words ("" for none).
    equaliser: str = ""

    @property
    def standing(self) -> str:
        """The verdict that counts: its own page's, where it has one."""
        return self.own[1] if self.own is not None else self.verdict

    @property
    def reasons(self) -> str:
        if self.own is not None:
            return f"From the {self.own[0]} page"
        return "; ".join(f"{c.name} {c.value} (guide {c.limit})" for c in self.checks
                         if c.status in ("WARN", "FAIL"))

    @property
    def zdiff_range(self) -> tuple[float, float] | None:
        if not self.sections:
            return None
        z = [s.zdiff for s in self.sections]
        return min(z), max(z)


@dataclass
class ChannelSetResult:
    channels: list[ChannelResult]
    settings: SimSettings
    skipped: list[str] = field(default_factory=list)


# --- pins -------------------------------------------------------------------------

def _ends(board, project, nets: Sequence[str], models: ModelSet
          ) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """``(tx pins, rx pins)`` per leg: tagged roles, else IBIS outputs,
    else the first and last active part by designator."""
    tx, rx = [], []
    parts_per_leg = [active_pins(board, n) for n in nets]
    common = set.intersection(*[{d for d, _ in pp} for pp in parts_per_leg]) if all(
        parts_per_leg) else set()

    def pick(pp, role):
        for d, p in pp:
            if project is not None and project.pin_role(d, p) == role:
                return d, p
        return None
    for pp in parts_per_leg:
        if not pp:
            return [], []
        t = pick(pp, "driver")
        r = pick(pp, "receiver")
        cand = [dp for dp in pp if dp[0] in common] or pp
        cand = sorted(cand)
        if t is None:
            t = next((dp for dp in cand if models.driver_setup(*dp) is not None), None)
        if t is None:
            ib = [dp for dp in cand if models.part(dp[0]).get("ibis")
                  and models.pin_model(dp[0], dp[1], DRIVER, SimSettings()).kind == DRIVER]
            t = ib[0] if ib else cand[0]
        if r is None:
            others = [dp for dp in cand if dp[0] != t[0]] or [dp for dp in pp if dp != t]
            r = others[-1] if others else t
        tx.append(t)
        rx.append(r)
    return tx, rx


# --- pair geometry ------------------------------------------------------------------

def pair_stretches(board, pos: str, neg: str, curves=None) -> list:
    """Coupled stretches between the two legs (the coupling scan with one
    leg as aggressor and the other as victim). *curves*: the coupling curves
    to use (:class:`fysa.solver2d.coupling_xsec.CouplingCurves`)."""
    from fysa.coupling import ScanSettings, run_scan
    from fysa.project_file import ProjectFile
    p = ProjectFile()
    p.set_net_tag(pos, "aggressor")
    p.set_net_tag(neg, "victim")
    res = run_scan(board, p, ScanSettings(rise_time_ns=0.05), curves=curves)
    return [s for pr in res.pairs for s in pr.stretches]


def _pair_width(s) -> float:
    return (s.agg_width_mm + s.vic_width_mm) / 2 or 0.1


def solve_gaps(board, stretches: Sequence, count: Count | None = None,
               stopped: Callable[[], bool] = lambda: False) -> None:
    """Solve the cross-sections :func:`pair_sections` needs for *stretches*,
    several at once. One that fails is left for it to report."""
    def solve(lid: int, w: float, gap: float) -> None:
        with contextlib.suppress(Exception):
            pair_impedance(board.stackup, lid, w, gap)
    keys = dict.fromkeys((s.agg_layer, round(_pair_width(s), 5), round(s.spacing_mm, 5))
                         for s in stretches if s.agg_layer == s.vic_layer)
    run_all([lambda k=k: solve(*k) for k in keys], count, stopped)


def pair_sections(board, stretches: Sequence) -> list[PairSection]:
    out = []
    for s in stretches:
        if s.agg_layer != s.vic_layer:
            continue
        w = _pair_width(s)
        try:
            zd = pair_impedance(board.stackup, s.agg_layer, w, s.spacing_mm).zdiff
        except Exception as e:  # noqa: BLE001
            log.debug("pair impedance failed: %s", e)
            continue
        out.append(PairSection(s.agg_layer, w, s.spacing_mm, s.length_mm, zd))
    return out


# --- simulation --------------------------------------------------------------------

def simulate_channel(board, project, nets: Sequence[str], *, name: str = "",
                     settings: SimSettings | None = None, models: ModelSet | None = None,
                     profile=None, target=None) -> ChannelResult | None:
    """A pair (two nets) or a single-ended net through its channel. With a
    *profile* (:class:`fysa.profiles.Profile`) that sets a data rate, the
    channel runs at the profile's rate, edge, swing and impedance, and is
    judged against its limits. A driver setup on the transmitting pins
    (:mod:`fysa.sim.driver_setup`) replaces the swing, edges and source
    impedance of both; *target* (:class:`fysa.targets.Target`) sets
    the impedance window."""
    s = settings or SimSettings()
    mset = models or ModelSet()
    nets = list(nets)
    if profile is not None and profile.has_channel:
        s = replace(
            s, data_rate_bps=profile.data_rate_bps,
            tx_rise_s=profile.tx_rise_s or s.tx_rise_s,
            tx_swing_v=profile.tx_swing_v or s.tx_swing_v,
            tx_r_ohm=(profile.z_ohm / 2 if profile.diff else profile.z_ohm))
    tx, rx = _ends(board, project, nets, mset)
    if not tx:
        return None
    # A bit rate set on the driver comes before the settings' and the profile's.
    act = mset.activity(*tx[0], s)
    if act.own and act.kind == DATA:
        s = replace(s, data_rate_bps=act.hz)
    is_pair = len(nets) == 2
    stretches = pair_stretches(board, nets[0], nets[1]) if is_pair else []
    roles = {**dict.fromkeys(tx, DRIVER), **dict.fromkeys(rx, RECEIVER)}
    names = {k: f"tx{i}" for i, k in enumerate(tx)}
    s_tx = replace(s, driver_r_ohm=s.tx_r_ohm, rise_s=s.tx_rise_s, v_io=s.tx_swing_v,
                   receiver_c_f=0.0)
    nc = build_net_circuit(board, nets, stretches=stretches, roles=roles, drivers=names,
                           settings=s_tx, models=ModelSet(pins=mset.pins, drivers=mset.drivers),
                           depth=0)
    if any(k not in nc.pin_nodes for k in [*rx, *tx]) or len(nc.sources) != len(tx):
        return None
    rx_nodes = [nc.pin_nodes[k] for k in rx]
    tx_nodes = [nc.pin_nodes[k] for k in tx]
    if is_pair:
        nc.circuit.add_r(rx_nodes[0], rx_nodes[1], 2 * s.tx_r_ohm)
    else:
        nc.circuit.add_r(rx_nodes[0], GROUND, s.tx_r_ohm)
    ui = 1.0 / s.data_rate_bps
    # What each leg's source does. A pair's settings swing is what each leg
    # moves by into its load, the |VOD| a datasheet gives, so Vp - Vn runs from
    # -swing to +swing: twice the swing peak to peak. The sources behind it sit
    # in series with a load of their own size, which halves them, so they step
    # by twice the swing (as the pre-layout driver made from this pair does). A
    # single-ended swing is the source's own, before its load, and so is every
    # driver setup's.
    drives = [nc.pin_models[k].drive for k in tx]
    legs = [d or LegDrive(0.0, s.tx_swing_v * (2 if is_pair else 1), s.tx_r_ohm,
                          s.tx_rise_s, s.tx_rise_s) for d in drives]
    rise = min(min(d.rise_s, d.fall_s) for d in legs)
    # Sixteen samples an edge: with four, the drawn edge is up to 3 % of the
    # swing out on its corners, and the solve takes about as long.
    spu = int(min(max(16, math.ceil(ui / (rise / 16))), 256))
    n_ui = 256
    period = ui * n_ui
    stim = wf.bit(ui, rise, period)
    n = min(int(max(s.fmax(rise), 2.5 * s.data_rate_bps) * period), n_ui * spu // 2 - 1)
    f = stim.freqs(n)
    sol = nc.circuit.solve(f)

    def vd(src: str) -> np.ndarray:
        if is_pair:
            return sol.transfer(rx_nodes[0], src) - sol.transfer(rx_nodes[1], src)
        return sol.transfer(rx_nodes[0], src)
    # The response to a bit whose edges are both the 0-to-1 edge, and what a
    # 1-to-0 edge adds to it where the two differ. The N leg falls where the
    # pattern rises, so a pair with equal legs has the same edge both ways.
    c = np.zeros(len(f), complex)
    c_fall = np.zeros(len(f), complex)
    for i, d in enumerate(legs):
        hi = (-1.0 if i else 1.0) * d.swing * vd(f"tx{i}") * np.exp(-2j * np.pi * f * d.delay_s)
        up, down = (d.fall_s, d.rise_s) if i else (d.rise_s, d.fall_s)
        c = c + wf.bit(ui, up, period).harmonics(n) * hi
        if up != down:
            c_fall = c_fall + wf.edge_change(up, down, period).harmonics(n) * hi
    if is_pair:
        r_t = 2 * s.tx_r_ohm
        swing_pp = 2.0 * s.tx_swing_v if not any(drives) else (
            sum(d.swing for d in legs) * r_t / (r_t + sum(d.r_ohm for d in legs)))
        amp = swing_pp / 2
    else:
        amp = swing_pp = legs[0].swing
    taps = s.ffe()

    def received(coeffs: np.ndarray, ctle: np.ndarray | None = None) -> np.ndarray:
        if ctle is not None:
            coeffs = coeffs * ctle
        elif s.ctle_db > 0:
            fn = s.data_rate_bps / 2
            coeffs = coeffs * eyemod.ctle_response(
                f, -s.ctle_db, fn / 10 ** (s.ctle_db / 20), fn, 2 * fn)
        _t, y = wf.synthesize(coeffs, period, n_ui * spu)
        return eyemod.ffe(y, taps, spu) if taps else y
    bits = eyemod.prbs(int(s.prbs_order), 1023 if int(s.prbs_order) > 7 else 127 * 4)

    def build(ctle: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
        """The pulse response and the PRBS waveform at the receiver, with
        the settings' CTLE or the response *ctle* in its place."""
        p_short = received(c, ctle)[: 64 * spu]
        wave = eyemod.waveform_from_pulse(p_short, bits, spu, v_high=0.5, v_low=-0.5)
        if np.any(c_fall):
            bump = received(c_fall, ctle)[: len(p_short)]
            wave = eyemod.add_falling_edges(wave, bump, bits, spu)
            p_short = p_short.copy()
            p_short[spu:] += bump[: len(p_short) - spu]
        return p_short, wave
    p_short, wave = build()
    # The receive DFE, the statistical (BER) eye and the jitter budget; a
    # profile's reference equaliser replaces the settings' CTLE and DFE.
    from fysa.sim import chanstat
    rx_eq = profile.rx_eq if profile is not None and profile.has_channel else None
    stats = chanstat.analyse(build, p_short, wave, bits, spu, f, s, rx_eq)
    p_short, wave = stats.pulse, stats.wave
    try:
        met = eyemod.eye_metrics(wave, spu, bits=bits,
                                 max_delay_ui=eyemod.delay_search_ui(p_short, spu))
    except Exception as e:  # noqa: BLE001
        log.debug("eye metrics failed: %s", e)
        met = None
    pda = eyemod.peak_distortion(p_short, spu, v_high=0.5, v_low=-0.5)
    # S-parameters of the bare interconnect at the same frequencies.
    fr = np.geomspace(1e6, max(s.data_rate_bps * 2, 1e9), 201)
    sp = export_sparams(board, nets, [*tx, *rx], None, freqs=fr, stretches=stretches,
                       settings=s)
    nyq = s.data_rate_bps / 2
    k = int(np.argmin(np.abs(fr - nyq)))
    scd21 = np.zeros(0)
    if is_pair:
        mm = single_to_mixed(sp.s, [(0, 1), (2, 3)])
        sdd21, sdd11 = mm.sdd[:, 1, 0], mm.sdd[:, 0, 0]
        scd21 = mm.scd[:, 1, 0]
    else:
        sdd21, sdd11 = sp.s[:, 1, 0], sp.s[:, 0, 0]
    g = nc.graph
    length = sum(p.length_mm for p in g.lines) + sum(p.length_mm * 2 for p in g.coupled)
    sections = pair_sections(board, stretches) if is_pair else []
    coupled = sum(x.length_mm for x in sections)
    skew = 0.0
    if is_pair:
        from fysa.sim.si import path_delays
        d0 = path_delays(board, g, tx_nodes[0]).get(rx_nodes[0], 0.0)
        d1 = path_delays(board, g, tx_nodes[1]).get(rx_nodes[1], 0.0)
        skew = abs(d0 - d1)
    res = ChannelResult(
        name=name or " / ".join(nets), kind="pair" if is_pair else "single", nets=tuple(nets),
        tx=", ".join(f"{d}.{p}" for d, p in tx), rx=", ".join(f"{d}.{p}" for d, p in rx),
        data_rate=s.data_rate_bps, sections=sections,
        uncoupled_mm=max(0.0, (length / 2 if is_pair else length) - coupled),
        length_mm=length / 2 if is_pair else length, skew_s=skew,
        il_db_nyquist=float(-20 * np.log10(max(abs(sdd21[k]), 1e-12))),
        rl_db_nyquist=float(-20 * np.log10(max(abs(sdd11[k]), 1e-12))),
        eye=met, pda=pda, eye_wave=wave, eye_spu=spu, freqs=fr, sdd21=sdd21, sdd11=sdd11,
        scd21=scd21, notes=[*nc.notes, *stats.notes], swing_v=amp,
        stat_eye=stats.stat_eye, dfe=stats.dfe, jitter=stats.jitter,
        equaliser=stats.equaliser)
    found = mset.driver_setup(*tx[0])
    if found is not None and drives[0] is not None:
        res.driver_setup = found[1].describe()
        slow = max(max(d.rise_s, d.fall_s) for d in legs)
        if slow / 0.8 > ui:
            res.notes.append(f"The driver setup's {slow * 1e12:g} ps edge is longer than a bit "
                             f"({ui * 1e12:.4g} ps): the driver never reaches its levels.")
    if act.clock_eye:
        res.notes.append(f"The driver is set to a {act.describe()}. A channel is run with random "
                         "data, so this is not that clock; the Signal Integrity tab runs it.")
    if is_pair and any(drives) and not all(drives):
        res.notes.append("Only one leg has a driver setup; the other uses the channel settings.")
    if is_pair and scd21.size:
        res.mode_conv_db_nyquist = float(20 * np.log10(max(abs(scd21[k]), 1e-12)))
    # The impedance window: the class's target, else (a pair) the settings'.
    if target is not None:
        res.z_target, res.z_tol_pct = target.z_ohm, target.tol_pct
    elif is_pair:
        res.z_target, res.z_tol_pct = s.zdiff_target_ohm, s.zdiff_tol_pct
    from fysa import profiles as prof
    z_range = res.zdiff_range
    if not is_pair and g.lines:
        zs = [trace_impedance(board.stackup, p.layer_id, p.trace_width_mm).z0
              for p in g.lines]
        z_range = (min(zs), max(zs))
    v = prof.judge(profile=profile, z_range=z_range, z_target=res.z_target,
                   z_tol_pct=res.z_tol_pct, il_db=res.il_db_nyquist, rl_db=res.rl_db_nyquist,
                   skew_s=skew, max_skew_s=s.max_skew_s,
                   eye_height_v=met.height_v if met is not None else None,
                   eye_width_ui=met.width_ui if met is not None else None,
                   swing_v=swing_pp, is_pair=is_pair,
                   ber_eye_height_v=stats.stat_eye.height_v if stats.stat_eye else None,
                   ber_eye_width_ui=stats.stat_eye.width_ui if stats.stat_eye else None,
                   ber=stats.stat_eye.target_ber if stats.stat_eye else None,
                   equaliser=stats.equaliser, reference_equaliser=stats.reference)
    res.verdict, res.checks, res.verdict_notes = v.status, v.checks, v.notes
    if profile is not None:
        res.profile, res.profile_label = profile.id, profile.label
    judge_mask(res, s)
    return res


#: The name of the eye mask's line in a channel's checks.
MASK_CHECK = "eye mask"


def judge_mask(res: ChannelResult, s: SimSettings) -> None:
    """Hold the eye of *res* to the mask *s* sets, as one of the checks behind
    its verdict (again, when the mask changes, without a new run)."""
    from fysa import profiles as prof
    choice = MaskChoice.from_dict(vars(s))
    res.mask = None
    mask = choice.mask(res.profile)
    if res.eye_wave.size and mask is not None:
        eye = None
        try:
            eye = eyemod.eye_diagram(res.eye_wave, res.eye_spu, max_traces=0)
        except ValueError as e:
            log.debug("no eye to hold to a mask: %s", e)
        contour = ber_contour(res, mask.ber) if mask.needs and mask.diff else None
        if contour is not None:
            # The statistical eye has its own jitter; the mask's allowance
            # stands for it only where none was set.
            own = s.rj_rms_ui > 0
            res.mask = judge_contour(
                contour, mask, diff=res.kind == "pair", rate_bps=res.data_rate,
                point=choice.mask_point, equaliser=res.equaliser,
                jitter_known=own or choice.mask_jitter_ui > 0,
                jitter_ui=0.0 if own else choice.mask_jitter_ui, eye=eye)
        elif eye is not None:
            res.mask = judge_choice(eye, choice, diff=res.kind == "pair",
                                    rate_bps=res.data_rate, profile=res.profile)
    v = prof.Verdict()
    for c in res.checks:
        if c.name != MASK_CHECK:
            v.add(c.name, c.value, c.limit, c.status)
    m = res.mask
    if m is not None:
        outer = m.status == FAIL and m.margin_pct >= 0
        v.add(MASK_CHECK, "past its outer limit" if outer else m.margin_text,
              f"clear of {m.mask.label}", prof.INFO if m.status == NOT_JUDGED else m.status)
    res.verdict, res.checks = v.status, v.checks
    res.flagged = v.status != prof.PASS


def export_sparams(board, nets: Sequence[str], ports: Sequence[tuple[str, str] | str],
                   path: str | Path | None, *, freqs: np.ndarray | None = None,
                   stretches: Sequence = (), z_ref: float = 50.0,
                   settings: SimSettings | None = None) -> Network:
    """The bare interconnect of *nets* between pin *ports*, as S-parameters
    (and a Touchstone file at *path* unless ``None``). A port can also be a
    node of the nets' graph: an end of the copper that has no pin."""
    s = settings or SimSettings()
    f = np.asarray(freqs if freqs is not None else np.linspace(10e6, 20e9, 1000), float)
    nc = build_net_circuit(board, nets, stretches=stretches, settings=s, depth=0,
                           include_pins=False,
                           port_nodes=[k for k in ports if isinstance(k, str)])
    names = [k if isinstance(k, str) else f"{k[0]}.{k[1]}" for k in ports]
    nodes = []
    for k, label in zip(ports, names, strict=True):
        if isinstance(k, str):
            node = k if k in nc.graph.node_xy else None
        else:
            node = nc.pin_nodes.get(k)
        if node is None:
            raise KeyError(f"{label} is not on {', '.join(nets)}")
        nodes.append(node)
    # A little series resistance per port keeps the Z matrix finite where a
    # port is shorted to another (two pins on one node).
    z = nc.circuit.port_impedance(f, [(n, GROUND) for n in nodes])
    sm = z_to_s(z, z_ref)
    net = Network(freqs_hz=f, s=sm, z0=np.full(len(ports), z_ref), comments=[
        f"FYSA bare interconnect of {', '.join(nets)}", "ports: " + ", ".join(names)],
        ports=names)
    if path is not None:
        write_touchstone(path, net, port_names=names)
    return net


def run_channels(board, project, *, pairs: Sequence | None = None,
                 singles: Sequence[str] = (), settings: SimSettings | None = None,
                 models: ModelSet | None = None,
                 progress: Callable[[str], None] | None = None) -> ChannelSetResult:
    """Phase 5 on the design's differential pairs (or *pairs*) and any
    single-ended *singles*."""
    s = settings or SimSettings.from_dict(project.sim_settings if project else None)
    mset = models or ModelSet.from_dict(project.models if project else None)
    say = progress or (lambda _m: None)
    if pairs is None:
        from fysa.importers.netclasses import design_classes
        pairs = list(design_classes(board).diff_pairs)
    out: list[ChannelResult] = []
    skipped: list[str] = []
    jobs: list[tuple[str, list[str]]] = [(p.name, [p.positive, p.negative]) for p in pairs]
    jobs += [(n, [n]) for n in singles]
    from fysa import profiles as prof
    from fysa.targets import net_targets
    try:
        targets = net_targets(board, project)
    except Exception as e:  # noqa: BLE001 - targets are optional
        log.debug("No class targets: %s", e)
        targets = {}
    for i, (name, nets) in enumerate(jobs):
        say(f"Channel: {i + 1} of {len(jobs)} ({name})")
        if not all(n in board.nets for n in nets):
            skipped.append(f"{name}: not on this board")
            continue
        t = next((targets[n] for n in nets if n in targets), None)
        # A single-ended target on a pair's class says nothing about Zdiff.
        if t is not None and t.diff != (len(nets) == 2):
            t = None
        try:
            r = simulate_channel(board, project, nets, name=name, settings=s, models=mset,
                                 profile=prof.get(t.profile) if t is not None else None,
                                 target=t)
        except Exception as e:  # noqa: BLE001 - one bad channel must not stop the rest
            log.exception("Channel failed for %s", name)
            skipped.append(f"{name}: {type(e).__name__}: {e}")
            continue
        if r is None:
            skipped.append(f"{name}: no transmitter and receiver found")
            continue
        out.append(r)
    return ChannelSetResult(worst_first(out), s, skipped)


def defer(channels: Sequence[ChannelResult], pages: Mapping[str, Mapping[str, str]]) -> None:
    """Give each pair that an interface's own page checks that page's verdict,
    so that the two cannot disagree. *pages* is net -> verdict by page name."""
    rank = {"FAIL": 0, "WARN": 1, "UNCHECKED": 2, "PASS": 3}
    for c in channels:
        c.own = next(((page, min((got[n] for n in c.nets), key=lambda v: rank.get(v, 4)))
                      for page, got in pages.items() if all(n in got for n in c.nets)), None)


def worst_first(channels: Sequence[ChannelResult]) -> list[ChannelResult]:
    rank = {"FAIL": 0, "WARN": 1, "PASS": 2}
    return sorted(channels, key=lambda r: (rank.get(r.standing, 3),
                                           r.eye.height_v if r.eye else 0.0))


def single_impedance(board, layer_id: int, width_mm: float) -> float:
    return trace_impedance(board.stackup, layer_id, width_mm).z0
