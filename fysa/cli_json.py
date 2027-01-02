"""Machine-readable results for the command line (``--json``).

Each function turns one analysis result into plain dicts and lists. Every
document carries ``command``, ``design``, ``fysa_version``, a ``verdict``
(``PASS`` / ``WARN`` / ``FAIL``), the ``settings`` or assumptions the
numbers rest on, and the rows. Values are SI unless the key names a unit.
"""
from __future__ import annotations

import json
import math
from typing import Any

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"


def _num(v: Any) -> Any:
    """JSON has no NaN or infinity: those become null."""
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _clean(o: Any) -> Any:
    if isinstance(o, dict):
        return {str(k): _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set, frozenset)):
        return [_clean(v) for v in o]
    if hasattr(o, "item") and callable(o.item) and getattr(o, "shape", None) == ():
        return _num(o.item())
    return _num(o)


def dumps(doc: dict) -> str:
    return json.dumps(_clean(doc), indent=2, ensure_ascii=False)


def header(command: str, board) -> dict:
    from fysa import __version__
    return {"command": command, "design": str(board.path), "fysa_version": __version__,
            "variant": board.variant.label if board.variant is not None else None}


def worst(statuses) -> str:
    statuses = list(statuses)
    if FAIL in statuses:
        return FAIL
    return WARN if WARN in statuses else PASS


def impedance_doc(board, rows, checks, nets) -> dict:
    out = header("impedance", board)
    out["assumptions"] = [
        "Reference planes are the adjacent copper layers, taken as solid.",
        "Ground or supply copper close beside a trace on its own layer is counted in z0_ohm "
        "(a mean over the length), not in a differential impedance; z0_alone_ohm is without it.",
        "Traces are rectangles; conductor loss is not in the impedance.",
        "A net fails when more than 5 % of its routed length is outside its target."]
    out["rows"] = [{
        "net": r.net, "layer": r.layer, "width_mm": r.width_mm, "length_mm": r.length_mm,
        "z0_ohm": r.z0, "z0_alone_ohm": r.alone, "z0_min_ohm": r.z_range[0],
        "z0_max_ohm": r.z_range[1], "copper_beside_mm": r.beside_mm,
        "eps_eff": r.eps_eff, "delay_ps": r.delay_ps, "kind": r.kind,
        "reference_planes": list(r.refs), "accuracy_pct": r.accuracy_pct,
        "accuracy_level": r.accuracy_level,
        "target_ohm": c.target.z_ohm if c.target else None,
        "target_differential": c.is_diff, "target_source": c.target.source if c.target else None,
        "compared_ohm": c.z if c.target else None, "coupled": c.coupled,
        "deviation_pct": c.dev_pct, "status": c.status} for r, c in zip(rows, checks, strict=True)]
    out["nets"] = [{"net": n.net, "length_mm": n.length_mm, "deviation_pct": n.dev_pct,
                    "within_tolerance": n.within, "status": n.status}
                   for n in sorted(nets.values(), key=lambda n: n.net)]
    judged = [n for n in nets.values() if n.status != "UNCHECKED"]
    out["summary"] = {"nets": len(nets), "with_target": len(judged),
                      "failing": sum(1 for n in judged if n.status == FAIL)}
    out["verdict"] = FAIL if out["summary"]["failing"] else (PASS if judged else "UNCHECKED")
    return out


def coupling_doc(board, res, limit_pct: float) -> dict:
    sc = res.coupling
    names = {c.layer_id: c.name for c in board.stackup.copper}
    out = header("coupling", board)
    out["settings"] = {"rise_time_ns": sc.settings.rise_time_ns, "limit_pct": limit_pct,
                       "aggressors_from": sc.aggressors_from, "victims_from": sc.victims_from}
    out["assumptions"] = ["Crosstalk is a share of the aggressor's swing with both ends of every "
                          "line taken as matched, every coupled stretch added. A victim that is "
                          "not matched can pick up more; the noise command simulates its real "
                          "ends."]
    out["pairs"] = [{
        "aggressor": p.aggressor, "victim": p.victim, "same_layer_mm": p.length_same,
        "broadside_mm": p.length_broadside, "min_gap_mm": p.min_spacing, "max_kc": p.max_kc,
        "next_pct": 100 * p.next, "fext_pct": 100 * p.fext,
        "layers": [names.get(x, str(x)) for x in sorted(p.layers)],
        "status": WARN if 100 * p.score > limit_pct else PASS} for p in sc.pairs]
    out["return_path_issues"] = [{
        "kind": i.kind, "net": i.net, "signal": i.xnet,
        "layer": names.get(i.layer_id, str(i.layer_id)), "x_mm": i.x, "y_mm": i.y,
        "detail": i.detail} for i in res.returns]
    out["summary"] = {"pairs": len(sc.pairs),
                      "over_limit": sum(1 for p in out["pairs"] if p["status"] == WARN),
                      "return_path_issues": len(res.returns)}
    out["verdict"] = WARN if out["summary"]["over_limit"] or res.returns else PASS
    return out


