"""DDR memory interfaces: which net is which.

A memory interface is a controller, one or more memories, and nets in
roles:

* the clock pair (``ck_p`` / ``ck_n``);
* address, command and control (``addr``: A, BA, BG; ``cmd``: RAS, CAS, WE,
  ACT, PAR; ``ctrl``: CS, CKE, ODT), timed against the clock;
* per byte lane, the data (``dq``), mask (``dm``: DM, DQM, DBI) and the
  strobe pair (``dqs_p`` / ``dqs_n``), timed against the strobe;
* ``other`` (RESET, ALERT): recognised and not timed.

:func:`parse_net_name` reads a role from a net name. The patterns cover the
DDR3 and DDR4 names of JEDEC's ball-outs and the usual vendor spellings
(``DDR3_DQ12``, ``ddr3_dqs_p[1]``, ``DRAM_SDQS0_B``, ``DDR_DQSN0``,
``M_A10_AP``, ``DDR4_CK_T`` / ``_C``, ``LDQS#``). A name with a memory word
before the signal (DDR, DDR3, DRAM, SDRAM, MEM ...) or a strobe or data name
is **strong** evidence; a bare ``A3``, ``CLK`` or ``WE`` is **weak** and
counts only when the net joins a controller to a memory that the strobes
have already identified. That is what keeps an SPI clock or a parallel bus
out.

:func:`recognise` then builds the interfaces of a board: the parts on the
strobe nets, the one that touches the most of them as the controller, and
every net with a role that joins that controller to a memory. The standard
(DDR3, DDR4) is read from a name where one says it.

**Everything recognised is a guess until it is confirmed.** The project
file's ``ddr`` section corrects it (:class:`DdrSetup`): the controller, the
memories, the standard and speed, and any net's role. What is still guessed
is listed by :func:`ddr_gaps` for the Checklist.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

CK_P, CK_N = "ck_p", "ck_n"
DQ, DM = "dq", "dm"
DQS_P, DQS_N = "dqs_p", "dqs_n"
ADDR, CMD, CTRL, OTHER = "addr", "cmd", "ctrl", "other"
NONE = "none"
#: Address, command and control: the nets timed against the clock.
ACA = (ADDR, CMD, CTRL)
LANE_ROLES = (DQ, DM, DQS_P, DQS_N)
ROLES = (CK_P, CK_N, DQ, DM, DQS_P, DQS_N, ADDR, CMD, CTRL, OTHER)

#: Words before a signal name that say the net is a memory interface's.
_MEMORY_WORD = re.compile(r"^(?:LP)?DDR\d?[LU]?$|^S?DRAM\d?$|^MEM(?:ORY)?\d?$")
_STANDARD_WORD = re.compile(r"^(LP)?DDR(\d)[LU]?$")
#: Value texts of memory parts (Micron, Samsung, SK hynix, ISSI, Alliance,
#: Nanya, Winbond part number stems), to tell the memory from the controller
#: when both sit on every net.
_MEMORY_PART = re.compile(
    r"MT4[01]|K4[AB]|H5[AT]|IS4[36]|AS4C|NT5[AC]|W63|W97|DDR|SDRAM|DIMM", re.IGNORECASE)
_LANE_CLASS = re.compile(r"(?:BYTE_?LANE|BYTE|LANE|BL|DATA_?GROUP|DQ_?GROUP)_?(\d+)",
                         re.IGNORECASE)
_NEG = frozenset("NC#-B")


@dataclass(frozen=True)
class NetRole:
    """What a net name says the net is. ``lane`` is the byte lane of a data,
    mask or strobe net; ``index`` the bit (DQ12), address line or pair
    number; ``strong``: the name alone is good evidence."""
    role: str
    lane: int | None = None
    index: int | None = None
    strong: bool = False

    @property
    def text(self) -> str:
        """As typed in the project file and on the command line: ``dq:1``,
        ``dqs_p:0``, ``ck_p``, ``addr``."""
        return f"{self.role}:{self.lane}" if self.lane is not None else self.role


def role_from_text(text: str) -> NetRole | None:
    """A role as the user types it (``dq:1``, ``dqs_n:0``, ``ck_p``, ``ctrl``,
    ``none``); ``None`` when it is not one. A lane role without a lane is
    lane 0."""
    t = text.strip().lower()
    name, _, lane = t.partition(":")
    if name == NONE:
        return NetRole(NONE, strong=True)
    if name not in ROLES:
        return None
    if name in LANE_ROLES:
        try:
            return NetRole(name, int(lane) if lane else 0, strong=True)
        except ValueError:
            return None
    return None if lane else NetRole(name, strong=True)


def _normalise(name: str) -> str:
    """The last part of a hierarchical name, upper case, with ``[3]`` as
    ``3``, KiCad's ``~{RAS}`` and a trailing ``*`` as ``RAS#``, and every
    separator as ``_``."""
    s = name.strip().rsplit("/", 1)[-1].upper()
    if "~{" in s:
        s = re.sub(r"~\{([^}]*)\}", r"\1#", s)
    s = s.replace("[", "").replace("]", "").replace("<", "").replace(">", "")
    s = s.replace("(", "").replace(")", "")
    if s.endswith("*"):
        s = s[:-1] + "#"
    s = re.sub(r"[.\s]+", "_", s)
    return re.sub(r"_+", "_", s).strip("_")


def _polarity(rest: str) -> tuple[int | None, bool, bool] | None:
    """``(index, has a polarity mark, negative)`` of what follows CK or DQS:
    ``0_P``, ``P0``, ``N``, ``#0``, ``_T``, ``0+``, ``0_B``. ``None`` when it
    is something else."""
    m = re.fullmatch(r"([PNTC#+\-])?(\d{1,2})?([PNTCB#+\-])?(\d{1,2})?", rest.replace("_", ""))
    if m is None:
        return None
    p1, i1, p2, i2 = m.groups()
    if (p1 and p2) or (i1 and i2):
        return None
    pol = p1 or p2
    idx = i1 or i2
    return (int(idx) if idx else None, pol is not None, pol in _NEG if pol else False)


_LOW = r"(?:_?(?:N|B|L|#))?"
_DQS = re.compile(r"S?([LU])?DQS([LU])?(.*)")
_DM = re.compile(r"S?([LU])?(?:DM_?DBI|DQM|DMI|DBI|DM)([LU])?_?(?:N_?)?(\d{1,2})?" + _LOW)
_DQ = re.compile(r"S?DQ_?(\d{1,3})")
_DATA = re.compile(r"D(?:ATA)?_?(\d{1,3})")
_CKE = re.compile(r"(?:SD)?CKE_?\d?")
_CK = re.compile(r"(?:SD)?(?:CLK|CK|CLOCK)(.*)")
_ADDR = re.compile(r"M?A(?:DDR|DR)?_?(\d{1,2})(?:_(?:AP|BC|WE|CAS|RAS|N|B|#)+)*")
_BANK = re.compile(r"(?:SD)?B[AG]_?(\d)")
_CMD = re.compile(r"(?:SD)?N?(?:RAS|CAS|WE|ACT|PAR|PARITY)" + _LOW)
_CTRL = re.compile(r"(?:SD)?N?(?:CS|ODT)(?:_?[NB#])?_?\d?" + _LOW)
_OTHER = re.compile(r"(?:RESET|RST|ALERT|TEN)" + _LOW)


def _core_role(core: str, strong: bool) -> NetRole | None:
    """The role of a signal name with its prefix taken off."""
    m = _DQS.fullmatch(core)
    if m is not None:
        pol = _polarity(m.group(3))
        if pol is None:
            return None
        idx, _marked, neg = pol
        lu = m.group(1) or m.group(2)
        lane = idx if idx is not None else {"L": 0, "U": 1}.get(lu or "", 0)
        return NetRole(DQS_N if neg else DQS_P, lane, lane, True)
    m = _DQ.fullmatch(core)
    if m is not None:
        return NetRole(DQ, int(m.group(1)) // 8, int(m.group(1)), True)
    m = _DATA.fullmatch(core)
    if m is not None and strong:
        return NetRole(DQ, int(m.group(1)) // 8, int(m.group(1)), True)
    m = _DM.fullmatch(core)
    if m is not None:
        lu = m.group(1) or m.group(2)
        lane = int(m.group(3)) if m.group(3) else {"L": 0, "U": 1}.get(lu or "", 0)
        return NetRole(DM, lane, lane, strong)
    if _CKE.fullmatch(core):
        return NetRole(CTRL, strong=strong)
    m = _CK.fullmatch(core)
    if m is not None:
        pol = _polarity(m.group(1))
        if pol is not None:
            idx, _marked, neg = pol
            return NetRole(CK_N if neg else CK_P, index=idx or 0, strong=strong)
    m = _ADDR.fullmatch(core) or _BANK.fullmatch(core)
    if m is not None:
        return NetRole(ADDR, index=int(m.group(1)), strong=strong)
    if _CMD.fullmatch(core):
        return NetRole(CMD, strong=strong)
    if _CTRL.fullmatch(core):
        return NetRole(CTRL, strong=strong)
    if _OTHER.fullmatch(core):
        return NetRole(OTHER, strong=strong)
    return None


def parse_net_name(name: str) -> NetRole | None:
    """The DDR role a net name spells, or ``None``. The name is split at
    its separators into a prefix and a signal; the signal must be a whole
    DDR signal name, and the prefix, where it holds a memory word (DDR3,
    DRAM, MEM ...), makes the evidence strong."""
    if "/" in name.strip().lstrip("/"):
        # /DDR/DQ0 is a sheet path; A10/AP is one name.
        last = parse_net_name(name.rsplit("/", 1)[-1])
        return last if last is not None else parse_net_name(name.strip("/").replace("/", "_"))
    tokens = _normalise(name).split("_")
    if not tokens or not tokens[0]:
        return None
    for i in range(len(tokens)):
        prefix = tokens[:i]
        if i and not any(_MEMORY_WORD.match(t) for t in prefix) and i > 2:
            break                       # a long unrelated prefix: not a signal name
        role = _core_role("_".join(tokens[i:]), any(_MEMORY_WORD.match(t) for t in prefix))
        if role is not None:
            return role
    return None


def standard_from_name(name: str) -> str | None:
    """``ddr3`` / ``ddr4`` / ``lpddr4`` / ``ddr5`` where a net or class name
    says it (``DDR3_DQ0``, ``DDR4_ADDR``)."""
    for t in _normalise(name).split("_"):
        m = _STANDARD_WORD.match(t)
        if m is not None:
            return ("lpddr" if m.group(1) else "ddr") + m.group(2)
    return None


# --- the project's corrections ---------------------------------------------------------

@dataclass
class InterfaceSetup:
    """What the user has set for one interface (by its controller)."""
    memories: list[str] = field(default_factory=list)
    standard: str = ""
    speed: str = ""
    #: Device and controller timing (see :mod:`fysa.sim.ddr`), SI units as
    #: named: ``tDS_vref_ps``, ``TdIVW_ui``, ``ctrl_tx_skew_ps`` ...
    params: dict[str, float] = field(default_factory=dict)
    #: On-die termination at the receiving end, ohm: ``{"memory": 60,
    #: "controller": 60}``.
    odt_ohm: dict[str, float] = field(default_factory=dict)
    #: What the controller's training does: ``write_levelling``,
    #: ``write_centring``, ``read_centring``, ``per_bit_deskew`` (booleans).
    training: dict[str, bool] = field(default_factory=dict)
    rule_set: str = ""
    confirmed: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key in ("memories", "standard", "speed", "params", "odt_ohm", "training",
                    "rule_set", "confirmed"):
            v = getattr(self, key)
            if v:
                out[key] = v
        return out

    @classmethod
    def from_dict(cls, d: Any) -> InterfaceSetup:
        d = d if isinstance(d, dict) else {}

        def nums(key: str) -> dict[str, float]:
            return {str(k): float(v) for k, v in (d.get(key) or {}).items()
                    if isinstance(v, (int, float)) and not isinstance(v, bool)}
        return cls(
            memories=[str(m) for m in d.get("memories") or () if isinstance(m, str)],
            standard=str(d.get("standard") or "").lower(), speed=str(d.get("speed") or ""),
            params=nums("params"), odt_ohm=nums("odt_ohm"),
            training={str(k): bool(v) for k, v in (d.get("training") or {}).items()},
            rule_set=str(d.get("rule_set") or ""), confirmed=bool(d.get("confirmed", False)))


@dataclass
class DdrSetup:
    """The project file's ``ddr`` section."""
    #: Controller designator -> its interface's setup. Naming a controller
    #: here makes it one, whatever the names suggest.
    interfaces: dict[str, InterfaceSetup] = field(default_factory=dict)
    #: Net -> role as text (``dq:1``, ``ck_p``, ``none`` to leave a net out).
    roles: dict[str, str] = field(default_factory=dict)
    #: Package delay of a pin, s: ``{"U1.A3": 3.2e-11}``.
    pin_delays: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.interfaces:
            out["interfaces"] = {k: v.to_dict() for k, v in self.interfaces.items()}
        if self.roles:
            out["roles"] = dict(self.roles)
        if self.pin_delays:
            out["pin_delays"] = dict(self.pin_delays)
        return out

    @classmethod
    def from_dict(cls, d: Any) -> DdrSetup:
        d = d if isinstance(d, dict) else {}
        return cls(
            interfaces={str(k): InterfaceSetup.from_dict(v)
                        for k, v in (d.get("interfaces") or {}).items()},
            roles={str(k): str(v) for k, v in (d.get("roles") or {}).items()
                   if role_from_text(str(v)) is not None},
            pin_delays={str(k): float(v) for k, v in (d.get("pin_delays") or {}).items()
                        if isinstance(v, (int, float)) and not isinstance(v, bool)})

    @classmethod
    def of(cls, project) -> DdrSetup:
        return cls.from_dict(getattr(project, "ddr", None) if project is not None else None)


