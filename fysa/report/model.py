"""What a FYSA design report holds (as FYPA's :mod:`fypa.report.model`)."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"
UNCHECKED = "UNCHECKED"
INFO = "INFO"

DETAIL_ALL = "all"
DETAIL_FAILING = "failing"


#: The interface pages that share a section builder
#: (:mod:`fysa.report.interfaces_section`), each with an ``include_`` setting.
PAGES = ("usb", "lvds", "mipi", "spi", "sd")


@dataclass
class ReportSettings:
    """What the report checks and shows. Saved in the project file."""
    z0_target: float | None = None        # ohms; None: impedances unchecked
    z0_tol_pct: float = 10.0
    scope: str = "signals"                # "signals" | "tagged"
    detail: str = DETAIL_ALL              # impedance rows: "all" | "failing"
    include_whatifs: bool = True
    include_coupling: bool = True
    # The simulation phases: run when no result is passed in (they can be slow).
    include_noise: bool = False
    include_si: bool = False
    include_channels: bool = False
    include_ddr: bool = False
    include_i2c: bool = False
    include_pcie: bool = False
    include_board_check: bool = False
    include_usb: bool = False
    include_lvds: bool = False
    include_mipi: bool = False
    include_spi: bool = False
    include_sd: bool = False
    xtalk_limit_pct: float = 5.0           # pair estimate above this: a warning
    author: str = ""
    revision: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> ReportSettings:
        s = cls()
        for k, v in (d or {}).items():
            if hasattr(s, k):
                setattr(s, k, v)
        return s


@dataclass
class Finding:
    severity: str
    title: str
    detail: str = ""


@dataclass
class ImpedanceCheck:
    net: str
    xnet: str
    tag: str
    layer: str
    width_mm: float
    length_mm: float
    kind: str
    refs: str
    z0: float
    eps_eff: float
    delay_ps: float
    status: str
    #: The net's target as text ("50 Ω ± 10 %", "90 Ω diff ± 10 %"; "" none),
    #: the impedance compared with it and the deviation.
    target: str = ""
    compared: float | None = None
    dev_pct: float | None = None
    accuracy: str = ""


@dataclass
class SignalEntry:
    name: str
    tag: str
    nets: str
    series: str
    shunts: str
    length_mm: float


@dataclass
class PlyRow:
    name: str
    kind: str
    z_top_mm: float
    thickness_mm: float
    dk: str
    df: str
    note: str


@dataclass
class WhatIfEntry:
    name: str
    changes: str
    summary: str
    rows: list[tuple[str, str, float, float, float, float]]   # net, layer, w, base, z, d%
    #: The other analyses it compared: what and its unit, then name, base,
    #: scenario and change as text.
    metrics: list[tuple[str, str, list[tuple[str, str, str, str]]]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class CouplingEntry:
    aggressor: str
    victim: str
    same_mm: float
    broadside_mm: float
    min_spacing_mm: float
    max_kc: float
    next_pct: float
    fext_pct: float
    layers: str
    status: str


@dataclass
class ReturnEntry:
    kind: str
    signal: str
    layer: str
    x: float
    y: float
    detail: str


@dataclass
class SimSection:
    """A simulation result table (noise, SI, timing, stubs, channels)."""
    id: str
    title: str
    note: str
    columns: list[str]
    rows: list[list[str]]
    statuses: list[str]


@dataclass
class Report:
    settings: ReportSettings
    project_name: str
    design_path: str
    tool: str
    generated: str
    fysa_version: str
    variant: str
    layer_count: int
    board_thickness_mm: float
    net_counts: dict[str, int]
    part_count: int
    extended_count: int
    plies: list[PlyRow]
    impedance: list[ImpedanceCheck]
    signals: list[SignalEntry]
    whatifs: list[WhatIfEntry]
    findings: list[Finding]
    assumptions: list[str] = field(default_factory=list)
    coupling: list[CouplingEntry] = field(default_factory=list)
    coupling_note: str = ""
    returns: list[ReturnEntry] = field(default_factory=list)
    sim_sections: list[SimSection] = field(default_factory=list)
    #: Where the impedance targets came from, in a sentence.
    target_note: str = ""
    #: Impedance rows that had a target, before the "failing only" filter.
    judged: int = 0
    #: The Checklist's open items (fysa.readiness.Gap.to_dict()).
    gaps: list[dict[str, Any]] = field(default_factory=list)

    def count(self, severity: str) -> int:
        return sum(1 for c in self.impedance if c.status == severity) + \
            sum(1 for f in self.findings if f.severity == severity and severity != FAIL)

    def verdict(self) -> tuple[str, str, str]:
        fails = [c for c in self.impedance if c.status == FAIL]
        warns = [f for f in self.findings if f.severity == WARN]
        note = self.target_note or (
            f"Target {self.settings.z0_target:g} Ω ± {self.settings.z0_tol_pct:g} %."
            if self.settings.z0_target is not None else "")
        if fails:
            return (FAIL, f"{len(fails)} trace segment{'s' if len(fails) != 1 else ''} "
                    "outside the impedance target", note)
        if not self.judged and not any(c.status == PASS for c in self.impedance):
            return (UNCHECKED, "Impedances not checked",
                    "No target impedance was set; the values are listed for review.")
        if warns:
            return (WARN, "Within target, with warnings",
                    f"{len(warns)} warning{'s' if len(warns) != 1 else ''} below.")
        return (PASS, "All traces with a target are within it", note)


def report_to_json(report: Report) -> str:
    return json.dumps(asdict(report), indent=2, default=str)
