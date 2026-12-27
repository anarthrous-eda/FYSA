"""Report sections for the DDR memory interface timing
(:mod:`fysa.sim.ddr`): the byte lanes, the clock and address group, and the
checks with the tier of each limit (a datasheet table, a vendor layout
rule, FYSA's guide, or the user's input)."""
from __future__ import annotations

from fysa.report.model import FAIL, PASS, WARN, Finding, SimSection
from fysa.sim.ddr import ABOUT, DIRECTIONS

#: Report status of a check's status (INFO rows are listed as passing).
_STATUS = {"PASS": PASS, "WARN": WARN, "FAIL": FAIL, "INFO": PASS}


def _ps(v: float | None) -> str:
    return "-" if v is None else f"{v * 1e12:+.1f} ps"


def ddr_sections(res) -> tuple[list[SimSection], list[Finding]]:
    lanes, l_status, clock, c_status, checks, k_status = [], [], [], [], [], []
    findings: list[Finding] = []
    heads = []
    for r in res.interfaces:
        t = r.timing
        name = r.interface.name
        heads.append(f"{name}: {t.label}" + (f"-{t.speed}" if t.speed else "")
                     + (f", UI {t.ui_s * 1e12:.0f} ps" if t.ui_s > 0 else ", rate not known")
                     + f", {r.topology}"
                     + (f"; assumed: {'; '.join([*r.interface.assumptions, *t.assumed])}"
                        if r.interface.assumptions or t.assumed else "")
                     + (f"; not set: {', '.join(t.missing)}" if t.missing else ""))
        for lt in r.lanes:
            for d in DIRECTIONS:
                q = r.lane_quality(lt.lane, d)
                sp = q.strobe if q is not None else None
                m = q.margin if q is not None else None
                bits = q.bits if q is not None else []
                w = min((e.width_net_ui for e in bits), default=None)
                h = min((e.height_net_v for e in bits), default=None)
                lanes.append([
                    name, str(lt.lane), lt.memory, d,
                    f"{_ps(lt.dq_dqs_min_s)} to {_ps(lt.dq_dqs_max_s)}", _ps(lt.dq_spread_s),
                    _ps(lt.dqs_pair_skew_s), _ps(lt.ck_minus_dqs_s),
                    "-" if w is None else f"{w:.2f} UI", "-" if h is None else f"{h:.2f} V",
                    _ps(sp.mid_s if sp else None), _ps(m.setup_s if m else None),
                    _ps(m.hold_s if m else None), _ps(m.centred_s if m else None),
                    _ps(m.per_bit_s if m else None)])
                bad = m is not None and m.complete and m.centred_s < 0
                l_status.append(FAIL if bad else PASS)
        for c in r.clock:
            v = c.ck_minus_net_s.values()
            m = c.margin
            clock.append([name, c.memory, _ps(c.t_ck_s), _ps(c.ck_pair_skew_s),
                          f"{_ps(c.ck_stub_s)} ({c.ck_stub_mm:.2f} mm)",
                          f"{_ps(min(v))} to {_ps(max(v))}" if v else "-",
                          _ps(m.setup_s if m else None), _ps(m.hold_s if m else None)])
            c_status.append(FAIL if m is not None and min(m.setup_s, m.hold_s) < 0 else PASS)
        for c in r.checks:
            checks.append([name, c.name, c.value, c.limit, c.tier, c.status])
            k_status.append(_STATUS.get(c.status, PASS))
        bad = [c for c in r.checks if c.status in ("FAIL", "WARN")]
        if bad:
            findings.append(Finding(
                WARN, f"DDR interface {name}: {len(bad)} timing checks flagged",
                f"First: {bad[0].name} ({bad[0].value}). Guidance, not compliance."))
    note = " ".join(heads) + " " + ABOUT
    return [
        SimSection(
            id="ddr_lanes", title="DDR timing: byte lanes", note=note,
            columns=["Interface", "Lane", "Memory", "Direction", "DQ - DQS", "DQ spread",
                     "DQS pair", "CK - DQS", "Eye width", "Eye height", "Strobe offset",
                     "Setup", "Hold", "Centred", "Per bit"],
            rows=lanes, statuses=l_status),
        SimSection(
            id="ddr_clock", title="DDR timing: clock, address, command and control",
            note="Flight times from the controller to each memory, the clock's branch off "
                 "the main route at each memory, and the clock's flight less each address, "
                 "command and control net's. Setup and hold are as routed, for a controller "
                 "that puts the clock edge in the middle of the address bit, with the address "
                 "eye taken as fully open (it is not simulated).",
            columns=["Interface", "Memory", "CK flight", "CK pair", "CK stub", "CK - net",
                     "Setup", "Hold"], rows=clock, statuses=c_status),
        SimSection(
            id="ddr_checks", title="DDR timing: checks",
            note="Each limit's tier says where it comes from: a datasheet table that was "
                 "read, a vendor's layout rule (written for that vendor's controller), "
                 "FYSA's own guide value, or a number typed into the project. None is a "
                 "compliance limit.",
            columns=["Interface", "Check", "Value", "Limit", "Tier", "Status"],
            rows=checks, statuses=k_status),
    ], findings
