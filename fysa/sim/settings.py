"""Simulation settings, saved in the project file (``sim_settings``).

One flat dataclass; each field carries its label, unit, group and help in
its metadata, so the GUI builds its forms from here and the report lists
every assumption with the value used. Values are SI (s, Hz, V, ohm, F)
and the forms show them in friendlier units through ``scale``.

Defaults are the recommendations made when the simulation phases were
built (and are listed in the report's assumptions):

* aggressors switch as a 50 MHz clock with 1 ns edges at 3.3 V from a
  40 ohm driver, and load each receiver with 5 pF;
* a pin with no model and no override is 1 kohm to AC ground (the
  maintainer's instruction for victims whose source and load cannot be
  read from the design);
* conductor and dielectric losses on, 1 um rms copper roughness;
* microstrip dispersion on for single traces (on the board measured to
  14 GHz the error drops in every band: docs/validation.md);
* a trace crossing a slot, void or split in its reference plane gets the
  opening's series impedance (:mod:`fysa.sim.planegap`; on because it is
  within a few percent of a 3D solver for a slot at low frequency, and an
  estimate on the pessimistic side for a split: docs/validation.md);
* in-band noise is measured up to the victim's own filter corner
  (found from the circuit), unless a band is set;
* a rail's estimated PDN models its plane pair as a cavity, each part at
  its position, with 0.25 mm ports.
"""
from __future__ import annotations

from dataclasses import MISSING, asdict, dataclass, field, fields
from typing import Any

from fysa.sim.eye_mask import AUTO, POINTS, mask_names


def _f(default: Any, label: str, unit: str = "", group: str = "", help: str = "",
       scale: float = 1.0, minimum: float | None = None, choices: tuple[str, ...] = ()):
    return field(default=default, metadata={
        "label": label, "unit": unit, "group": group, "help": help, "scale": scale,
        "minimum": minimum, "choices": choices})


AGG = "Aggressor drive"
VIC = "Victims"
LOSS = "Losses"
SUP = "Supply path"
TIM = "Timing"
CHAN = "Channel"
MASK = "Eye mask"
SIM = "Simulation"
BER = "Channel equalisation and BER"


