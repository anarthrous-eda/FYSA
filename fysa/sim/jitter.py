"""Jitter: the Q scale, the dual-Dirac model and the jitter a sampler sees.

Sources
-------
* R. Stephens, "Jitter analysis: the dual-Dirac model, RJ/DJ, and Q-scale",
  Agilent Technologies white paper 5989-3206EN, 2004 (now Keysight). The
  model, the Q scale and ``TJ(BER) = DJ(dd) + 2 Q_BER RJ``.
* INCITS T11.2, "Fibre Channel - Methodologies for Jitter and Signal Quality
  Specification - MJSQ", technical report TR-35-2004. The same model and
  the multipliers (14.069 at a BER of 1e-12).

Neither document could be opened while this module was written (Keysight
serves only the paper's abstract without a download form: "The dual-Dirac
model is a tool for quickly estimating total jitter defined at a low bit
error ratio, TJ(BER)"; the T11 report is sold), so the formulas below are
*derived here* from the model, and ``tests/test_jitter.py`` checks the
derivation against direct numerical integration. Only the model's name and
the convention are taken from the documents, from memory of them.

The model
---------
Random jitter (RJ) is Gaussian with standard deviation ``rj`` (rms).
Deterministic jitter (DJ) is bounded; the dual-Dirac model replaces it with
two equal Dirac deltas ``dj`` apart, so an edge's time is distributed as ::

    f(t) = 1/2 N(t; -dj/2, rj) + 1/2 N(t; +dj/2, rj)

A sampler a time ``x`` inside the eye from the edge's mean position makes
an error when the edge lands beyond it *and* the neighbouring bit differs
(probability ``rho``, the transition density, 1/2 for random data) ::

    BER(x) = rho [ 1/2 Qf((x - dj/2) / rj) + 1/2 Qf((x + dj/2) / rj) ]

with ``Qf(q) = 1/2 erfc(q / sqrt 2)`` the Gaussian tail. Far down the tail
the nearer Dirac dominates: ``BER(x) ~ (rho / 2) Qf((x - dj/2) / rj)``.

The **convention** of the dual-Dirac budget drops the factor ``rho / 2`` and
asks that each edge's tail holds the whole BER: ``Qf(Q_BER) = BER``, so
``Q_BER = sqrt 2 erfcinv(2 BER)`` (7.034 at 1e-12), each edge closes the eye
by ``dj/2 + Q_BER rj``, and with an edge on each side ::

    TJ(BER) = DJ + 2 Q_BER RJ

This is what :func:`total_jitter` returns. Keeping the factor (the model
taken literally) gives ``DJ + 2 Qinv(BER / (rho / 2)) RJ``
(:func:`dual_dirac_eye_closure`), which is smaller: the convention's RJ
term is 2.9 % larger at 1e-12 with ``rho`` = 1/2. The convention is the conservative one.

Sinusoidal jitter of peak-to-peak ``sj`` has the arcsine density
``1 / (pi sqrt((sj/2)^2 - t^2))`` (the time a sine spends at each value).

What this leaves out: jitter is stationary and independent of the data;
RJ is unbounded Gaussian; DJ is two Diracs or a sine, not a measured
distribution; duty-cycle distortion and bounded uncorrelated jitter are not
separate terms; there is no clock recovery, so no jitter tracking.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.special import erfc, erfcinv

SQRT2 = math.sqrt(2.0)
#: Share of the Gaussian tail an error takes in the dual-Dirac model taken
#: literally: transition density 1/2 times the 1/2 weight of the nearer Dirac.
DUAL_DIRAC_TAIL = 0.25
#: The Gaussian part of a jitter density is cut off this many sigma out
#: (a tail probability of 8e-24).
GAUSS_SPAN = 10.0


def tail_of_q(q):
    """The Gaussian tail ``Qf(q) = 1/2 erfc(q / sqrt 2)``: the probability
    that a unit normal exceeds *q*. The BER of an ISI-free binary signal a
    distance ``A`` from its threshold in noise ``sigma`` is ``Qf(A / sigma)``."""
    return 0.5 * erfc(np.asarray(q, dtype=float) / SQRT2)


def q_of_ber(ber):
    """The inverse of :func:`tail_of_q`: ``Q = sqrt 2 erfcinv(2 BER)``
    (7.034 at 1e-12, 7.941 at 1e-15)."""
    return SQRT2 * erfcinv(2.0 * np.asarray(ber, dtype=float))


def total_jitter(rj_rms: float, dj_pp: float, ber: float = 1e-12) -> float:
    """Dual-Dirac total jitter ``TJ(BER) = DJ + 2 Q_BER RJ`` (see the module
    text), in the unit of its arguments."""
    return float(dj_pp + 2.0 * q_of_ber(ber) * rj_rms)


def dual_dirac_ber(x, rj_rms: float, dj_pp: float, transition_density: float = 0.5):
    """BER from one edge of the dual-Dirac model at a sampler *x* inside the
    eye from the edge's mean position (the module text's ``BER(x)``)."""
    x = np.asarray(x, dtype=float)
    if rj_rms <= 0:
        return transition_density * (0.5 * (x < 0.5 * dj_pp) + 0.5 * (x < -0.5 * dj_pp))
    return transition_density * 0.5 * (tail_of_q((x - 0.5 * dj_pp) / rj_rms)
                                       + tail_of_q((x + 0.5 * dj_pp) / rj_rms))


def dual_dirac_eye_closure(rj_rms: float, dj_pp: float, ber: float = 1e-12,
                           transition_density: float = 0.5) -> float:
    """How much of the unit interval both edges close at *ber* when the
    model is taken literally and the far Dirac's tail is negligible:
    ``DJ + 2 Qinv(BER / (rho / 2)) RJ``. Smaller than :func:`total_jitter`."""
    return float(dj_pp + 2.0 * q_of_ber(ber / (0.5 * transition_density)) * rj_rms)


@dataclass(frozen=True)
class JitterSpec:
    """Jitter between the data and the sampling clock, in unit intervals:
    Gaussian random jitter (rms), dual-Dirac deterministic jitter (peak to
    peak) and sinusoidal jitter (peak to peak). All are user inputs."""
    rj_rms_ui: float = 0.0
    dj_pp_ui: float = 0.0
    sj_pp_ui: float = 0.0

    @property
    def any(self) -> bool:
        return self.rj_rms_ui > 0 or self.dj_pp_ui > 0 or self.sj_pp_ui > 0

    @property
    def bounded_pp_ui(self) -> float:
        """Peak to peak of the bounded part (dual-Dirac plus sine)."""
        return self.dj_pp_ui + self.sj_pp_ui

    def tj_ui(self, ber: float = 1e-12) -> float:
        """``TJ = DJ + 2 Q_BER RJ`` of these inputs, the sine's peak to peak
        counted as deterministic jitter (its density is bounded by it)."""
        return total_jitter(self.rj_rms_ui, self.bounded_pp_ui, ber)


def _gauss_masses(sigma: float, step: float) -> np.ndarray:
    """A Gaussian's probability in bins *step* wide centred on multiples of
    *step*, out to :data:`GAUSS_SPAN` sigma, from tail differences (so the
    far bins keep their precision)."""
    m = int(math.ceil(GAUSS_SPAN * sigma / step)) + 1
    edges = (np.arange(m + 1) - 0.5) * step
    upper = tail_of_q(edges / sigma)             # P(X > edge), edge >= -step/2
    half = upper[:-1] - upper[1:]                # bins 0 .. m-1 (bin 0 whole)
    return np.concatenate([half[:0:-1], half])


def jitter_density(spec: JitterSpec, step_ui: float) -> tuple[np.ndarray, np.ndarray]:
    """The jitter's probability in bins *step_ui* wide: ``(offsets_ui,
    masses)``, the masses summing to 1 (less the Gaussian's cut-off tail).

    The sine is binned from its distribution function ``1/2 + asin(2 t /
    sj) / pi``, the Diracs go into the bin they fall in (shared between two
    in proportion when between centres) and the Gaussian is binned from its
    tail function, then the three are convolved.
    """
    if step_ui <= 0:
        raise ValueError("step_ui must be positive")
    masses = np.ones(1)
    if spec.sj_pp_ui > 0:
        a = 0.5 * spec.sj_pp_ui
        m = int(math.ceil(a / step_ui + 0.5))
        edges = np.clip((np.arange(-m, m + 1) + 0.5) * step_ui, -a, a)
        cdf = 0.5 + np.arcsin(edges / a) / math.pi
        masses = np.diff(np.concatenate([[0.0], cdf]))
    if spec.dj_pp_ui > 0:
        pos = 0.5 * spec.dj_pp_ui / step_ui
        i = int(math.floor(pos))
        f = pos - i
        dd = np.zeros(2 * (i + 1) + 1)
        c = i + 1
        for sign in (-1, 1):
            dd[c + sign * i] += 0.5 * (1.0 - f)
            dd[c + sign * (i + 1)] += 0.5 * f
        masses = np.convolve(masses, dd)
    if spec.rj_rms_ui > 0:
        masses = np.convolve(masses, _gauss_masses(spec.rj_rms_ui, step_ui))
    half = (len(masses) - 1) // 2
    return (np.arange(len(masses)) - half) * step_ui, masses


def sampling_weights(spec: JitterSpec, step_ui: float) -> tuple[np.ndarray, np.ndarray]:
    """Weights that average a quantity known at phases *step_ui* apart over
    the jitter: ``(shifts, weights)`` with ``mean(phi_i) = sum_d weights[d]
    value(phi_(i - shifts[d]))``.

    The quantity is taken to run straight between the phases it is known at,
    and the jitter's density (:func:`jitter_density` on a 32 times finer
    grid, finer still for a small RJ) is integrated against that, so the
    weights are right however small the jitter is beside the phase step.
    """
    if not spec.any:
        return np.zeros(1, dtype=int), np.ones(1)
    fine = step_ui / 32.0
    if spec.rj_rms_ui > 0:
        fine = min(fine, spec.rj_rms_ui / 6.0)
    n_sub = int(math.ceil(step_ui / fine))
    fine = step_ui / n_sub
    tau, w = jitter_density(spec, fine)
    d_max = int(math.ceil(abs(tau[0]) / step_ui)) + 1
    shifts = np.arange(-d_max, d_max + 1)
    # The hat function of each coarse phase, sampled at the fine offsets.
    hat = np.clip(1.0 - np.abs(tau[None, :] / step_ui - shifts[:, None]), 0.0, None)
    return shifts, hat @ w


@dataclass(frozen=True)
class JitterBudget:
    """A jitter breakdown at one BER, in unit intervals.

    ``rj_rms_ui`` and ``dj_pp_ui`` are the dual-Dirac pair fitted to the
    timing bathtub (:func:`fit_dual_dirac`), so the channel's own
    data-dependent jitter is inside ``dj_pp_ui``; ``tj_ui`` is ``DJ + 2
    Q_BER RJ`` of that pair; ``eye_closure_ui`` is 1 less the eye width read
    straight from the bathtub at the BER, which needs no model. ``inputs``
    is what was put in. ``fitted`` is ``False`` when a flank of the bathtub
    had too few points between the fit's BER levels to fit (the eye closed,
    or no Gaussian tail because RJ is zero); then RJ is 0 and DJ is the
    closure itself.
    """
    ber: float
    q_ber: float
    rj_rms_ui: float
    dj_pp_ui: float
    tj_ui: float
    eye_closure_ui: float
    inputs: JitterSpec
    fitted: bool

    def to_dict(self) -> dict:
        return {"ber": self.ber, "q_ber": self.q_ber, "rj_rms_ui": self.rj_rms_ui,
                "dj_pp_ui": self.dj_pp_ui, "tj_ui": self.tj_ui,
                "eye_closure_ui": self.eye_closure_ui, "fitted": self.fitted,
                "input_rj_rms_ui": self.inputs.rj_rms_ui,
                "input_dj_pp_ui": self.inputs.dj_pp_ui,
                "input_sj_pp_ui": self.inputs.sj_pp_ui,
                "input_tj_ui": self.inputs.tj_ui(self.ber)}


def _fit_flank(t: np.ndarray, ber: np.ndarray, lo: float, hi: float
               ) -> tuple[float, float] | None:
    """``(mu, sigma)`` of one flank: a straight line through the points with
    ``lo <= BER <= hi`` on the Q scale, ``Q = (t - mu) / sigma`` with ``t``
    running into the eye. ``None`` with fewer than two such points."""
    ok = (ber >= lo) & (ber <= hi)
    if ok.sum() < 2:
        return None
    q = q_of_ber(ber[ok] / DUAL_DIRAC_TAIL)
    slope, intercept = np.polyfit(t[ok], q, 1)
    if not np.isfinite(slope) or slope <= 0:
        return None
    return float(-intercept / slope), float(1.0 / slope)


def fit_dual_dirac(t_ui: np.ndarray, ber: np.ndarray, target_ber: float = 1e-12, *,
                   eye_closure_ui: float, inputs: JitterSpec | None = None,
                   fit_from_ber: float = 1e-3) -> JitterBudget:
    """Dual-Dirac RJ and DJ from a timing bathtub (*ber* at sampling offsets
    *t_ui* across one unit interval, the eye's centre inside).

    Each flank is fitted on the Q scale between *fit_from_ber* and a tenth
    of *target_ber*, where the bathtub is the tail of a Gaussian if RJ is
    there at all: ``BER = (rho / 2) Qf((t - mu) / sigma)``, so ``Q = Qinv(BER
    / (rho / 2))`` is a straight line in ``t`` whose slope is ``1 / sigma``
    and whose zero is the Dirac ``mu``. RJ is the mean of the two flanks'
    sigma and DJ is one unit interval less the distance between the two
    Diracs. The Q scale with ``rho / 2 = 1/4`` is the dual-Dirac model taken
    literally (module text); it is FYSA's choice of the fit's convention,
    and a channel whose data-dependent jitter is not two equal Diracs gets
    the pair that matches its tails, as on an oscilloscope.
    """
    t = np.asarray(t_ui, dtype=float)
    b = np.asarray(ber, dtype=float)
    spec = inputs or JitterSpec()
    q_ber = float(q_of_ber(target_ber))
    mid = int(np.argmin(b))
    lo, hi = 0.1 * target_ber, fit_from_ber
    left = _fit_flank(t[:mid + 1], b[:mid + 1], lo, hi)
    right = _fit_flank(-t[mid:], b[mid:], lo, hi)
    if left is None or right is None:
        return JitterBudget(target_ber, q_ber, 0.0, eye_closure_ui, eye_closure_ui,
                            eye_closure_ui, spec, False)
    rj = 0.5 * (left[1] + right[1])
    dj = 1.0 - (-right[0] - left[0])
    return JitterBudget(target_ber, q_ber, rj, dj, total_jitter(rj, dj, target_ber),
                        eye_closure_ui, spec, True)
