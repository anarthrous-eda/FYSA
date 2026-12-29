"""Colour modes for the board: paint a result onto the copper.

The board's default colouring is the layers with the tagged and selected
signals highlighted. A colour mode replaces that with a result, one colour
per bucket, and a legend on the canvas:

* **Impedance deviation**: each net by its length-weighted deviation from
  its target (blue low, green on target, amber and red high; grey with no
  target). Needs the Impedance tab computed.
* **Crosstalk**: each victim by its worst pair's estimate from the coupling
  scan (green to red against the report's limit).
* **Scenario change**: each net by how far the scenario selected on the
  Scenarios tab moves its impedance from the base design's.
* **Verdict**: each net by the worst status any analysis gave it: the
  impedance check, the noise limit, the SI flags and the channel verdicts.

**Copper** is the plain board, as in FYPA and FYTA: the layers' own colours
with no tags, no results and no legend. Unlike there it is always drawn in
layers: the realistic board, on by default, would hide the colours it is for.

A mode returns highlight groups for :attr:`fysa.viewer.canvas.BoardCanvas.
highlights` (drawn in order, so the worst bucket is last and lands on top)
and the legend rows. Diverging and sequential ramps are colour-blind-safe
enough to read by lightness, and every bucket is named in the legend.
"""
from __future__ import annotations

from collections.abc import Mapping

from fysa.viewer.kpi import FAIL, PASS, UNCHECKED, WARN

MODE_TAGS = "tags"
MODE_IMPEDANCE = "impedance"
MODE_CROSSTALK = "crosstalk"
MODE_VERDICT = "verdict"
MODE_SCENARIO = "scenario"
MODE_COPPER = "copper"
MODES = ((MODE_TAGS, "Tags and selection"), (MODE_IMPEDANCE, "Impedance deviation"),
         (MODE_CROSSTALK, "Crosstalk"), (MODE_VERDICT, "Verdict"),
         (MODE_SCENARIO, "Scenario change"),
         (MODE_COPPER, "Copper"))

GREY = "#7d7d7d"
#: The verdict colours on the board, whose background no theme changes.
STATUS_COLOUR = {PASS: "#2e9e5b", WARN: "#d99a1c", FAIL: "#d9443a", UNCHECKED: "#8a8a8a"}
#: Impedance buckets: (upper bound of the deviation in %, colour, label).
IMPEDANCE_BUCKETS = (
    (-10.0, "#2c6fd6", "more than 10 % low"),
    (-5.0, "#63b3e8", "5 to 10 % low"),
    (5.0, "#35b56a", "within ± 5 %"),
    (10.0, "#e8a524", "5 to 10 % high"),
    (float("inf"), "#d9443a", "more than 10 % high"),
)
#: Scenario buckets: (upper bound of the impedance change in %, colour, label).
SCENARIO_BUCKETS = (
    (-10.0, "#2c6fd6", "more than 10 % lower"),
    (-2.0, "#63b3e8", "2 to 10 % lower"),
    (2.0, "#8a8a8a", "within ± 2 %"),
    (10.0, "#e8a524", "2 to 10 % higher"),
    (float("inf"), "#d9443a", "more than 10 % higher"),
)
NO_TARGET = (GREY, "no target")
#: The copper a result says nothing about, darker than any bucket's grey.
NO_RESULT = ("#6c7076", "no result")

Groups = list[tuple[frozenset[str], str]]
Legend = list[tuple[str, str]]


