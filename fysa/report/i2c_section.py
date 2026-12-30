"""Report sections for the I2C buses (:mod:`fysa.sim.i2c`): each bus at each
speed with its pull-up, the devices with the source of their figures, and
every check."""
from __future__ import annotations

from fysa.report.model import FAIL, PASS, WARN, Finding, SimSection
from fysa.sim.i2c import (
    ABOUT,
    LINES,
    change_text,
    fmax_text,
    hz_text,
    ohm_text,
    range_text,
    value_text,
)

#: Report status of a verdict (one that was not judged is a warning: it needs
#: a pull-up value).
_STATUS = {"PASS": PASS, "WARN": WARN, "FAIL": FAIL, "INFO": PASS, "UNCHECKED": WARN}


def i2c_sections(res) -> tuple[list[SimSection], list[Finding]]:
    speeds, s_status, devices, checks, c_status = [], [], [], [], []
    findings: list[Finding] = []
    notes = []
    for b in res.buses:
        notes.append(f"{b.name}: highest clock {fmax_text(b)}.")
        notes += [f"{b.name}: {n}" for n in b.notes]
        for m in b.modes:
            for k in LINES:
                r, p = b.lines[k], m.pullup[k]
                rise = m.rise.get(k)
                speeds.append([
                    b.name, k.upper(), hz_text(m.mode.f_hz), m.verdict,
                    value_text(r.cb_f, "F"), f"{r.leak_a * 1e6:.1f} µA",
                    value_text(rise.seconds, "s") if rise else "-",
                    value_text(m.mode.tr_max, "s"), ohm_text(p.now), range_text(p),
                    change_text(p)])
                s_status.append(_STATUS[m.verdict])
            for c in m.checks:
                checks.append([b.name, hz_text(m.mode.f_hz), c.line, c.name,
                               value_text(c.value, c.unit), value_text(c.limit, c.unit),
                               "-" if c.margin is None else f"{c.margin * 100:+.0f} %",
                               c.status])
                c_status.append(_STATUS[c.status])
        for k in LINES:
            for d in b.lines[k].devices:
                devices.append([
                    b.name, k.upper(), d.designator, d.value_text, d.role,
                    f"{d.leak.value * 1e6:.3g} µA", d.leak.text, value_text(d.c.value, "F"),
                    d.c.text, hz_text(d.fmax_hz) if d.fmax_hz else "-", d.source or "-"])
        if b.verdict in ("WARN", "FAIL"):
            bad = [c for c in b.modes[0].checks if c.status in ("WARN", "FAIL")]
            what = b.bus.faults[0] if b.bus.faults else (
                f"{bad[0].line} {bad[0].name.lower()} {value_text(bad[0].value, bad[0].unit)}, "
                f"limit {value_text(bad[0].limit, bad[0].unit)}." if bad else "")
            findings.append(Finding(_STATUS[b.verdict], f"I2C bus {b.name} at 100 kHz", what))
    return [
        SimSection(
            id="i2c_speeds", title="I2C buses: speed and pull-ups",
            note=ABOUT + " " + " ".join(notes),
            columns=["Bus", "Line", "Speed", "Verdict", "Capacitance", "Leakage", "Rise time",
                     "Limit", "Pull-up", "Pull-up range", "Change"],
            rows=speeds, statuses=s_status),
        SimSection(
            id="i2c_devices", title="I2C buses: devices",
            note="Leakage and capacitance of each device's pin and where each figure is from.",
            columns=["Bus", "Line", "Part", "Value", "Role", "Leakage", "From", "Capacitance",
                     "From", "Clock rating", "Source"],
            rows=devices, statuses=[PASS] * len(devices)),
        SimSection(
            id="i2c_checks", title="I2C buses: checks",
            note="Margin: the room left as a share of the limit.",
            columns=["Bus", "Speed", "Line", "Check", "Value", "Limit", "Margin", "Status"],
            rows=checks, statuses=c_status),
    ], findings