# --- interfaces ------------------------------------------------------------------------

@dataclass
class Lane:
    """One byte lane: its data and mask nets and strobe pair, to one memory."""
    index: int
    memory: str
    dq: list[str] = field(default_factory=list)
    dm: list[str] = field(default_factory=list)
    dqs_p: str | None = None
    dqs_n: str | None = None

    @property
    def data(self) -> list[str]:
        return [*self.dq, *self.dm]

    @property
    def nets(self) -> list[str]:
        return [*self.data, *(n for n in (self.dqs_p, self.dqs_n) if n)]


@dataclass
class Interface:
    """A recognised memory interface. Net names are extended-net names."""
    controller: str
    memories: list[str]
    standard: str                       # "ddr3", "ddr4" ... or "" (unknown)
    speed: str                          # speed bin ("1600") or ""
    lanes: list[Lane]
    ck_p: str | None
    ck_n: str | None
    #: Address, command and control nets -> their role.
    aca: dict[str, str]
    other: list[str]
    #: Net -> role, for every member.
    roles: dict[str, NetRole]
    setup: InterfaceSetup
    #: What was guessed, in words (for the Checklist and the report).
    assumptions: list[str] = field(default_factory=list)
    #: Nets with a role by name that were left out, and why.
    left_out: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return f"{self.controller} - {', '.join(self.memories)}"

    @property
    def nets(self) -> list[str]:
        out = [n for lane in self.lanes for n in lane.nets]
        out += [n for n in (self.ck_p, self.ck_n) if n]
        return [*out, *self.aca, *self.other]

    def to_dict(self) -> dict[str, Any]:
        return {
            "controller": self.controller, "memories": list(self.memories),
            "standard": self.standard, "speed": self.speed,
            "clock": {"p": self.ck_p, "n": self.ck_n},
            "lanes": [{"lane": ln.index, "memory": ln.memory, "dq": list(ln.dq),
                       "dm": list(ln.dm), "dqs_p": ln.dqs_p, "dqs_n": ln.dqs_n}
                      for ln in self.lanes],
            "address_command_control": dict(self.aca), "other": list(self.other),
            "confirmed": self.setup.confirmed, "assumptions": list(self.assumptions),
            "left_out": list(self.left_out)}


