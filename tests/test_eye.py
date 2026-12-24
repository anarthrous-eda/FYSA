from __future__ import annotations

import numpy as np
import pytest

from fysa.sim.eye import (
    EYE_COLS_PER_UI,
    _line_density,
    apply_frequency_response,
    ctle_response,
    delay_search_ui,
    eye_diagram,
    eye_metrics,
    ffe,
    peak_distortion,
    prbs,
    pulse_from_step,
    view_density,
    waveform_from_pulse,
)

SPU = 32


def rc_pulse(tau_ui: float, n_ui: int = 40) -> np.ndarray:
    n = np.arange(n_ui * SPU)
    step = 1.0 - np.exp(-n / (tau_ui * SPU))
    return pulse_from_step(step, SPU)


def test_prbs7_period_and_balance() -> None:
    p = prbs(7)
    assert len(p) == 127 and p.dtype == np.int8
    assert int(p.sum()) == 64
    long = prbs(7, n_bits=254)
    assert np.array_equal(long[:127], long[127:])
    # Maximal length: no shift below 127 reproduces the sequence.
    for s in range(1, 127):
        assert not np.array_equal(long[s:s + 127], long[:127])


@pytest.mark.parametrize("order", [9, 11, 15])
def test_prbs_balance_other_orders(order: int) -> None:
    p = prbs(order)
    assert len(p) == 2**order - 1
    assert int(p.sum()) == 2 ** (order - 1)


def test_prbs_big_order_capped() -> None:
    assert len(prbs(31)) == 1 << 16
    assert len(prbs(23, n_bits=1000)) == 1000


def test_waveform_matches_brute_force() -> None:
    rng = np.random.default_rng(3)
    pulse = rng.normal(size=5 * SPU)
    bits = np.array([1, 0, 0, 1, 1, 0, 1])
    wave = waveform_from_pulse(pulse, bits, SPU, v_high=0.8, v_low=-0.3)
    ref = np.zeros(len(bits) * SPU + len(pulse))
    for k, b in enumerate(bits):
        ref[k * SPU:k * SPU + len(pulse)] += (0.8 if b else -0.3) * pulse
    np.testing.assert_allclose(wave, ref[:len(wave)], atol=1e-12)


def test_ideal_channel_eye() -> None:
    bits = prbs(7)
    wave = waveform_from_pulse(np.ones(SPU), bits, SPU, v_high=1.0, v_low=-0.2)
    m = eye_metrics(wave, SPU)
    assert m.height_v == pytest.approx(1.2, abs=1e-9)
    assert m.width_ui == pytest.approx(1.0, abs=1e-6)
    assert m.level_one == pytest.approx(1.0) and m.level_zero == pytest.approx(-0.2)
    mb = eye_metrics(wave, SPU, bits=bits)
    assert mb.height_v == pytest.approx(1.2, abs=1e-9)
    eye = eye_diagram(wave, SPU)
    assert eye.counts.shape == (len(eye.v_edges) - 1, 2 * EYE_COLS_PER_UI)
    # Every trace passes through every column at least once.
    assert eye.counts.sum(axis=0).min() >= eye.n_traces_total
    assert eye.traces.shape[1] == 2 * SPU + 1
    assert eye.extent[:2] == pytest.approx((0.0, 2.0))


def test_rc_channel_pda_bounds_simulation() -> None:
    pulse = rc_pulse(0.7)
    bits = prbs(7, n_bits=127 * 3)
    wave = waveform_from_pulse(pulse, bits, SPU)
    sim = eye_metrics(wave, SPU, bits=bits)
    pda = peak_distortion(pulse, SPU, v_high=1.0, v_low=0.0)
    assert 0.0 < sim.height_v < 1.0
    assert pda.height_v <= sim.height_v + 1e-9
    assert pda.height_v > 0.0
    assert pda.worst_one - pda.worst_zero == pytest.approx(pda.height_v)