def impedance_groups(nets: Mapping[str, object]) -> tuple[Groups, Legend, str]:
    """From :meth:`fysa.viewer.impedance_tab.ImpedanceTab.net_status`."""
    buckets: list[set[str]] = [set() for _ in IMPEDANCE_BUCKETS]
    none: set[str] = set()
    for name, n in nets.items():
        dev = getattr(n, "dev_pct", None)
        if dev is None:
            none.add(name)
            continue
        for i, (hi, _c, _l) in enumerate(IMPEDANCE_BUCKETS):
            if dev <= hi:
                buckets[i].add(name)
                break
    # On-target first, the far-off buckets last so they draw on top.
    order = [2, 1, 3, 0, 4]
    groups: Groups = [(frozenset(none), NO_TARGET[0])] if none else []
    groups += [(frozenset(buckets[i]), IMPEDANCE_BUCKETS[i][1]) for i in order if buckets[i]]
    legend: Legend = [(c, f"{label} ({len(b)})")
                      for (_hi, c, label), b in zip(IMPEDANCE_BUCKETS, buckets, strict=True)]
    legend.append((NO_TARGET[0], f"{NO_TARGET[1]} ({len(none)})"))
    return groups, legend, "Impedance against target"


def crosstalk_groups(scores: Mapping[str, float], members: Mapping[str, tuple[str, ...]],
                     limit_pct: float) -> tuple[Groups, Legend, str]:
    """*scores*: victim signal -> worst estimate (%); *members*: signal ->
    its nets."""
    edges = (limit_pct / 5, limit_pct / 2, limit_pct, float("inf"))
    colours = ("#35b56a", "#b8cc3a", "#e8a524", "#d9443a")
    labels = (f"under {edges[0]:g} %", f"{edges[0]:g} to {edges[1]:g} %",
              f"{edges[1]:g} to {limit_pct:g} %", f"over {limit_pct:g} % (the limit)")
    buckets: list[set[str]] = [set() for _ in edges]
    for name, pct in scores.items():
        for i, hi in enumerate(edges):
            if pct <= hi:
                buckets[i].update(members.get(name, (name,)))
                break
    groups: Groups = [(frozenset(b), c) for b, c in zip(buckets, colours, strict=True) if b]
    legend: Legend = [(c, f"{label} ({len(b)} nets)")
                      for c, label, b in zip(colours, labels, buckets, strict=True)]
    return groups, legend, "Worst crosstalk onto each victim"


def worst_status(a: str | None, b: str) -> str:
    order = (UNCHECKED, PASS, WARN, FAIL)
    if a is None:
        return b
    return a if order.index(a) >= order.index(b) else b


def verdict_groups(by_net: Mapping[str, str]) -> tuple[Groups, Legend, str]:
    """*by_net*: net -> PASS / WARN / FAIL (the worst over the analyses)."""
    sets = {s: {n for n, v in by_net.items() if v == s} for s in (PASS, WARN, FAIL)}
    groups: Groups = [(frozenset(sets[s]), STATUS_COLOUR[s]) for s in (PASS, WARN, FAIL)
                      if sets[s]]
    legend: Legend = [(STATUS_COLOUR[PASS], f"pass ({len(sets[PASS])})"),
                      (STATUS_COLOUR[WARN], f"warning ({len(sets[WARN])})"),
                      (STATUS_COLOUR[FAIL], f"fail ({len(sets[FAIL])})")]
    return groups, legend, "Worst verdict of the analyses run"


def scenario_groups(changes: Mapping[str, float], name: str, stale: bool = False
                    ) -> tuple[Groups, Legend, str]:
    """*changes*: net -> its impedance change in %
    (:meth:`fysa.whatif.WhatIfResult.net_changes`)."""
    buckets: list[set[str]] = [set() for _ in SCENARIO_BUCKETS]
    for net, pct in changes.items():
        buckets[next(i for i, (hi, _c, _l) in enumerate(SCENARIO_BUCKETS) if pct <= hi)].add(net)
    # Unchanged first, the largest changes last so they draw on top.
    groups: Groups = [(frozenset(buckets[i]), SCENARIO_BUCKETS[i][1]) for i in (2, 1, 3, 0, 4)
                      if buckets[i]]
    legend: Legend = [(c, f"{label} ({len(b)})")
                      for (_hi, c, label), b in zip(SCENARIO_BUCKETS, buckets, strict=True)]
    return groups, legend, f"{name}: impedance change" + (" (out of date)" if stale else "")