def noise_doc(board, p1, noise, supply) -> dict:
    s = noise.settings
    budgets = {b.victim: b for b in (supply.budgets if supply else [])}
    out = header("noise", board)
    out["settings"] = s.changed() | {
        "clock_hz": s.clock_hz, "rise_s": s.rise_s, "v_io": s.v_io, "pattern": s.pattern,
        "noise_limit_v": s.noise_limit_v}
    out["assumptions"] = [
        "Peaks add every path with the aggressors' edges aligned (worst case).",
        "In-band noise is the rms below the victim's own filter corner at its receiver.",
        "Lines marked estimate use FYSA's own model in place of design data; return-path "
        "lines are warnings and are in the total only when return_in_total is set."]
    rows = []
    for v in noise.victims:
        b = budgets.get(v.victim)
        paths = b.by_path() if b else {}
        total = b.peak_v if b else v.peak_rx_v
        rows.append({
            "victim": v.victim, "source_pin": v.source_pin, "receiver_pin": v.receiver_pin,
            "band_hz": v.band_hz, "crosstalk_peak_v": v.peak_rx_v,
            "supply_peak_v": paths.get("supply", 0.0), "total_peak_v": total,
            "inband_rms_v": b.inband_rms_v if b else v.inband_rms_v,
            "rectified_v": v.rectified_v,
            "driver_stimuli": {a.aggressor: a.stimulus for a in v.aggressors if a.stimulus},
            "worst_aggressor": v.aggressors[0].aggressor if v.aggressors else None,
            "status": WARN if total > s.noise_limit_v or v.flagged else PASS,
            "budget": [{"path": ln.path, "source": ln.source, "peak_v": ln.peak_v,
                        "inband_rms_v": ln.inband_rms_v, "detail": ln.detail,
                        "estimate": ln.estimate, "in_total": ln.in_total}
                       for ln in (b.lines if b else [])],
            "notes": list(v.notes)})
    out["victims"] = rows
    out["skipped"] = list(noise.skipped)
    out["notes"] = list(supply.notes) if supply else []
    out["summary"] = {"victims": len(rows),
                      "over_limit": sum(1 for r in rows if r["status"] == WARN)}
    out["verdict"] = worst(r["status"] for r in rows)
    return out


def si_doc(board, res) -> dict:
    s = res.settings
    out = header("si", board)
    out["settings"] = s.changed() | {"rise_s": s.rise_s, "driver_r_ohm": s.driver_r_ohm,
                                     "overshoot_limit": s.overshoot_limit,
                                     "max_skew_s": s.max_skew_s, "rx_clamps": s.rx_clamps}
    out["assumptions"] = [
        "IBIS drivers are linearised (output resistance and edge rate).",
        "Receiver clamps are an estimate; their damping of later ringing is not modelled."]
    out["nets"] = [{
        "net": r.net, "nets": list(r.nets), "driver": r.driver, "driver_model": r.driver_model,
        "driver_stimulus": r.activity.describe() if r.activity and r.activity.own else None,
        "z0_ohm": r.z0, "length_mm": r.length_mm, "delay_s": r.delay_s,
        "worst_overshoot": r.worst_overshoot,
        "monotonic": all(q.monotonic for q in r.receivers),
        "suggested_series_r_ohm": r.suggested_r,
        "overshoot_with_series_r": r.overshoot_terminated,
        "eye_height_v": r.eye.height_v if r.eye else None,
        "eye_receiver": r.eye_pin,
        "eye_mask": r.mask.to_json() if r.mask else None,
        "receivers": [{"pin": q.pin, "overshoot": q.overshoot, "undershoot": q.undershoot,
                       "settle_s": q.settle_s, "flight_s": q.flight_s,
                       "monotonic": q.monotonic,
                       "overshoot_unclamped": q.overshoot_unclamped} for q in r.receivers],
        "status": WARN if r.flagged else PASS, "notes": list(r.notes)} for r in res.nets]
    out["buses"] = [{
        "bus": b.name, "nets": list(b.nets), "skew_s": b.skew_s,
        "round_trip_margin_s": b.round_trip_margin_s, "detail": b.detail,
        "status": WARN if b.flagged else PASS} for b in res.buses]
    out["via_stubs"] = [{
        "net": v.net, "x_mm": v.x, "y_mm": v.y, "stub_mm": v.stub_mm, "resonance_hz": v.f_res_hz,
        "backdrill": v.backdrill, "full_stub_mm": v.full_stub_mm,
        "status": WARN if v.flagged else PASS} for v in res.stubs]
    out["skipped"] = list(res.skipped)
    out["summary"] = {
        "nets": len(res.nets), "nets_flagged": sum(1 for r in res.nets if r.flagged),
        "buses": len(res.buses), "buses_flagged": sum(1 for b in res.buses if b.flagged),
        "via_stubs": len(res.stubs), "stubs_flagged": sum(1 for v in res.stubs if v.flagged)}
    out["verdict"] = worst([x["status"] for x in out["nets"]]
                           + [x["status"] for x in out["buses"]]
                           + [x["status"] for x in out["via_stubs"]])
    return out