def _parts_on(board, nets) -> dict[str, int]:
    """Active parts and connectors on *nets* -> their pin count there."""
    from fysa.sim.netcircuit import active_pins
    out: dict[str, int] = {}
    for n in nets:
        for d, _p in active_pins(board, n):
            out[d] = out.get(d, 0) + 1
    return out


def net_roles(board, xnets, setup: DdrSetup | None = None) -> dict[str, NetRole]:
    """Extended net -> role, from the project's corrections, else the net
    names (any member's), with the byte lane from a net class named for one
    (``BYTE1``, ``DDR_LANE_2``) and a memory word in a class name counting
    as one in the net's."""
    from dataclasses import replace

    from fysa.importers.netclasses import design_classes
    setup = setup or DdrSetup()
    try:
        dc = design_classes(board)
    except Exception:  # noqa: BLE001 - classes are optional
        dc = None
    out: dict[str, NetRole] = {}
    for x in xnets.xnets:
        typed = next((role_from_text(setup.roles[n]) for n in (x.name, *x.nets)
                      if n in setup.roles), None)
        if typed is not None:
            if typed.role != NONE:
                out[x.name] = typed
            continue
        role = next((r for r in (parse_net_name(n) for n in (x.name, *x.nets))
                     if r is not None), None)
        if role is None:
            continue
        classes = [c for n in x.nets for c in dc.classes_of(n)] if dc is not None else []
        if not role.strong and any(_MEMORY_WORD.match(t) for c in classes
                                   for t in _normalise(c).split("_")):
            role = replace(role, strong=True)
        if role.role in LANE_ROLES:
            lane = next((int(m.group(1)) for m in (_LANE_CLASS.search(c) for c in classes)
                         if m is not None), None)
            if lane is not None:
                role = replace(role, lane=lane)
        out[x.name] = role
    return out


