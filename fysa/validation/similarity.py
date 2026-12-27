"""One number for how alike two sets of S-parameters are.

Two measures, both on the complex values (never on dB or magnitude alone):

* :func:`rms_complex_error`: ``sqrt(mean(|a - b|^2))`` over the frequency
  points of a band. Plain, strict, and sensitive to phase: two curves of the
  same shape that are shifted in frequency score badly. This is the number
  the measured-microstrip baseline in ``ExampleDesigns/Validation_FR4_Microstrip``
  is stated in.
* :func:`similarity`: the **S-parameters similarity** (SPS) of Y. Shlepnev,
  "Evaluation of S-Parameters Similarity with Modified Hausdorff Distance",
  arXiv:2105.10057 (v1 20 May 2021, v2 20 Aug 2021); also Simberian App Note
  #2021_05 and the IBIS summit talk of Aug 2021
  (https://ibis.org/summits/aug21a/shlepnev.pdf). As defined there:

  1. Every sample of one S-matrix element is a point in a 3D
     "real-imaginary-frequency" (RIF) space: ``(Re S, Im S, f / f_norm)``.
     ``f_norm`` sets the unit of the frequency axis; the paper uses 1 GHz for
     all its examples and says 100 MHz to 1 GHz give practically the same
     result for data stepped at 10 MHz.
  2. The distance from a point ``a`` of set A to set B is the smallest
     Euclidean distance to any point of B (the paper's eq. 3). Nothing is
     interpolated.
  3. The directed modified Hausdorff distance is the **mean** of those
     distances over the K points of A (eq. 4):
     ``d_MH(A, B) = (1 / K) sum_k min_n |a_k - b_n|``. The name and the
     choice of the mean are from M.-P. Dubuisson and A. K. Jain, "A modified
     Hausdorff distance for object matching", Proc. 12th Int. Conf. on
     Pattern Recognition, Jerusalem, 1994, pp. 566-568.
  4. ``SPS = 100 max(1 - d_MH, 0)`` percent per element (eq. 6); a whole
     S-matrix scores the **lowest** of its elements.
  5. Only the frequency band both sets cover is used.

  The paper suggests these tiers "for the broadband interconnect problems",
  from visual inspection of the IEEE EMC society's EvR-1 validation board
  data: **good** 99 to 100, **acceptable** 90 to 99, **inconclusive** 80 to
  90, **bad** below 80 (:func:`similarity_tier`). It says other tiers may
  suit other problems.

What is FYSA's reading, not the paper's wording
-----------------------------------------------
* The paper gives the directed distance (model A against measurement B) and
  says a symmetric one is ``max(d_MH(A, B), d_MH(B, A))``; it does not say
  which its examples use. FYSA's default is the **symmetric** one, as it
  cannot be flattered by a sparse A; ``directed=True`` gives A against B.
* The definitions here were taken from the arXiv paper's text; its
  equations were read through a text extraction, not typeset, so the
  equation numbers above are as extracted. The formulas themselves (points,
  nearest-point distance, mean, ``100 max(1 - d, 0)``, lowest element) agree
  with the IBIS slides.
* A band limit (``f_min_hz`` / ``f_max_hz``) is applied to both sets before
  anything else, as the paper's "SPS(10)", "SPS(35)" comparison bandwidths.

How the two measures differ: SPS lets a point match a neighbour at another
frequency at a cost of ``delta f / f_norm``, so an error in delay costs less
than in the RMS error, which charges it in full. How much less depends on
**how finely the sweeps are sampled**: a 1 % delay error on a 1 ns line to
10 GHz scores 83 at 100 MHz steps and 94 at 10 MHz steps
(``tests/test_similarity.py``), because only a fine sweep has a neighbour
with nearly the same value. On a shared grid the distance is never more than
the mean of ``|a - b|``. So state the step and ``f_norm`` with every score,
and compare scores only between sweeps of similar step. Both sets must be
referenced to the same port impedances; that is the caller's job.

Feature Selective Validation (IEEE Std 1597.1) is **not** implemented: the
standard could not be read while this was written, and FYSA does not
implement a metric from second-hand descriptions.

Command line, on two Touchstone files::

    python -m fysa.validation.similarity model.s2p measured.s2p --fmax-ghz 10
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike

#: The paper's unit of the frequency axis (Hz).
F_NORM_HZ = 1e9
#: Tier names and their lowest SPS, best first (Shlepnev 2021, suggested for
#: broadband interconnects).
TIERS: tuple[tuple[str, float], ...] = (
    ("good", 99.0), ("acceptable", 90.0), ("inconclusive", 80.0), ("bad", 0.0))
#: Rows of set A handled at once, to bound the memory of the distance table.
_CHUNK = 512


def _band(freq_hz: np.ndarray, f_min_hz: float | None, f_max_hz: float | None) -> np.ndarray:
    keep = np.ones(freq_hz.shape, bool)
    if f_min_hz is not None:
        keep &= freq_hz >= f_min_hz * (1.0 - 1e-12)
    if f_max_hz is not None:
        keep &= freq_hz <= f_max_hz * (1.0 + 1e-12)
    return keep


def _sweep(freq_hz: ArrayLike, s: ArrayLike) -> tuple[np.ndarray, np.ndarray]:
    """Frequencies ``(F,)`` and values ``(F, M)``: one column per element."""
    f = np.asarray(freq_hz, dtype=float)
    v = np.asarray(s, dtype=complex)
    if f.ndim != 1 or v.shape[:1] != f.shape:
        raise ValueError(f"need one value per frequency: {f.shape} frequencies, "
                         f"values of shape {v.shape}")
    return f, v.reshape(f.size, -1)


def rms_complex_error(s_a: ArrayLike, s_b: ArrayLike, freq_hz: ArrayLike | None = None, *,
                      f_min_hz: float | None = None, f_max_hz: float | None = None) -> float:
    """``sqrt(mean(|s_a - s_b|^2))`` of two sweeps on the **same** frequency
    points (any shape, e.g. ``(F,)`` or ``(F, N, N)``; all elements pooled).

    With *freq_hz*, only the points from *f_min_hz* to *f_max_hz* count. This
    is the definition of the measured-microstrip baseline
    (``reference/make_reference.py``): every point weighs the same, so the
    result depends on how the sweep is spaced."""
    a = np.asarray(s_a, dtype=complex)
    b = np.asarray(s_b, dtype=complex)
    if a.shape != b.shape:
        raise ValueError(f"shapes differ: {a.shape} and {b.shape}")
    if freq_hz is not None:
        f = np.asarray(freq_hz, dtype=float)
        if f.shape != a.shape[:1]:
            raise ValueError("freq_hz must have one entry per row of the data")
        keep = _band(f, f_min_hz, f_max_hz)
        a, b = a[keep], b[keep]
    elif f_min_hz is not None or f_max_hz is not None:
        raise ValueError("a band limit needs freq_hz")
    if a.size == 0:
        raise ValueError("no points to compare")
    return float(np.sqrt(np.mean(np.abs(a - b) ** 2)))


def _directed(fa: np.ndarray, a: np.ndarray, fb: np.ndarray, b: np.ndarray) -> float:
    """Mean over A's points of the distance to the nearest point of B, in RIF
    space; *fa* / *fb* are already divided by ``f_norm``."""
    total = 0.0
    for lo in range(0, fa.size, _CHUNK):
        d2 = (np.abs(a[lo:lo + _CHUNK, None] - b[None, :]) ** 2
              + (fa[lo:lo + _CHUNK, None] - fb[None, :]) ** 2)
        total += float(np.sqrt(d2.min(axis=1)).sum())
    return total / fa.size


def modified_hausdorff_distance(freq_a_hz: ArrayLike, s_a: ArrayLike, freq_b_hz: ArrayLike,
                                s_b: ArrayLike, *, f_norm_hz: float = F_NORM_HZ,
                                directed: bool = False) -> float:
    """The modified Hausdorff distance of two curves ``s(f)`` (one S-matrix
    element each, shape ``(F,)``) in RIF space. ``directed`` gives A against
    B only; the default is the larger of the two directions. No band is cut
    and nothing is interpolated: see :func:`similarity`."""
    fa, a = _sweep(freq_a_hz, s_a)
    fb, b = _sweep(freq_b_hz, s_b)
    if a.shape[1] != 1 or b.shape[1] != 1:
        raise ValueError("one S-matrix element at a time")
    if fa.size == 0 or fb.size == 0:
        raise ValueError("no points to compare")
    if f_norm_hz <= 0:
        raise ValueError("f_norm_hz must be positive")
    fa, fb, a, b = fa / f_norm_hz, fb / f_norm_hz, a[:, 0], b[:, 0]
    d = _directed(fa, a, fb, b)
    return d if directed else max(d, _directed(fb, b, fa, a))


def element_similarities(freq_hz: ArrayLike, s_a: ArrayLike, s_b: ArrayLike, *,
                         freq_b_hz: ArrayLike | None = None, f_norm_hz: float = F_NORM_HZ,
                         f_min_hz: float | None = None, f_max_hz: float | None = None,
                         directed: bool = False) -> np.ndarray:
    """SPS (percent) of every element, in the shape of one S-matrix (``()``
    for a single curve, ``(N, N)`` for N-ports). Arguments as
    :func:`similarity`."""
    fa, a = _sweep(freq_hz, s_a)
    fb, b = _sweep(freq_hz if freq_b_hz is None else freq_b_hz, s_b)
    if a.shape[1] != b.shape[1]:
        raise ValueError("the two sets have different numbers of elements")
    # Only the band both cover (the paper's rule), then the caller's limits.
    lo, hi = max(fa.min(), fb.min()), min(fa.max(), fb.max())
    ka = _band(fa, lo, hi) & _band(fa, f_min_hz, f_max_hz)
    kb = _band(fb, lo, hi) & _band(fb, f_min_hz, f_max_hz)
    if not ka.any() or not kb.any():
        raise ValueError("the two sets share no frequency band")
    out = np.empty(a.shape[1])
    for m in range(a.shape[1]):
        d = modified_hausdorff_distance(fa[ka], a[ka, m], fb[kb], b[kb, m],
                                        f_norm_hz=f_norm_hz, directed=directed)
        out[m] = 100.0 * max(1.0 - d, 0.0)
    return out.reshape(np.asarray(s_a).shape[1:])


def similarity(freq_hz: ArrayLike, s_a: ArrayLike, s_b: ArrayLike, *,
               freq_b_hz: ArrayLike | None = None, f_norm_hz: float = F_NORM_HZ,
               f_min_hz: float | None = None, f_max_hz: float | None = None,
               directed: bool = False) -> float:
    """S-parameters similarity (SPS) of two sweeps, 0 to 100 percent
    (Shlepnev 2021; see the module docstring).

    *s_a* and *s_b* are complex, shape ``(F,)`` for one curve or
    ``(F, N, N)`` for N-ports; an N-port scores the lowest of its elements.
    *freq_hz* are A's frequencies, and B's too unless *freq_b_hz* is given:
    the two sweeps need not share their points, only a band. *f_norm_hz* is
    the unit of the frequency axis (the paper's 1 GHz). *f_min_hz* /
    *f_max_hz* limit the band. ``directed=True`` measures A against B only
    (the paper's form for a model A with fewer points than a measurement B);
    the default is the worse of the two directions.

    Both sweeps must be referenced to the same port impedances."""
    return float(np.min(element_similarities(
        freq_hz, s_a, s_b, freq_b_hz=freq_b_hz, f_norm_hz=f_norm_hz, f_min_hz=f_min_hz,
        f_max_hz=f_max_hz, directed=directed)))


def similarity_tier(score: float) -> str:
    """``good`` (99 and above), ``acceptable`` (90 to 99), ``inconclusive``
    (80 to 90) or ``bad``: the tiers Shlepnev 2021 suggests for broadband
    interconnects."""
    for name, floor in TIERS:
        if score >= floor:
            return name
    return TIERS[-1][0]


@dataclass(frozen=True)
class Comparison:
    """Two N-port sweeps compared over one band."""
    f_min_hz: float
    f_max_hz: float
    #: SPS of every element (percent), ``(N, N)``.
    sps: np.ndarray
    #: RMS complex error of every element, ``(N, N)``; ``None`` when the two
    #: sweeps do not share their frequency points.
    rms: np.ndarray | None

    @property
    def score(self) -> float:
        """The lowest element's SPS."""
        return float(self.sps.min())

    @property
    def tier(self) -> str:
        return similarity_tier(self.score)


def compare(freq_a_hz: ArrayLike, s_a: ArrayLike, freq_b_hz: ArrayLike, s_b: ArrayLike, *,
            f_norm_hz: float = F_NORM_HZ, f_min_hz: float | None = None,
            f_max_hz: float | None = None, directed: bool = False) -> Comparison:
    """SPS and, where the frequency points are the same, the RMS complex
    error, of every element of two ``(F, N, N)`` sweeps."""
    fa, a = _sweep(freq_a_hz, s_a)
    fb, b = _sweep(freq_b_hz, s_b)
    shape = np.asarray(s_a).shape[1:]
    sps = element_similarities(fa, s_a, s_b, freq_b_hz=fb, f_norm_hz=f_norm_hz,
                               f_min_hz=f_min_hz, f_max_hz=f_max_hz, directed=directed)
    lo, hi = max(fa.min(), fb.min()), min(fa.max(), fb.max())
    ka = _band(fa, lo, hi) & _band(fa, f_min_hz, f_max_hz)
    kb = _band(fb, lo, hi) & _band(fb, f_min_hz, f_max_hz)
    rms = None
    if ka.sum() == kb.sum() and np.allclose(fa[ka], fb[kb], rtol=1e-9, atol=0.0):
        rms = np.sqrt(np.mean(np.abs(a[ka] - b[kb]) ** 2, axis=0)).reshape(shape)
    return Comparison(float(fa[ka].min()), float(fa[ka].max()), sps, rms)


def compare_touchstone(path_a, path_b, *, f_norm_hz: float = F_NORM_HZ,
                       f_min_hz: float | None = None, f_max_hz: float | None = None,
                       directed: bool = False) -> Comparison:
    """:func:`compare` on two Touchstone files, which must have the same
    number of ports and the same reference impedances."""
    from fysa.sim.touchstone import read_touchstone
    na, nb = read_touchstone(path_a), read_touchstone(path_b)
    if na.n_ports != nb.n_ports:
        raise ValueError(f"{na.n_ports} ports against {nb.n_ports}")
    if not np.allclose(na.z0, nb.z0, rtol=1e-6):
        raise ValueError(f"reference impedances differ ({na.z0} and {nb.z0} ohm): "
                         "renormalise one first (fysa.sim.netparams.renormalise)")
    return compare(na.freqs_hz, na.s, nb.freqs_hz, nb.s, f_norm_hz=f_norm_hz,
                   f_min_hz=f_min_hz, f_max_hz=f_max_hz, directed=directed)


def format_comparison(c: Comparison) -> str:
    """A few lines of plain text: the band, each element, the score."""
    n = c.sps.shape[0] if c.sps.ndim == 2 else 1
    sps = c.sps.reshape(n, n)
    rms = c.rms.reshape(n, n) if c.rms is not None else None
    lines = [f"Band {c.f_min_hz / 1e9:g} to {c.f_max_hz / 1e9:g} GHz"]
    for i in range(n):
        for j in range(n):
            extra = f", RMS complex error {rms[i, j]:.4f}" if rms is not None else ""
            lines.append(f"  S{i + 1}{j + 1}: SPS {sps[i, j]:.2f} %{extra}")
    if rms is None:
        lines.append("  (RMS error not given: the files have different frequency points)")
    lines.append(f"Similarity {c.score:.2f} % ({c.tier})")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(
        prog="python -m fysa.validation.similarity",
        description="S-parameters similarity (Shlepnev 2021) and RMS complex error of "
                    "two Touchstone files with the same ports and reference impedance.")
    p.add_argument("a", help="first Touchstone file (the model)")
    p.add_argument("b", help="second Touchstone file (the reference)")
    p.add_argument("--fmin-ghz", type=float, default=None, help="lowest frequency compared")
    p.add_argument("--fmax-ghz", type=float, default=None, help="highest frequency compared")
    p.add_argument("--fnorm-ghz", type=float, default=F_NORM_HZ / 1e9,
                   help="unit of the frequency axis (default 1)")
    p.add_argument("--directed", action="store_true",
                   help="measure the first file against the second only")
    args = p.parse_args(argv)
    try:
        c = compare_touchstone(
            args.a, args.b, f_norm_hz=args.fnorm_ghz * 1e9,
            f_min_hz=None if args.fmin_ghz is None else args.fmin_ghz * 1e9,
            f_max_hz=None if args.fmax_ghz is None else args.fmax_ghz * 1e9,
            directed=args.directed)
    except (OSError, ValueError) as e:
        print(f"error: {e}")
        return 2
    print(format_comparison(c))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