def channel_doc(board, res) -> dict:
    s = res.settings
    out = header("channel", board)
    out["settings"] = s.changed() | {
        "data_rate_bps": s.data_rate_bps, "tx_swing_v": s.tx_swing_v, "tx_r_ohm": s.tx_r_ohm,
        "tx_rise_s": s.tx_rise_s, "prbs_order": s.prbs_order, "ffe_taps": s.ffe_taps,
        "ctle_db": s.ctle_db, "dfe_taps": s.dfe_taps, "dfe_tap_limit": s.dfe_tap_limit,
        "dfe_floating_taps": s.dfe_floating_taps, "stat_eye": s.stat_eye,
        "target_ber": s.target_ber, "rx_noise_v": s.rx_noise_v, "rj_rms_ui": s.rj_rms_ui,
        "dj_pp_ui": s.dj_pp_ui, "sj_pp_ui": s.sj_pp_ui}
    out["assumptions"] = [
        "A channel whose net class has an interface profile runs at the profile's rate, "
        "edge, swing and impedance instead of the settings above.",
        "Profile limits are guide values, not a standard's compliance limits.",
        "Linear transmitter and receiver. The PRBS eye (eye_height_v, eye_width_ui) has "
        "no jitter or noise. Mode conversion is information and is not judged.",
        "ber_eye is the statistical eye: random data at target_ber, from the pulse "
        "response after the transmit FFE, the receive CTLE and the DFE. It holds "
        "inter-symbol interference and the jitter and noise of the settings (none unless "
        "set); no crosstalk, no clock recovery, no DFE error propagation. Its contour "
        "gives, at each t_ui (sampling time in UI from the eye's centre), the eye's "
        "upper_v and lower_v boundary in volts (null where closed). A profile's "
        "reference equaliser, where it has one, replaces the settings' CTLE and DFE."]
    out["channels"] = [{
        "channel": c.name, "kind": c.kind, "nets": list(c.nets), "tx": c.tx, "rx": c.rx,
        "profile": c.profile or None, "profile_label": c.profile_label or None,
        "data_rate_bps": c.data_rate,
        "zdiff_min_ohm": c.zdiff_range[0] if c.zdiff_range else None,
        "zdiff_max_ohm": c.zdiff_range[1] if c.zdiff_range else None,
        "target_ohm": c.z_target, "target_tol_pct": c.z_tol_pct,
        "length_mm": c.length_mm, "uncoupled_mm": c.uncoupled_mm, "skew_s": c.skew_s,
        "insertion_loss_db_nyquist": c.il_db_nyquist, "return_loss_db_nyquist": c.rl_db_nyquist,
        "mode_conversion_db_nyquist": c.mode_conv_db_nyquist,
        "eye_height_v": c.eye.height_v if c.eye else None,
        "eye_width_ui": c.eye.width_ui if c.eye else None,
        "pda_height_v": c.pda.height_v if c.pda else None,
        "eye_mask": c.mask.to_json() if c.mask else None,
        "equaliser": c.equaliser or None,
        "dfe": c.dfe.to_dict() if c.dfe is not None else None,
        "ber_eye": c.stat_eye.to_dict() if c.stat_eye is not None else None,
        "status": c.verdict,
        "checks": [{"name": k.name, "value": k.value, "limit": k.limit, "status": k.status}
                   for k in c.checks],
        "notes": list(c.verdict_notes) + list(c.notes)} for c in res.channels]
    out["skipped"] = list(res.skipped)
    st = [c["status"] for c in out["channels"]]
    out["summary"] = {"channels": len(st), "pass": st.count(PASS), "warn": st.count(WARN),
                      "fail": st.count(FAIL)}
    out["verdict"] = worst(st)
    return out