def recognise(board, project=None, xnets=None) -> list[Interface]:
    """The board's memory interfaces (see the module docstring)."""
    from fysa.sim.models import part_kind
    setup = DdrSetup.of(project)
    if xnets is None:
        from fysa.xnets import build_extended_nets
        xnets = build_extended_nets(board)
    roles = net_roles(board, xnets, setup)
    members = {x.name: x.nets for x in xnets.xnets}
    parts = {name: _parts_on(board, members[name]) for name in roles}
    comps = {c.designator: c for c in board.components}

    # The parts on the strobes (and data), by how many of those nets they are on.
    on_data: dict[str, int] = {}
    for name, r in roles.items():
        if r.role in (DQS_P, DQS_N, DQ):
            for d in parts[name]:
                on_data[d] = on_data.get(d, 0) + 1
    controllers = [c for c in setup.interfaces if c in comps]
    has_strobe = any(r.role in (DQS_P, DQS_N) for r in roles.values())
    guessed_controller = ""
    if not controllers and has_strobe and on_data:
        def rank(d: str) -> tuple:
            c = comps.get(d)
            memory = bool(c is not None and _MEMORY_PART.search(c.value_text or ""))
            return (part_kind(d) != "active", memory, -on_data[d],
                    -(len(c.pins) if c is not None else 0), d)
        best = sorted(on_data, key=rank)
        controllers = best[:1]
        if len(best) > 1 and rank(best[0])[:3] == rank(best[1])[:3]:
            guessed_controller = (f"{best[0]} is taken as the controller because it has the "
                                  f"most pins ({best[1]} is on as many data nets)")
        else:
            guessed_controller = f"{best[0]} is taken as the controller (it is on the most " \
                                 "data and strobe nets)"
    out: list[Interface] = []
    for ctrl in controllers:
        s = setup.interfaces.get(ctrl) or InterfaceSetup()
        notes: list[str] = []
        left: list[str] = []
        if ctrl not in setup.interfaces and guessed_controller:
            notes.append(guessed_controller + ".")
        mine = {n: r for n, r in roles.items() if ctrl in parts[n]}
        if s.memories:
            memories = [m for m in s.memories if m in comps]
        else:
            seen: dict[str, int] = {}
            for n, r in mine.items():
                if r.role in (DQS_P, DQS_N, DQ):
                    for d in parts[n]:
                        if d != ctrl:
                            seen[d] = seen.get(d, 0) + 1
            memories = sorted(seen)
            if memories:
                notes.append(f"{', '.join(memories)} taken as the memor"
                             f"{'ies' if len(memories) > 1 else 'y'} (the other parts on the "
                             "strobe and data nets).")
        mem_set = set(memories)
        lanes: dict[int, Lane] = {}
        ck: dict[str, list[tuple[int, str]]] = {CK_P: [], CK_N: []}
        aca: dict[str, str] = {}
        other: list[str] = []
        used: dict[str, NetRole] = {}
        weak: list[str] = []
        for n, r in sorted(mine.items()):
            typed = any(m in setup.roles for m in (n, *members[n]))
            on = [d for d in parts[n] if d in mem_set]
            if not on:
                if r.strong:
                    left.append(f"{n} ({r.text}): reaches no memory of this interface")
                continue
            if not r.strong and not typed:
                weak.append(n)
            used[n] = r
            if r.role in LANE_ROLES:
                lane = lanes.setdefault(r.lane or 0, Lane(r.lane or 0, on[0]))
                if r.role == DQ:
                    lane.dq.append(n)
                elif r.role == DM:
                    lane.dm.append(n)
                elif r.role == DQS_P:
                    lane.dqs_p, lane.memory = n, on[0]
                else:
                    lane.dqs_n = n
            elif r.role in (CK_P, CK_N):
                ck[r.role].append((r.index or 0, n))
            elif r.role in ACA:
                aca[n] = r.role
            else:
                other.append(n)
        if not lanes:
            continue
        for lane in lanes.values():
            lane.dq.sort(key=lambda n: (used[n].index or 0, n))
            if lane.dqs_p is None:
                left.append(f"byte lane {lane.index}: no strobe found")
        # One clock pair per interface: the first; the rest are listed.
        ck_p = min(ck[CK_P])[1] if ck[CK_P] else None
        ck_n = min(ck[CK_N])[1] if ck[CK_N] else None
        for _i, n in sorted(ck[CK_P] + ck[CK_N]):
            if n not in (ck_p, ck_n):
                left.append(f"{n}: a second clock pair; only the first is timed")
                used.pop(n, None)
        if weak:
            notes.append(f"{len(weak)} net(s) recognised by a bare name (no memory word in "
                         "it) because they join the controller to a memory: "
                         + ", ".join(weak[:6]) + (" ..." if len(weak) > 6 else "") + ".")
        standard = s.standard
        if not standard:
            names = [m for n in used for m in members[n]]
            standard = next((st for st in map(standard_from_name, names) if st), "")
            if standard:
                notes.append(f"Standard {standard.upper()} read from the net names.")
        if any(len(ln.dq) not in (4, 8) for ln in lanes.values()):
            notes.append("Byte lanes are taken from the data bit numbers (DQ8 to DQ15 are "
                         "lane 1); a lane here does not have 4 or 8 data nets.")
        out.append(Interface(
            controller=ctrl, memories=memories, standard=standard, speed=s.speed,
            lanes=[lanes[k] for k in sorted(lanes)], ck_p=ck_p, ck_n=ck_n, aca=aca,
            other=other, roles=used, setup=s,
            assumptions=[] if s.confirmed else notes, left_out=left))
    return out