@dataclass(frozen=True)
class SimSettings:
    # --- aggressors ----------------------------------------------------------
    clock_hz: float = _f(50e6, "Clock frequency", "MHz", AGG,
                         "Switching rate of the aggressor buses.", 1e6, 1.0)
    rise_s: float = _f(1e-9, "Edge rate (10-90 %)", "ns", AGG,
                       "Rise and fall time of an aggressor driver with no edge rate of "
                       "its own (set per part or pin in Models, or from its IBIS ramp).",
                       1e-9, 1e-12)
    v_io: float = _f(3.3, "Signal swing", "V", AGG, "Aggressor logic swing.", 1.0, 0.0)
    driver_r_ohm: float = _f(40.0, "Driver output resistance", "Ω", AGG,
                             "Used where a driver has no IBIS model.", 1.0, 0.0)
    receiver_c_f: float = _f(5e-12, "Receiver input capacitance", "pF", AGG,
                             "Used where a receiver has no IBIS model.", 1e-12, 0.0)
    pattern: str = _f("burst", "Activity", "", AGG,
                      "clock: the aggressors toggle all the time. burst: a transfer of "
                      "N clock cycles every frame (sets the in-band content).",
                      choices=("clock", "burst"))
    burst_cycles: int = _f(24, "Cycles per transfer", "", AGG,
                           "Clock cycles in one transfer (burst activity).", 1.0, 1)
    frame_s: float = _f(10e-6, "Transfer period", "µs", AGG,
                        "One transfer every this long (burst activity).", 1e-6, 1e-9)
    # --- victims -------------------------------------------------------------
    unknown_pin_ohm: float = _f(1000.0, "Unmodelled pin impedance", "Ω", VIC,
                                "An active pin with no model and no override: this "
                                "resistance to AC ground.", 1.0, 1e-3)
    band_hz: float = _f(0.0, "In-band limit", "kHz", VIC,
                        "Upper edge of the victim's signal band; 0 finds it from the "
                        "victim's filter.", 1e3, 0.0)
    emirr_db: float = _f(60.0, "Default EMIRR", "dB", VIC,
                         "EMI rejection of victim amplifier inputs (rectified offset "
                         "estimate) where a part has none set.", 1.0, 0.0)
    max_aggressors: int = _f(8, "Aggressors per victim", "", VIC,
                             "Strongest coupled aggressors simulated for each victim.",
                             1.0, 1)
    couple_aggressors: bool = _f(True, "Coupling between aggressors", "", VIC,
                                 "Where several aggressors run beside the victim together, "
                                 "simulate them as one coupled bundle, with their coupling "
                                 "to each other (they shield each other and change each "
                                 "other's edges). Off: each aggressor is coupled to the "
                                 "victim on its own and overlapping stretches keep only the "
                                 "strongest (faster).")
    return_in_total: bool = _f(False, "Count return-path noise in totals", "", VIC,
                               "Add the return-path lines (an aggressor's return current "
                               "crossing between reference planes, or detouring round a "
                               "void or split) into each victim's totals. Off: they are "
                               "listed as warnings only (they are estimates).")
    return_cavity: bool = _f(True, "Return-path cavity model", "", VIC,
                             "For an aggressor's layer change, model the cavity between "
                             "the two reference planes (its nearest stitching vias or "
                             "capacitors, the victim's two ends). Off: the quick detour "
                             "estimate for every return-path issue (much faster on a "
                             "board with many layer changes).")
    noise_limit_v: float = _f(1e-3, "Noise limit (peak)", "mV", VIC,
                              "Peak noise at the victim's receiver above this is flagged.",
                              1e-3, 0.0)
    # --- losses ----------------------------------------------------------------
    losses: bool = _f(True, "Model losses", "", LOSS,
                      "Conductor (skin effect, roughness) and dielectric losses.")
    roughness_um: float = _f(1.0, "Copper roughness (rms)", "µm", LOSS,
                             "Hammerstad roughness of the trace copper.", 1.0, 0.0)
    dispersion: bool = _f(True, "Microstrip dispersion", "", LOSS,
                          "The effective Dk and impedance of a single trace on an outer layer "
                          "rise with frequency (Kirschning and Jansen). Small below a few GHz, "
                          "and larger over a thick dielectric. Coupled traces are solved without "
                          "it, and so are traces with ground copper close beside them. Off: the "
                          "low-frequency values at every frequency.")
    # --- supply ------------------------------------------------------------------
    vrm_r_ohm: float = _f(2e-3, "Regulator output resistance", "mΩ", SUP,
                          "Estimated PDN: regulator output, where no Touchstone is "
                          "given.", 1e-3, 0.0)
    vrm_l_h: float = _f(20e-9, "Regulator output inductance", "nH", SUP,
                        "Estimated PDN: regulator loop inductance.", 1e-9, 0.0)
    cap_esl_h: float = _f(0.6e-9, "Decoupling capacitor ESL", "nH", SUP,
                          "Mounted inductance of each decoupling capacitor.", 1e-9, 0.0)
    cap_esr_ohm: float = _f(15e-3, "Decoupling capacitor ESR", "mΩ", SUP, "", 1e-3, 0.0)
    plane_model: bool = _f(True, "Plane-pair model", "", SUP,
                           "Estimated PDN: model a rail's plane pair as a cavity, with each "
                           "part at its position (spreading inductance, plane resonances). "
                           "Off: the rail is one point.")
    plane_port_r_m: float = _f(0.25e-3, "Plane port radius", "mm", SUP,
                               "Plane-pair model: the effective radius of a part's connection "
                               "to the planes (its vias).", 1e-3, 1e-6)
    psrr_dc_db: float = _f(80.0, "Default device PSRR at DC", "dB", SUP,
                           "Victim device supply rejection where none is set.", 1.0, 0.0)
    psrr_corner_hz: float = _f(1e3, "Default PSRR corner", "kHz", SUP,
                               "PSRR falls 20 dB/decade above this.", 1e3, 1.0)
    ldo_psrr_db: float = _f(60.0, "Default regulator PSRR", "dB", SUP,
                            "Upstream-to-downstream rejection of a regulator between "
                            "rails, flat to its corner.", 1.0, 0.0)
    ldo_corner_hz: float = _f(100e3, "Regulator PSRR corner", "kHz", SUP, "", 1e3, 1.0)
    # --- timing ------------------------------------------------------------------
    tco_s: float = _f(5e-9, "Clock-to-output (tco)", "ns", TIM, "", 1e-9, 0.0)
    tsu_s: float = _f(3e-9, "Setup time", "ns", TIM, "", 1e-9, 0.0)
    th_s: float = _f(1e-9, "Hold time", "ns", TIM, "", 1e-9, 0.0)
    max_skew_s: float = _f(100e-12, "Group skew limit", "ps", TIM,
                           "Delay spread within a bus or pair above this is flagged.",
                           1e-12, 0.0)
    overshoot_limit: float = _f(0.15, "Overshoot limit", "%", TIM,
                                "Fraction of the swing.", 0.01, 0.0)
    rx_clamps: bool = _f(True, "Receiver clamp estimate", "", TIM,
                         "Clip each receiver's voltage where its clamp diodes would "
                         "conduct (from its IBIS clamp curves, else a diode drop beyond "
                         "the rails) before measuring overshoot. An estimate: the "
                         "drivers stay linear and the clamps' damping of later ringing "
                         "is not modelled. Off: the linear result (pessimistic).")
    clamp_vf_v: float = _f(0.7, "Clamp diode drop", "V", TIM,
                           "Where a receiver has no IBIS clamp curves: it clamps this far "
                           "above the swing and below ground.", 1.0, 0.0)
    # --- channel --------------------------------------------------------------------
    data_rate_bps: float = _f(1e9, "Data rate", "Gb/s", CHAN,
                              "Channel analysis bit rate.", 1e9, 1.0)
    prbs_order: int = _f(7, "PRBS order", "", CHAN, "", 1.0, 7,
                         choices=("7", "9", "11", "15"))
    tx_swing_v: float = _f(0.8, "Transmitter swing", "V", CHAN,
                           "A pair: each leg's swing into its load, so Vp - Vn is "
                           "+/- this (a datasheet's VOD). Single-ended: before the load.", 1.0, 0.0)
    tx_r_ohm: float = _f(50.0, "Transmitter impedance", "Ω", CHAN,
                         "Per leg; a pair's receiver is 2× this differential.", 1.0, 1.0)
    tx_rise_s: float = _f(50e-12, "Transmitter edge (10-90 %)", "ps", CHAN, "", 1e-12, 1e-13)
    zdiff_target_ohm: float = _f(100.0, "Differential impedance target", "Ω", CHAN,
                                 "A coupled pair section outside the tolerance is flagged.",
                                 1.0, 1.0)
    zdiff_tol_pct: float = _f(10.0, "Differential impedance tolerance", "%", CHAN, "",
                              1.0, 0.0)
    ffe_taps: str = _f("", "TX FFE taps", "", CHAN,
                       "Comma-separated, e.g. -0.1, 0.8, -0.1 (blank: none).")
    ctle_db: float = _f(0.0, "CTLE peaking", "dB", CHAN,
                        "Receiver CTLE boost at Nyquist (0: none).", 1.0, 0.0)
    via_stub_factor: float = _f(3.0, "Via stub margin", "×", CHAN,
                                "A stub whose quarter-wave resonance is below this many "
                                "times the signal's knee frequency is flagged.", 1.0, 1.0)
    via_measured: bool = _f(True, "Via antipads from the copper", "", CHAN,
                            "A via barrel's impedance uses its real antipad: the "
                            "clearance to other nets' copper on each layer it passes, "
                            "else the distance to the nearest ground or supply via. Off: "
                            "every antipad is the via's pad plus 0.3 mm each side.")
    pads: bool = _f(True, "Model surface pads", "", CHAN,
                    "The trace inside a surface pad takes the pad's width, and pad copper "
                    "past the trace's end hangs there as a short open line: a pad is a brief "
                    "dip in impedance. Off: a pad is only the point where a part connects.")
    via_fields: bool = _f(True, "Vias from their fields", "", CHAN,
                          "With the copper loaded, a via's inductance follows its return "
                          "current through the vias that join the planes it passes, and its "
                          "capacitance is a field solution of its barrel, its pads and the "
                          "holes in the planes. Off: a coaxial line as wide as the antipad.")
    via_pads: bool = _f(False, "Via pad capacitance", "", CHAN,
                        "Only with Vias from their fields off. Adds the capacitance of each via pad to the reference planes "
                        "round it (a field solve of the pad, its barrel and the planes' "
                        "holes as measured from the copper) as a load on the barrel at "
                        "that layer. Off by default: see docs/validation.md, Via pads.")
    via_unused_pads: bool = _f(True, "Unused via pads are present", "", CHAN,
                               "With either of the two settings above on: count the pads on layers "
                               "where the net has no track (non-functional pads) as the "
                               "design file has them. Off: only the pads the net uses and "
                               "the via's two end pads, for a fabricator who removes the "
                               "rest.")
    backdrill_nets: str = _f("", "Back-drilled nets", "", CHAN,
                             "Nets whose via stubs are back-drilled, comma-separated; "
                             "* and ? match any text and any one character (DDR_*), a "
                             "lone * every net. For designs whose file does not record "
                             "back-drilling; a KiCad 10 via's own back-drill is always "
                             "read.")
    backdrill_stub_mm: float = _f(0.25, "Stub left by back-drilling", "mm", CHAN,
                                  "How much barrel a back-drill of the nets above leaves "
                                  "past the last layer the net uses. Your fabricator's "
                                  "figure; the default is FYSA's placeholder, not from a "
                                  "standard.", 1.0, 0.0)
    plane_gaps: bool = _f(True, "Model plane gaps", "", CHAN,
                          "Where a trace crosses a slot, a void or a split in its "
                          "reference plane, put the opening's series impedance into the "
                          "line: an inductance for a closed opening, the plane pair beyond "
                          "and the capacitors across for a split (needs the board's "
                          "copper). Off: every trace is solved over a solid plane.")
    steps: bool = _f(True, "Width steps and open ends", "", CHAN,
                     "Where a trace on an outer layer changes width (a pad included) or ends "
                     "open, add the small capacitance and inductance of the field there "
                     "(published formulas). Coupled traces, junctions of three traces and "
                     "inner layers go without. Off: widths are joined at a point.")
    side_copper: bool = _f(True, "Ground copper beside traces", "", CHAN,
                           "Where ground or supply copper is poured close beside a single trace, "
                           "solve the trace with it: it lowers the impedance (needs the board's "
                           "copper). Taken as 0 V, so the pour must be stitched to its plane. "
                           "Coupled traces are solved without it. Off: every trace is solved "
                           "without it.")
    use_3d: bool = _f(True, "Use 3D results", "", CHAN,
                      "Where a via or a plane crossing has been solved in 3D (Simulate > Solve "
                      "in 3D) and the board has not changed since, simulations use that result "
                      "in place of the via and plane-gap models. Off: the fast models "
                      "everywhere.")
    # --- eye mask (the names are those of fysa.sim.eye_mask.MaskChoice) ------------------
    eye_mask: str = _f(AUTO, "Mask", "", MASK,
                       "The mask drawn on every board eye. auto: the one of the net class's "
                       "interface profile, where it has one. custom: the typed-in one below. "
                       "A built-in mask is judged only at its own bit rate and test point.",
                       choices=tuple(mask_names()))
    mask_x1_ui: float = _f(0.15, "Typed-in mask starts at", "UI", MASK,
                           "From the crossing to the mask's outer corner.", 1.0, 0.0)
    mask_x2_ui: float = _f(0.35, "Typed-in mask at full height from", "UI", MASK,
                           "From the crossing. The same as the start: a rectangle. 0.5: a "
                           "diamond. Between: a hexagon.", 1.0, 0.0)
    mask_inner_v: float = _f(0.15, "Typed-in mask inner voltage", "mV", MASK,
                             "Plus and minus this about the middle (half the height).", 1e-3, 0.0)
    mask_outer_v: float = _f(0.0, "Typed-in mask outer voltage", "mV", MASK,
                             "Plus and minus this about the middle is the furthest the signal "
                             "may go; 0: no outer limit.", 1e-3, 0.0)
    mask_centre_v: str = _f("", "Typed-in mask middle", "V", MASK,
                            "Blank: 0 V on a pair, midway between the levels on a single line.")
    mask_jitter_ui: float = _f(0.0, "Transmitter total jitter", "UI", MASK,
                               "Peak to peak. The mask is widened by half of it each side, "
                               "because the eyes have no random jitter.", 1.0, 0.0)
    mask_shift: bool = _f(False, "Move the mask to its best position", "", MASK,
                          "In time, up to a quarter of a UI. Off: midway between the "
                          "crossings.")
    mask_point: str = _f("rx_pins", "Eyes are taken at", "", MASK,
                         "Where on the link the simulated eye is. rx_pins: the receiver's "
                         "pins. rx_connector and tx_connector: the net ends at the connector "
                         "at the receiving or transmitting end.", choices=tuple(POINTS))
    # --- channel: receive DFE, jitter, noise and the BER eye ----------------------------
    dfe_taps: int = _f(0, "Receive DFE taps", "", BER,
                       "Decision-feedback equaliser taps on the post-cursors next to the "
                       "main one, each set to cancel its cursor (0: no DFE). Applied after "
                       "the TX FFE and the CTLE.", 1.0, 0)
    dfe_tap_limit: float = _f(0.0, "DFE tap limit", "of main", BER,
                              "Largest DFE tap as a share of the main cursor; a cursor "
                              "beyond it is only partly cancelled (0: no limit).", 1.0, 0.0)
    dfe_floating_taps: int = _f(0, "Floating DFE taps", "", BER,
                                "Further DFE taps placed on the largest post-cursors beyond "
                                "the fixed ones.", 1.0, 0)
    dfe_floating_span_ui: int = _f(32, "Floating tap reach", "UI", BER,
                                   "The furthest post-cursor a floating tap may sit on.",
                                   1.0, 1)
    stat_eye: bool = _f(True, "Statistical (BER) eye", "", BER,
                        "Work out each channel's eye for random data at the target BER "
                        "from its pulse response: eye contour, height and width, bathtub "
                        "curves and a jitter budget.")
    target_ber: float = _f(1e-12, "Target BER", "", BER,
                           "The bit error ratio the statistical eye is read at.", 1.0, 1e-22)
    rx_noise_v: float = _f(0.0, "Receiver noise (rms)", "mV", BER,
                           "Gaussian voltage noise at the sampler, for the statistical eye "
                           "(0: none).", 1e-3, 0.0)
    rj_rms_ui: float = _f(0.0, "Random jitter (rms)", "UI", BER,
                          "Gaussian jitter between the data and the sampling clock, for "
                          "the statistical eye (0: none).", 1.0, 0.0)
    dj_pp_ui: float = _f(0.0, "Deterministic jitter (pk-pk)", "UI", BER,
                         "Dual-Dirac deterministic jitter, for the statistical eye.",
                         1.0, 0.0)
    sj_pp_ui: float = _f(0.0, "Sinusoidal jitter (pk-pk)", "UI", BER,
                         "Sinusoidal jitter, for the statistical eye.", 1.0, 0.0)
    # --- simulation -------------------------------------------------------------------
    f_max_hz: float = _f(0.0, "Highest frequency", "GHz", SIM,
                         "0 picks it from the fastest edge (5 / rise time).", 1e9, 0.0)

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> SimSettings:
        d = d or {}
        kw: dict[str, Any] = {}
        for f in fields(cls):
            if f.name not in d:
                continue
            default = f.default if f.default is not MISSING else None
            try:
                v = d[f.name]
                if isinstance(default, bool):
                    kw[f.name] = bool(v)
                elif isinstance(default, int):
                    kw[f.name] = int(v)
                elif isinstance(default, float):
                    kw[f.name] = float(v)
                    # Earlier versions stored a roughness typed in the
                    # setup tab in metres (1.5 became 1.5e-6).
                    if f.name == "roughness_um" and 0.0 < kw[f.name] < 1e-3:
                        kw[f.name] = float(f"{kw[f.name] * 1e6:.12g}")
                else:
                    kw[f.name] = str(v)
            except (TypeError, ValueError):
                continue
        return cls(**kw)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def changed(self) -> dict[str, Any]:
        """Only the values that differ from the defaults (what the project
        file keeps)."""
        base = SimSettings()
        return {k: v for k, v in asdict(self).items() if getattr(base, k) != v}

    def fmax(self, rise_s: float | None = None) -> float:
        if self.f_max_hz > 0:
            return self.f_max_hz
        return 5.0 / max(rise_s or self.rise_s, 1e-12)

    def knee_hz(self) -> float:
        """The highest frequency with much of a signal in it: 0.35 / the
        fastest edge set here (an IBIS driver may be faster)."""
        return 0.35 / max(min(self.rise_s, self.tx_rise_s), 1e-12)

    def ffe(self) -> list[float]:
        out = []
        for s in self.ffe_taps.replace(";", ",").split(","):
            s = s.strip()
            if s:
                try:
                    out.append(float(s))
                except ValueError:
                    continue
        return out


def settings_fields() -> list[tuple[str, dict[str, Any], Any]]:
    """``(name, metadata, default)`` for every setting, in order."""
    return [(f.name, dict(f.metadata), f.default) for f in fields(SimSettings)]
