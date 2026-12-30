"""Measurements on one transient record. All levels come from the record itself."""
from __future__ import annotations

import math

import numpy as np

from fysa.prelayout.metrics import crossings


def _time(seconds: float) -> str:
    for scale, unit in ((1., "s"), (1e-3, "ms"), (1e-6, "µs"), (1e-9, "ns"), (1e-12, "ps")):
        if seconds >= scale or unit == "ps":
            return f"{seconds / scale:.4g} {unit}"
    return ""


def _volts(v: float) -> str:
    return f"{v * 1e3:.4g} mV" if 0 < abs(v) < 1. else f"{v:.4g} V"


def _levels(v: np.ndarray) -> tuple[float, float] | None:
    """Require two sustained levels before quoting a rise or overshoot.

    A single impulse or a decaying, AC-coupled step may have no high
    plateau. Avoid presenting its peak as a settled logic level.
    """
    low, high = float(np.min(v)), float(np.max(v))
    span = high - low
    if span <= 1e-12:
        return None
    middle = (high + low) / 2
    plateaus = []
    for mask in (v < middle, v >= middle):
        # Interior samples only, with an approximately flat neighbourhood.
        good = mask[1:-1] & mask[2:] & mask[:-2] & (np.abs(v[2:] - v[:-2]) < 0.03 * span)
        band = v[1:-1][good]
        if len(band) < 3:
            return None
        lo, hi = np.percentile(band, [15., 85.])
        if hi - lo > 0.12 * span:
            return None
        plateaus.append(float(np.median(band)))
    if plateaus[1] - plateaus[0] < .4 * span:
        return None
    return plateaus[0], plateaus[1]


def _eye(t, drive, rx, ui, initial, lag, threshold) -> float | None:
    """Minimum received one minus maximum zero at nominal mid-UI, using
    transmitted bit labels. Exclude initial transients and incomplete UIs.
    """
    if not (math.isfinite(ui) and ui > 0. and ui >= 8 * float(np.max(np.diff(t)))):
        return None
    span = t[-1] - initial - lag
    if span < 12 * ui:
        return None
    centres = initial + (np.arange(2, int(span / ui)) + .5) * ui
    tx = np.interp(centres, t, drive)
    high = tx >= threshold
    if min(int(np.sum(high)), int(np.sum(~high))) < 3:
        return None
    at_rx = np.interp(centres + lag, t, rx)
    if np.median(at_rx[high]) <= np.median(at_rx[~high]):
        return None
    return max(0., float(np.min(at_rx[high]) - np.max(at_rx[~high])))


def receiver_metrics(time_s, drive_v, rx_v, *, ui_s=None) -> dict[str, str]:
    """Return only supported measurements, with human-readable units.

    Rising delays are between the first upward half-level crossings. A
    waveform without a settled level gets only its measured range. Supply
    a UI in seconds for NRZ data or half a period for an alternating clock.
    Eye height describes the recorded bits only, with no BER extrapolation.
    """
    try:
        t, drive, rx = (np.asarray(a, float) for a in (time_s, drive_v, rx_v))
        ui = float(ui_s) if ui_s is not None else None
    except (TypeError, ValueError, OverflowError):
        return {}
    if t.ndim != 1 or t.size < 2 or drive.shape != t.shape or rx.shape != t.shape:
        return {}
    if any(not np.all(np.isfinite(a)) or np.max(np.abs(a)) > 1e100 for a in (t, drive, rx)):
        return {}
    if np.any(t[1:] <= t[:-1]):
        return {}
    vmin, vmax = float(np.min(rx)), float(np.max(rx))
    results = {"Peak": _volts(vmax), "Minimum": _volts(vmin),
               "Peak-to-peak": _volts(vmax - vmin)}
    levels = _levels(rx)
    if levels is None:
        return results
    lo, hi = levels
    swing = hi - lo
    results["Overshoot"] = _volts(max(0., vmax - hi))
    results["Undershoot"] = _volts(max(0., lo - vmin))
    mid, falls = crossings(t, rx, lo + .5 * swing)
    if not mid.size:
        return results
    # Use only a single edge. A later bit must never supply the 90% point.
    start = float(mid[0])
    end = float(next((x for x in falls if x > start), t[-1]))
    rises10, _ = crossings(t, rx, lo + .1 * swing)
    rises90, _ = crossings(t, rx, lo + .9 * swing)
    before = rises10[rises10 <= start]
    after = rises90[(rises90 >= start) & (rises90 < end)]
    if before.size and after.size:
        rise = float(after[0] - before[-1])
        # A vertical change between adjacent samples only bounds the rise.
        if rise >= np.median(np.diff(t)):
            results["Rise 10–90%"] = _time(rise)
        # Measure the excursion between successive extrema while still high.
        band = rx[(t >= after[0]) & (t < end)]
        if len(band) >= 5:
            changes = np.flatnonzero(np.diff(band))
            if len(changes) > 1:
                v = band[np.r_[changes, len(band) - 1]]
                peaks = v[1:-1][np.diff(np.sign(np.diff(v))) != 0]
                if len(peaks) >= 2:
                    results["Ringing p-p"] = _volts(float(np.max(np.abs(np.diff(peaks)))))
    source_levels = _levels(drive)
    if source_levels is None:
        return results
    threshold = sum(source_levels) / 2
    launches, _ = crossings(t, drive, threshold)
    if launches.size and launches[0] <= start:
        lag = start - float(launches[0])
        results["Delay 50%"] = _time(lag)
        if ui is not None and len(launches) >= 3:
            eye = _eye(t, drive, rx, ui, launches[0], lag, threshold)
            if eye is not None:
                results["Eye at mid-UI"] = _volts(eye)
    return results