# --- the Checklist ---------------------------------------------------------------------

def ddr_gaps(board, project, xnets) -> list:
    """Checklist items for the board's memory interfaces (none on a board
    with no strobes): what was guessed, and what the timing check needs that
    is not set."""
    from fysa import ddr_data
    from fysa import readiness as rd
    from fysa.sim.models import ModelSet
    try:
        interfaces = recognise(board, project, xnets)
    except Exception:  # noqa: BLE001 - the Checklist must not fail on an odd board
        return []
    if not interfaces:
        return []
    gaps = []
    aff = (rd.DDR,)
    setup_tab = "On Interfaces > DDR, on its Setup tab"
    typed_in = "On Interfaces > DDR, on its Timing parameters tab"
    models = ModelSet.from_dict(project.models)
    setup = DdrSetup.of(project)
    guessed = [f"{i.name}: {a}" for i in interfaces for a in i.assumptions]
    if guessed:
        gaps.append(rd.Gap(
            "ddr-roles", rd.MEDIUM, "Memory interface recognised from net names",
            "The controller, the memories and each net's role (clock, address, byte lane "
            "data and strobe) are read from the net names and from which parts the nets "
            "join. Timing is reported between the groups as guessed.",
            aff, rd.TAB_INTERFACES, "On Interfaces > DDR, check each group's nets on the Nets "
            "tab, correct a role by double-clicking it, and tick 'I have checked the "
            "grouping' on the Setup tab.",
            rd._few(guessed, 6)))
    no_std = [i.name for i in interfaces if i.standard not in ddr_data.standards()]
    if no_std:
        gaps.append(rd.Gap(
            "ddr-standard", rd.HIGH, "Memory standard not known",
            "No name says whether this is DDR3 or DDR4 and none is set, so there is no "
            "data rate and no device timing: only delays and skews in picoseconds are "
            "reported.", aff, rd.TAB_INTERFACES, f"{setup_tab}, choose the standard and "
            "the speed.", rd._few(no_std)))
    no_speed = [f"{i.name}: {ddr_data.standards()[i.standard].default_speed or 'none'}"
                for i in interfaces if i.standard in ddr_data.standards() and not i.speed
                and "data_rate_bps" not in i.setup.params]
    if no_speed:
        gaps.append(rd.Gap(
            "ddr-speed", rd.MEDIUM, "Memory speed bin not set",
            "The data rate sets the unit interval every skew is compared with, and the "
            "device's setup and hold times. The speed shown is assumed.", aff,
            rd.TAB_INTERFACES, f"{setup_tab}, choose the speed.",
            rd._few(no_speed)))
    missing = []
    for i in interfaces:
        std = ddr_data.standards().get(i.standard)
        if std is None:
            continue
        need = [k for k in std.required_inputs if k not in i.setup.params]
        if need:
            missing.append(f"{i.name} ({std.label}): {', '.join(need)}")
    if missing:
        gaps.append(rd.Gap(
            "ddr-device-timing", rd.HIGH, "Memory timing parameters to type in",
            "FYSA carries device timing only where it was read in a named datasheet table "
            "(DDR3). For these interfaces the receiver's window or setup and hold, and the "
            "output skew, are not built in, so no margin is computed until they are typed "
            "from the memory's datasheet.", aff, rd.TAB_INTERFACES,
            f"{typed_in}, type in each one marked missing.", rd._few(missing, 6)))
    ideal = [i.name for i in interfaces
             if not any(k.startswith("ctrl_") for k in i.setup.params)]
    if ideal:
        gaps.append(rd.Gap(
            "ddr-controller-timing", rd.MEDIUM, "Controller timing not set",
            "The controller's own output skew between data and strobe (ctrl_tx_skew_ps), "
            "its receiver's setup and hold (ctrl_rx_setup_ps, ctrl_rx_hold_ps) and where it "
            "launches address against the clock are not set. Margins are computed for an "
            "ideal controller, which is optimistic; read margins are a window only.",
            aff, rd.TAB_INTERFACES, f"{typed_in}, type them from the controller's "
            "datasheet.", rd._few(ideal)))
    no_odt = [i.name for i in interfaces if not i.setup.odt_ohm]
    if no_odt:
        gaps.append(rd.Gap(
            "ddr-odt", rd.MEDIUM, "On-die termination not set",
            "No ODT value is set, so the data and strobe receivers are simulated "
            "unterminated (their input capacitance only). A real DDR3 or DDR4 data net is "
            "terminated in the receiver, so the eyes here ring more than the board will.",
            aff, rd.TAB_INTERFACES, f"{setup_tab}, type in the termination at "
            "each end.", rd._few(no_odt)))
    plain = [d for i in interfaces for d in (i.controller, *i.memories)
             if not models.part(d).get("ibis") and models.rise_s(d) is None]
    if plain:
        gaps.append(rd.Gap(
            "ddr-drivers", rd.MEDIUM, "Memory interface parts with no driver model",
            "These parts have no IBIS model and no edge rate, so their data pins drive "
            "with the default output resistance and FYSA's guide edge for the standard "
            "(120 ps for DDR3, 80 ps for DDR4). The eye and the strobe's position depend "
            "on the real edge and drive strength.", aff, rd.TAB_SIMULATION,
            "Give each part its IBIS file on Simulation > Parts and power.", rd._few(plain)))
    no_pkg = [d for i in interfaces for d in (i.controller, *i.memories)
              if not any(k.startswith(d + ".") for k in setup.pin_delays)
              and not models.part(d).get("ibis")]
    if no_pkg:
        gaps.append(rd.Gap(
            "ddr-package", rd.MEDIUM, "Package delays not included",
            "Skews are from pad to pad on the board. The vendors' rules (Intel, AMD, TI) "
            "are from die to pin and ask for the package delay of each pin to be added; "
            "these parts have none, so their package skew is missing from every figure.",
            aff, rd.TAB_SIMULATION, "Load a pin delay file with --pin-delays U1=file.csv "
            "--save, or give the part an IBIS file with per-pin L_pin and C_pin.",
            rd._few(no_pkg)))
    return gaps
