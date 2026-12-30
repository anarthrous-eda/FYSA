"""Report sections for the simulation phases.

Each phase's result becomes a :class:`fysa.report.model.SimSection`, a
titled table with a note and a status per row, which the HTML and PDF
renderers draw the same way. Flagged rows also become findings, and the
simulation settings in force are added to the report's assumptions so a
reader can see every number that was assumed rather than read from the
design.
"""
from __future__ import annotations

from fysa.report.model import PASS, WARN, Finding, SimSection
from fysa.sim.fmt import eng
from fysa.sim.settings import SimSettings, settings_fields

#: Rows per section.
MAX_ROWS = 40


def noise_section(noise, supply=None) -> tuple[SimSection, list[Finding]]:
    budgets = {b.victim: b for b in (supply.budgets if supply else [])}
    rows, statuses = [], []
    for v in noise.victims[:MAX_ROWS]:
        b = budgets.get(v.victim)
        paths = b.by_path() if b else {}
        total = b.peak_v if b else v.peak_rx_v
        inband = b.inband_rms_v if b else v.inband_rms_v
        rows.append([v.victim, v.source_pin or "-", v.receiver_pin or "-",
                     eng(v.band_hz, "Hz"), eng(v.peak_rx_v, "V"),
                     eng(paths.get("supply", 0.0), "V"), eng(total, "V"), eng(inband, "V"),
                     eng(v.rectified_v, "V"),
                     v.aggressors[0].aggressor if v.aggressors else "-"])
        statuses.append(WARN if total > noise.settings.noise_limit_v else PASS)
    s = noise.settings
    note = (f"{len(noise.victims)} victims simulated with their {s.max_aggressors} most coupled "
            f"aggressors, as coupled transmission lines with every part and pin around them. "
            f"Aggressors switch at {s.clock_hz / 1e6:g} MHz with {s.rise_s * 1e9:g} ns edges "
            f"({s.pattern} activity)"
            + (f", except {own}" if (own := noise.own_stimuli()) else "") + "; peaks add every path with the edges aligned (worst "
            "case), in-band noise is the rms below the victim's own filter corner at its "
            "receiver. Supply-path figures use "
            + ("FYPA's PDN export where a file covers the rail, else " if supply else "")
            + "an estimated rail impedance (each line in FYSA's Noise tab says which). "
            "Return-path ground bounce is listed in FYSA's "
            "Noise tab as a warning and is not in these totals.")
    findings = []
    over = [r for r, st in zip(noise.victims, statuses, strict=False) if st == WARN]
    if over:
        findings.append(Finding(WARN, f"{len(over)} victims above the "
                                f"{eng(s.noise_limit_v, 'V')} noise limit",
                                f"Worst: {over[0].victim}."))
    sec = SimSection(
        id="noise", title="Crosstalk and supply noise", note=note,
        columns=["Victim", "Source", "Receiver", "Band", "Crosstalk peak", "Supply peak",
                 "Total peak", "In-band rms", "Rectified", "Worst aggressor"],
        rows=rows, statuses=statuses)
    return sec, findings


