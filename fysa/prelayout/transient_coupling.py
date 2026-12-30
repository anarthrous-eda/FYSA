"""Loaded multi-via circuit on a single finite rectangular plane pair.

The plane modes, dielectric and copper losses and mounted returns match
the plane-voltage solver. A shared uniform-mode voltage and all barrel and
return currents are solved together to avoid cancellation near DC. Each
barrel keeps its own pad charge and outer post impedance. The effective
port radius for spreading on the planes is that of the selected via.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import TYPE_CHECKING

import numpy as np

from fysa.prelayout.topology import Block, Topology
from fysa.sim.circuit import FreqFn
from fysa.sim.plane import C0, RHO_CU
from fysa.sim.returns import VIA_SHORT_OHM
from fysa.sim.transient_cavity import _MAX_MODES, _geometry, _ports, _size, _weights
from fysa.sim.transient_via import _pad_caps, cavity_for
from fysa.sim.viafields import post_inductance_h

if TYPE_CHECKING:
    from fysa.transient import Transition


def _supported(b: Block) -> bool:
    return b.type == "via" and not b.is_diff and not b.p("stub_a_mm") and not b.p("stub_b_mm")


def coupled_transitions(topo: Topology, via: str, t: Transition) -> dict[str, tuple[Transition, int]]:
    """Eligible barrels keyed by block ID. Sign is relative to the selected
    via's a-to-b orientation. Shared net names alone cannot identify the
    return path when several planes have the same net.
    """
    from fysa.transient import from_block

    selected = topo.block(via)
    if not _supported(selected):
        raise ValueError("Choose a single-ended signal via without an integral stub")
    members = {via: (t, 1)}
    key = selected.origin.get("transition_pair")
    if not key or len(key) < 4:
        return members
    for b in topo.blocks:
        if b.id == via or not _supported(b) or not b.origin.get("transition"):
            continue
        tag = b.origin.get("transition_pair")
        if not tag or tuple(tag[2:]) != tuple(key[2:]):
            continue
        if tuple(tag[:2]) == tuple(key[:2]):
            sign = 1
        elif tuple(tag[:2]) == tuple(key[:2][::-1]):
            sign = -1
        else:
            continue
        other = from_block(b)
        refs = (other.ref_a, other.ref_b)[::sign]
        if refs != (t.ref_a, t.ref_b) or not np.allclose(
                [other.width_mm, other.height_mm, other.gap_mm],
                [t.width_mm, t.height_mm, t.gap_mm], rtol=1e-7):
            continue
        other.validate()
        members[b.id] = (other, sign)
    if len(members) > 16:
        raise ValueError("Select up to 16 signal vias sharing one return-plane pair")
    return members


def coupled_admittance(members: Mapping[str, tuple[Transition, int]]) -> FreqFn:
    """Return an admittance function in order V1.a, V1.b, V2.a, V2.b, ...
    One plane pair is shared by all members, with returns from the selected
    transition, including any what-if edits to their count or position.
    """
    first, _ = next(iter(members.values()))
    c = _geometry(cavity_for(first))
    d = len(members)
    coords = tuple((t.x_mm, t.y_mm) for t, _ in members.values())
    if len(set(coords)) < d or set(coords).intersection(c.stitches_mm):
        raise ValueError("Signal via positions must be distinct and clear of return vias")
    limit = min(20e9, C0 / (2e-3 * c.gap_mm * math.sqrt(c.dk)))
    while math.prod(_size(c, limit)) > _MAX_MODES:
        limit *= .9
    p = _ports(c, coords, limit)
    n = len(p.xy_m)
    phi = p.phi[1:]
    basis = (phi[:, :, None] * phi[:, None, :]).reshape(len(phi), n*n)
    signs = np.array([direction for _, direction in members.values()])
    caps = np.array([_pad_caps(t) for t, _ in members.values()]).ravel()
    posts = np.array([sum(post_inductance_h(h, t.drill_mm / 2)
                          for h in (t.top_mm, t.bottom_mm)) for t, _ in members.values()])
    # Match the short-barrel two-port's nominal 20 µm bore plating.
    r = np.array([RHO_CU * t.length_mm * 1e3 / (np.pi * .02 * (t.drill_mm + .02))
                  for t, _ in members.values()])
    idx = np.arange(d)
    g = 1. / r
    # With no DC return the *sum* of the signed barrel currents is zero.
    # Opposing currents can still flow through a pair of terminated vias.
    dc = np.diag(g) - np.outer(g, g) / (g.sum() + len(c.stitches_mm) / VIA_SHORT_OHM)

    def admittance(f: np.ndarray) -> np.ndarray:
        f = np.asarray(f, float)
        series = np.empty((len(f), d, d), complex)
        series[f == 0] = dc
        active = np.flatnonzero(f > 0)
        for start in range(0, len(active), 256):
            pos = active[start:start + 256]
            s = 2j * np.pi * f[pos]
            modes, factor = _weights(p, s)
            # Z_spread I + Z_post I + V_uniform = V_drive. Additional ports
            # are zero-voltage sources in series with the stitching elements.
            a = np.ones((len(s), n + 1, n + 1), complex)
            a[:, :n, :n] = (modes[:, 1:] @ basis).reshape(len(s), n, n)
            a[:, :n, :n] += factor[:, None, None] * p.residual
            a[:, idx, idx] += r + s[:, None] * posts
            for j in range(d, d + len(c.stitches_mm)):
                a[:, j, j] += VIA_SHORT_OHM
            for j, cap in enumerate(c.caps, d + len(c.stitches_mm)):
                a[:, j, j] += cap.esr_ohm + s * cap.esl_h + 1 / (s * cap.c_f)
            a[:, -1, -1] = -1 / modes[:, 0]
            series[pos] = np.linalg.solve(a, np.eye(n + 1, d)[None])[:, :d, :]
        # Orient currents for the two physical terminals on each barrel.
        series *= np.outer(signs, signs)
        y = np.empty((len(f), 2*d, 2*d), complex)
        y[:, ::2, ::2] = y[:, 1::2, 1::2] = series
        y[:, ::2, 1::2] = y[:, 1::2, ::2] = -series
        diagonal = np.arange(2*d)
        y[:, diagonal, diagonal] += (2j*np.pi * f[:, None]) * caps
        return y

    return admittance