def test_ffe_opens_closed_eye() -> None:
    tau = 2.0
    pulse = rc_pulse(tau)
    bits = prbs(7, n_bits=127 * 3)
    closed = eye_metrics(waveform_from_pulse(pulse, bits, SPU), SPU, bits=bits)
    assert closed.height_v < 0.0
    k = np.exp(-1.0 / tau)
    eq = ffe(pulse, [1.0, -k], SPU, main=0)
    opened = eye_metrics(waveform_from_pulse(eq, bits, SPU), SPU, bits=bits)
    assert opened.height_v > 0.1
    assert peak_distortion(eq, SPU).height_v > 0.1


def test_ffe_alignment_and_normalisation() -> None:
    x = np.zeros(4 * SPU)
    x[SPU] = 1.0
    y = ffe(x, [-0.1, 0.8, -0.1], SPU)
    assert len(y) == len(x) + SPU
    assert y[SPU] == pytest.approx(0.8)
    assert y[0] == pytest.approx(-0.1) and y[2 * SPU] == pytest.approx(-0.1)


def test_ctle_dc_and_peaking() -> None:
    fz, fp1, fp2, dc = 1e9, 5e9, 10e9, -6.0
    assert ctle_response(np.array([0.0]), dc, fz, fp1, fp2)[0] == pytest.approx(
        10 ** (dc / 20))
    f = np.logspace(7, 12, 2001)
    mag = np.abs(ctle_response(f, dc, fz, fp1, fp2))
    f_pk = f[np.argmax(mag)]
    assert fz < f_pk < fp2
    assert mag.max() > 10 ** (dc / 20)


def test_apply_frequency_response() -> None:
    dt = 1e-12
    n = np.arange(2000)
    step = (n >= 10).astype(float)
    same = apply_frequency_response(step, dt, lambda f: np.ones_like(f, dtype=complex))
    np.testing.assert_allclose(same, step, atol=1e-12)
    out = apply_frequency_response(step, dt, lambda f: ctle_response(f, -6.0, 1e9, 5e9, 10e9))
    assert out[-1] == pytest.approx(10 ** (-6 / 20), rel=5e-3)
    # Small pre-response from the CTLE's 1/f tail truncated at Nyquist.
    assert abs(out[0]) < 5e-3


def test_long_channel_delay_is_found() -> None:
    # An ideal channel 12 UI long: a fixed 8 UI search folds the eye against
    # the wrong bits and reads it as closed; searching past the pulse's peak
    # finds the open eye (a long trace at a high rate).
    pulse = np.zeros(64 * SPU)
    pulse[12 * SPU:13 * SPU] = 1.0
    bits = prbs(7, 127 * 4)
    wave = waveform_from_pulse(pulse, bits, SPU)
    assert eye_metrics(wave, SPU, bits=bits).height_v < 0
    assert delay_search_ui(pulse, SPU) >= 13
    met = eye_metrics(wave, SPU, bits=bits, max_delay_ui=delay_search_ui(pulse, SPU))
    assert met.height_v == pytest.approx(1.0)
    # A short channel keeps the old minimum.
    assert delay_search_ui(rc_pulse(0.3), SPU) == 8


def test_eye_diagram_skips_a_long_channels_lead_in() -> None:
    # 24 UI of flight time: the waveform is 0 V until the first bit arrives,
    # a level neither symbol has; none of it may be folded into the eye.
    pulse = np.zeros(64 * SPU)
    pulse[24 * SPU:25 * SPU] = 1.0
    bits = prbs(7, 127 * 4)
    wave = waveform_from_pulse(pulse, bits, SPU, v_high=1.0, v_low=-1.0)
    ed = eye_diagram(wave, SPU)
    assert np.all(np.abs(ed.traces) > 0.5)