def si_sections(si) -> tuple[list[SimSection], list[Finding]]:
    s = si.settings
    rows, statuses = [], []
    accurate = [r.accurate for r in si.nets[:MAX_ROWS] if r.accurate is not None]
    masked = [r.mask for r in si.nets[:MAX_ROWS] if r.mask is not None]
    for r in si.nets[:MAX_ROWS]:
        mono = all(q.monotonic for q in r.receivers)
        rows.append([r.net, r.driver, f"{r.z0:.1f} Ω", f"{r.length_mm:.1f} mm",
                     eng(r.delay_s, "s"), f"{r.worst_overshoot:.1%}", "yes" if mono else "no",
                     f"{r.suggested_r:g} Ω" if r.suggested_r else "-",
                     "-" if r.overshoot_terminated is None
                     else f"{r.overshoot_terminated:.1%}",
                     "-" if r.eye is None else eng(r.eye.height_v, "V")])
        if masked:
            rows[-1].append(_mask_cell(r.mask))
        if accurate:
            a = r.accurate
            rows[-1].append("-" if a is None else f"{a.worst_overshoot:.1%} ({a.corner})"
                            + ("" if a.monotonic else ", not monotonic"))
        statuses.append(WARN if r.needs_attention else PASS)
    nets = SimSection(
        id="si", title="Reflections and termination",
        note=(f"{len(si.nets)} nets from their driver (IBIS-linearised, or {s.driver_r_ohm:g} Ω "
              f"with {s.rise_s * 1e9:g} ns edges) to every receiver"
              + ("; receiver voltages clipped where their clamps conduct (an estimate)"
                 if s.rx_clamps else "; linear (no clamps)")
              + ". Flagged: overshoot over "
              f"{s.overshoot_limit:.0%} or a non-monotonic edge; the series R is Z0 minus the "
              "driver's resistance (E24), with the overshoot it leaves. On a net with several "
              "receivers each figure is the worst receiver's."
              + (f" {len(accurate)} nets were also run with their full IBIS tables (Accurate, at "
                 "the IBIS corner shown); that result decides their verdict." if accurate
                 else "") + _mask_note(masked)),
        columns=["Net", "Driver", "Z0", "Length", "Delay", "Overshoot", "Monotonic",
                 "Series R", "With R", "Eye height"] + (["Eye mask"] if masked else [])
        + (["Accurate overshoot"] if accurate else []),
        rows=rows, statuses=statuses)
    brows, bstat = [], []
    for b in si.buses[:MAX_ROWS]:
        brows.append([b.name, str(len(b.nets)), eng(b.skew_s, "s"),
                      "-" if b.round_trip_margin_s is None else eng(b.round_trip_margin_s, "s"),
                      b.detail])
        bstat.append(WARN if b.flagged else PASS)
    buses = SimSection(
        id="timing", title="Bus timing",
        note=(f"Nets grouped by the parts they connect. Skew limit {eng(s.max_skew_s, 's')}; "
              f"the round trip uses tco {eng(s.tco_s, 's')} and setup {eng(s.tsu_s, 's')}."),
        columns=["Bus", "Nets", "Skew", "Round-trip margin", "Detail"], rows=brows,
        statuses=bstat)
    srows, sstat = [], []
    for v in [x for x in si.stubs if x.flagged][:MAX_ROWS]:
        srows.append([v.net, f"{v.x:.2f}, {v.y:.2f}",
                      f"{v.stub_mm:.2f} mm" + (f" (back-drilled, {v.backdrill})"
                                               if v.backdrill else ""),
                      eng(v.f_res_hz, "Hz")])
        sstat.append(WARN)
    stubs = SimSection(
        id="stubs", title="Via stubs",
        note=(f"{len(si.stubs)} via stubs; listed are those resonating below "
              f"{s.via_stub_factor:g}× the signal's knee frequency."),
        columns=["Net", "At (mm)", "Stub", "Resonance"], rows=srows, statuses=sstat)
    findings = []
    n_bad = sum(r.needs_attention for r in si.nets)
    if n_bad:
        findings.append(Finding(WARN, f"{n_bad} nets with overshoot or non-monotonic edges",
                                "Series terminations are suggested in the SI section."))
    late = [b for b in si.buses if b.round_trip_margin_s is not None
            and b.round_trip_margin_s < 0]
    if late:
        findings.append(Finding(WARN, f"{len(late)} buses miss the round-trip timing",
                                f"Worst: {late[0].name}."))
    return [nets, buses, stubs], findings


def _mask_cell(m) -> str:
    return "-" if m is None else m.margin_text


def _mask_note(masks: list) -> str:
    """What the eyes were held to, for a section's note."""
    if not masks:
        return ""
    from fysa.sim.eye_mask import CAVEAT
    named = dict.fromkeys(f"{m.mask.label}: {m.mask.source()}" for m in masks)
    why = dict.fromkeys(f"Not judged against {m.mask.label}: {m.why}." for m in masks if not m.judged)
    return (" Eye mask: how far the mask can grow before a bit touches it (negative: must "
            "shrink). " + " ".join([*named, *why]) + f" {CAVEAT}")


def _ber_note(ch) -> str:
    """What the "Eye at BER" column is, for the channel section's note."""
    s = ch.settings
    bers = sorted({c.stat_eye.target_ber for c in ch.channels if c.stat_eye is not None})
    if not bers:
        return ""
    jit = [f"{v:g} UI {name}" for v, name in ((s.rj_rms_ui, "rms random jitter"),
                                              (s.dj_pp_ui, "dual-Dirac deterministic jitter"),
                                              (s.sj_pp_ui, "sinusoidal jitter")) if v]
    if s.rx_noise_v:
        jit.append(f"{eng(s.rx_noise_v, 'V')} rms receiver noise")
    return ("Eye at BER is the statistical eye for random data at a bit error ratio of "
            f"{' or '.join(f'{b:g}' for b in bers)} (tallest opening, and width at the "
            "threshold), from the pulse response after the transmit FFE, the receive CTLE "
            "and the DFE, with " + (", ".join(jit) if jit else "no jitter or noise set, so "
                                    "inter-symbol interference only")
            + "; it has no crosstalk, no clock recovery and no DFE error propagation. Total "
            "jitter is the dual-Dirac DJ + 2 Q RJ fitted to its timing bathtub. ")


