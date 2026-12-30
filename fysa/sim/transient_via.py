"""Single-ended, electrically short via for the transient circuit engine.

Both terminals are referenced to their *local* plane. A series branch
contains the outer posts and the finite plane pair's driven impedance. The
latter already includes barrel/return loop inductance between those planes.
There is no second series inductor there. A rectangular pair without any
stitches is open at DC, even if both isolated sheets have the same net name.

The pi-model is an estimate below the first barrel resonance. It omits feed
de-embedding, stubs, mutual coupling and skin loss in the plated bore.
"""
from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

import numpy as np

from fysa.sim.netparams import y_to_s
from fysa.sim.plane import RHO_CU
from fysa.sim.returns import VIA_SHORT_OHM
from fysa.sim.transient_cavity import Capacitor, Cavity, driving_impedance
from fysa.sim.viafields import ViaShape, post_inductance_h, via_charges

if TYPE_CHECKING:
    from fysa.transient import Transition


def cavity_for(t: Transition) -> Cavity:
    """The same port geometry for the circuit, transient maps and sweeps."""
    t.validate()
    return Cavity(t.width_mm, t.height_mm, t.gap_mm, t.dk, (t.x_mm, t.y_mm),
                  (t.ref_a, t.ref_b), t.tan_d, t.drill_mm / 2, t.stitches,
                  tuple(Capacitor(*cap) for cap in t.caps))


def _pad_caps(t: Transition) -> tuple[float, float]:
    """Axisymmetric pad and barrel capacitance, split between local references."""
    length = t.length_mm
    # 1 oz copper where not specified. Restrict the thickness for thin substrates.
    copper = min(0.035, min(t.top_mm, t.bottom_mm, t.gap_mm) * 0.5)
    shape = ViaShape(t.drill_mm, t.pad_mm, 0, length, copper/2, length - copper/2,
                     ((0., copper), (length, copper)),
                     ((t.top_mm, copper, t.antipad_mm/2),
                      (length - t.bottom_mm, copper, t.antipad_mm/2)), t.dk)
    z, q, pads = via_charges(shape)
    top = z < t.top_mm + 0.5 * t.gap_mm
    return float((pads[0] + q[top].sum()) * 1e-12), float((pads[1] + q[~top].sum()) * 1e-12)


@lru_cache(maxsize=40)
def _cached_z(c: Cavity, freq_bytes: bytes) -> np.ndarray:
    """Share sweeps reused by waveform monitors and nonlinear iterations."""
    return driving_impedance(c, np.frombuffer(freq_bytes, dtype=np.float64))


def via_admittance(t: Transition, freq_hz: np.ndarray) -> np.ndarray:
    """Two-port Y in siemens at the signal via, with DC handled analytically."""
    c = cavity_for(t)
    f = np.asarray(freq_hz, dtype=float)
    if f.ndim != 1 or not np.all(np.isfinite(f) & (f >= 0)):
        raise ValueError("Via sweep needs a vector of finite, non-negative frequencies.")
    s = 2j * np.pi * f
    ca, cb = _pad_caps(t)
    post = sum(post_inductance_h(h, c.port_radius_mm) for h in (t.top_mm, t.bottom_mm))
    # Nominal 20 um plating, also regularises the ideal DC through connection.
    area = np.pi * ((c.port_radius_mm + .02)**2 - c.port_radius_mm**2) * 1e-6
    r = RHO_CU * t.length_mm * 1e-3 / area
    y = np.zeros(len(f), complex)
    ac = f > 0
    if ac.any():
        pos = f[ac]
        z = np.empty(len(pos), complex)
        for start in range(0, len(pos), 4096):
            sl = slice(start, start + 4096)
            z[sl] = _cached_z(c, pos[sl].tobytes())
        y[ac] = 1 / (r + post * s[ac] + z)
    if c.stitches_mm:
        y[~ac] = 1 / (r + VIA_SHORT_OHM / len(c.stitches_mm))
    out = np.empty((len(f), 2, 2), complex)
    out[:, 0, 0] = y + s * ca
    out[:, 1, 1] = y + s * cb
    out[:, 0, 1] = out[:, 1, 0] = -y
    return out


def s_parameters(t: Transition, freq_hz: np.ndarray) -> np.ndarray:
    """Two-port S for 50 ohm local ports in top, bottom order."""
    return y_to_s(via_admittance(t, freq_hz), 50.0)


def series_current(t: Transition, time_s: np.ndarray, va_v: np.ndarray, vb_v: np.ndarray,
                   ia_a: np.ndarray, ib_a: np.ndarray) -> np.ndarray:
    """A-to-B current through this pi-model, excluding the pad charging currents.

    Both terminal currents must be positive into the element. Average the two
    estimates to limit error from the sampled voltage derivatives.
    """
    ca, cb = _pad_caps(t)
    return 0.5 * (ia_a - ib_a - np.gradient(ca * va_v - cb * vb_v, time_s))