def test_eye_density_draws_edges_as_lines() -> None:
    # Four samples a UI and instant edges: an edge jumps from one level to the
    # other between two samples. The density used to hold only the sample
    # points (isolated blocks along each edge); it must be a continuous line.
    # A clock, so every folded trace is the same line.
    spu = 4
    bits = np.tile([1, 0], 256)
    wave = waveform_from_pulse(np.ones(spu), bits, spu, v_high=1.0, v_low=-1.0)
    ed = eye_diagram(wave, spu)
    hit = ed.counts > 0
    # One trace drawn alone has no gaps down any column...
    one, _pos = _line_density(ed.traces[:1], ed.v_edges, ed.counts.shape[1])
    for j in range(one.shape[1]):
        rows = np.nonzero(one[:, j])[0]
        assert len(rows) and rows[-1] - rows[0] + 1 == len(rows)
    # ...and the eye's edges reach every bin between the two levels.
    inside = (ed.v_edges[:-1] > -0.95) & (ed.v_edges[1:] < 0.95)
    assert hit[inside].any(axis=1).all()
    # The density lines up with the traces: at each of a trace's samples its
    # level is in the column holding that time, not half a column later.
    tr = ed.traces[0]
    for k in range(1, len(ed.t_ui) - 1):
        j = int(np.searchsorted(ed.t_edges, ed.t_ui[k], side="right") - 1)
        b = int(np.clip(np.searchsorted(ed.v_edges, tr[k], side="right") - 1,
                        0, len(ed.v_edges) - 2))
        assert hit[b, j] or hit[b, j - 1]


def test_eye_is_centred_between_its_crossings() -> None:
    # A slow clock's eye is flat nearly all the way across, so its tallest
    # opening can be beside an edge; the middle of the eye is what is centred.
    pulse = rc_pulse(0.04)
    wave = waveform_from_pulse(pulse, prbs(7, 127 * 3), SPU, v_high=3.3, v_low=0.0)
    ed = eye_diagram(wave, SPU)
    assert ed.centre_ui == 1.0
    step = np.diff(np.signbit(ed.traces - 1.65).astype(int), axis=1)
    _rows, at = np.nonzero(step)
    assert len(at)
    crossings = np.unique(np.round(ed.t_ui[at], 3))
    for t in crossings:
        assert min(abs(t - 0.5), abs(t - 1.5)) <= 1.0 / SPU


def test_view_density_is_as_fine_as_the_view() -> None:
    wave = waveform_from_pulse(rc_pulse(0.2), prbs(7, 127 * 3), SPU, v_high=1.0, v_low=-1.0)
    ed = eye_diagram(wave, SPU)
    # A tiny part of one edge fills a whole screen: it stays a thin line, with
    # no gap down any column it is in.
    hits = view_density(ed, (0.49, 0.51), (-0.05, 0.05), 400, 300)
    assert hits.shape == (300, 400) and 0 < hits.max() <= ed.n_traces_total
    assert (hits > 0).mean() < 0.1
    # Every fold is in every column of the full view, and none outside the eye.
    full = view_density(ed, (-0.5, 2.5), ed.extent[2:], 600, 200)
    t = np.linspace(-0.5, 2.5, 601)
    inside = (t[:-1] >= 0.0) & (t[1:] <= 2.0)
    assert full[:, inside].sum(axis=0).min() >= ed.n_traces_total
    assert not full[:, (t[1:] < 0.0) | (t[:-1] > 2.0)].any()


def test_eye_is_drawn_smoothly_at_any_zoom() -> None:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from fysa.plot_style import draw_eye
    wave = waveform_from_pulse(rc_pulse(0.2), prbs(7, 127 * 3), SPU, v_high=1.0, v_low=-1.0)
    ed = eye_diagram(wave, SPU)
    fig = Figure(figsize=(6, 4), dpi=100)
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_axis_off()
    image, _levels = draw_eye(ax, ed)
    assert ax.get_xlim() == pytest.approx((0.0, 2.0))

    def bright() -> np.ndarray:
        canvas.draw()
        return np.asarray(canvas.buffer_rgba())[..., 1] > 120

    assert 0.005 < bright().mean() < 0.1
    # The right way up: zoomed on the top half of the first edges only, there
    # is nothing below the lowest trace in view.
    ax.set_xlim(0.9, 1.1)
    ax.set_ylim(0.0, float(ed.v_edges[-1]))
    rows = np.nonzero(bright().any(axis=1))[0]
    assert len(rows) and rows.max() < 200          # row 0 is the top
    # One picture serves every redraw of the same view.
    drawn = image._drawn
    canvas.draw()
    assert image._drawn is drawn