def channel_section(ch) -> tuple[SimSection, list[Finding]]:
    s = ch.settings
    rows, statuses = [], []
    masked = [c.mask for c in ch.channels[:MAX_ROWS] if c.mask is not None]
    for c in ch.channels[:MAX_ROWS]:
        zr = c.zdiff_range
        rows.append([c.name, c.kind, "-" if zr is None else f"{zr[0]:.0f}-{zr[1]:.0f} Ω",
                     f"{c.length_mm:.1f} mm", f"{c.uncoupled_mm:.1f} mm", eng(c.skew_s, "s"),
                     f"{c.il_db_nyquist:.2f} dB", f"{c.rl_db_nyquist:.1f} dB",
                     "-" if c.eye is None else eng(c.eye.height_v, "V"),
                     "-" if c.eye is None else f"{c.eye.width_ui:.2f} UI",
                     "-" if c.stat_eye is None else
                     f"{eng(c.stat_eye.height_v, 'V')}, {c.stat_eye.width_ui:.2f} UI",
                     "-" if c.jitter is None else f"{c.jitter.tj_ui:.2f} UI",
                     c.equaliser or "-",
                     "-" if c.mode_conv_db_nyquist is None
                     else f"{c.mode_conv_db_nyquist:.0f} dB",
                     *([_mask_cell(c.mask)] if masked else []),
                     c.profile_label or "-", c.reasons or "-"])
        statuses.append(WARN if c.standing == "UNCHECKED" else c.standing)
    findings = []
    fails = [c for c in ch.channels if c.standing == "FAIL"]
    warns = [c for c in ch.channels if c.standing == "WARN"]
    if fails:
        findings.append(Finding(WARN, f"{len(fails)} channels fail their checks",
                                f"Worst: {fails[0].name} ({fails[0].reasons})."))
    if warns:
        findings.append(Finding(WARN, f"{len(warns)} channels with warnings",
                                f"First: {warns[0].name} ({warns[0].reasons})."))
    sec = SimSection(
        id="channels", title="Differential pairs and channels",
        note=(f"{len(ch.channels)} channels at {eng(s.data_rate_bps, 'b/s')} with losses "
              f"(skin effect, {s.roughness_um:g} µm rms roughness, wideband dielectric"
              f"{', microstrip dispersion on single traces' if s.dispersion else ''}); "
              f"transmitter {s.tx_swing_v:g} V, {s.tx_r_ohm:g} Ω, {eng(s.tx_rise_s, 's')}; "
              "eye from PRBS superposition. "
              + _ber_note(ch) +
              "A channel whose net class has an interface "
              "profile runs at the profile's rate, edge, swing and impedance and is judged "
              "against its guide limits (not a standard's compliance limits); others fail on "
              "an eye under 10 % of the swing and warn on skew over the limit or a coupled "
              f"section outside {s.zdiff_target_ohm:g} Ω ± {s.zdiff_tol_pct:g} % (or the "
              "class's target). Mode conversion (Scd21) is information." + _mask_note(masked)),
        columns=["Channel", "Kind", "Zdiff", "Length", "Uncoupled", "Skew", "IL at Nyquist",
                 "RL at Nyquist", "Eye height", "Eye width", "Eye at BER", "Total jitter",
                 "Receive equaliser", "Mode conv.", *(["Eye mask"] if masked else []),
                 "Profile", "Why"],
        rows=rows, statuses=statuses)
    return sec, findings


def settings_assumptions(s: SimSettings) -> list[str]:
    """One line per simulation setting group, with the values used."""
    groups: dict[str, list[str]] = {}
    for name, meta, _default in settings_fields():
        v = getattr(s, name)
        scale = meta.get("scale", 1.0) or 1.0
        unit = meta.get("unit", "")
        if isinstance(v, bool):
            text = "on" if v else "off"
        elif isinstance(v, (int, float)):
            text = f"{v / scale:g} {unit}".strip()
        else:
            text = str(v) or "-"
        groups.setdefault(meta.get("group", ""), []).append(f"{meta['label'].lower()} {text}")
    return [f"Simulation, {g.lower()}: " + "; ".join(items) + "."
            for g, items in groups.items()]
