"""Touchstone reading / writing and network-parameter conversions, on
synthetic data."""
from __future__ import annotations

import numpy as np
import pytest

from fysa.sim import netparams
from fysa.sim.touchstone import Network, read_touchstone, write_touchstone


def _random_s(n: int, f: int = 5, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return 0.4 * (rng.standard_normal((f, n, n)) + 1j * rng.standard_normal((f, n, n)))


def _network(n: int, z0: float | list[float] = 50.0) -> Network:
    freqs = np.linspace(1e8, 5e9, 5)
    z = np.broadcast_to(np.asarray(z0, dtype=float), (n,)).copy()
    return Network(
        freqs_hz=freqs,
        s=_random_s(n),
        z0=z,
        comments=["synthetic test data"],
        ports=[f"P{k}" for k in range(n)],
    )


@pytest.mark.parametrize("n", [1, 2, 3, 4])
@pytest.mark.parametrize("fmt", ["RI", "MA", "DB"])
@pytest.mark.parametrize("version", [1, 2])
def test_round_trip(tmp_path, n, fmt, version):
    net = _network(n)
    path = tmp_path / f"dut.s{n}p"
    write_touchstone(path, net, fmt=fmt, version=version, unit="MHz")
    back = read_touchstone(path)
    np.testing.assert_allclose(back.freqs_hz, net.freqs_hz, rtol=1e-12)
    np.testing.assert_allclose(back.s, net.s, atol=1e-12)
    np.testing.assert_allclose(back.z0, net.z0)
    assert back.ports == net.ports
    assert "synthetic test data" in back.comments


def test_round_trip_v2_per_port_reference(tmp_path):
    net = _network(3, [50.0, 75.0, 25.0])
    path = tmp_path / "dut.s3p"
    write_touchstone(path, net, version=2)
    back = read_touchstone(path)
    np.testing.assert_allclose(back.z0, [50.0, 75.0, 25.0])
    np.testing.assert_allclose(back.s, net.s, atol=1e-12)
    with pytest.raises(ValueError, match="version=2"):
        write_touchstone(tmp_path / "bad.s3p", net, version=1)


def test_two_port_order_quirk_v1(tmp_path):
    path = tmp_path / "amp.s2p"
    path.write_text(
        "! synthetic amplifier\n"
        "# MHz S RI R 50\n"
        "100 0.1 0.0  2.0 0.0  0.01 0.0  0.2 0.0\n"
        "200 0.1 0.1\n"
        "    3.0 0.0  0.02 0.0  0.2 0.0\n"
    )
    net = read_touchstone(path)
    np.testing.assert_allclose(net.freqs_hz, [1e8, 2e8])
    assert net.s[0, 1, 0] == pytest.approx(2.0)  # S21
    assert net.s[0, 0, 1] == pytest.approx(0.01)  # S12
    assert net.s[1, 0, 0] == pytest.approx(0.1 + 0.1j)
    assert net.s[1, 1, 0] == pytest.approx(3.0)
    assert net.ports == ["1", "2"]


def test_two_port_v1_noise_data_ignored(tmp_path):
    path = tmp_path / "amp.s2p"
    path.write_text(
        "# GHz S MA R 50\n"
        "1 0.5 0 2 90 0.1 0 0.5 0\n"
        "2 0.5 0 2 90 0.1 0 0.5 0\n"
        "1 1.5 0.3 10 0.4\n"
    )
    net = read_touchstone(path)
    assert net.s.shape == (2, 2, 2)
    assert net.s[0, 1, 0] == pytest.approx(2j)


def test_two_port_v2_both_orders(tmp_path):
    body = "[Network Data]\n1 0.1 0 2 0 0.01 0 0.2 0\n[End]\n"
    head = "[Version] 2.0\n# GHz S RI R 50\n[Number of Ports] 2\n"
    a = tmp_path / "a.s2p"
    a.write_text(head + "[Two-Port Data Order] 21_12\n" + body)
    b = tmp_path / "b.s2p"
    b.write_text(head + "[Two-Port Data Order] 12_21\n" + body)
    assert read_touchstone(a).s[0, 1, 0] == pytest.approx(2.0)
    assert read_touchstone(b).s[0, 0, 1] == pytest.approx(2.0)


def test_series_resistor_from_y_file(tmp_path):
    # A series 50 ohm resistor: Y = [[1, -1], [-1, 1]] / 50, normalised by R
    # in version 1 to [[1, -1], [-1, 1]].
    path = tmp_path / "series.s2p"
    path.write_text("# GHz Y RI R 50\n1 1 0 -1 0 -1 0 1 0\n")
    s = read_touchstone(path).s[0]
    np.testing.assert_allclose(s, [[1 / 3, 2 / 3], [2 / 3, 1 / 3]], atol=1e-12)


def test_shunt_resistor_from_z_file_v2(tmp_path):
    # A shunt 25 ohm resistor: Z = 25 everywhere (unnormalised in version 2).
    # S11 = -Z0 / (Z0 + 2R) = -0.5, S21 = 2R / (Z0 + 2R) = 0.5.
    path = tmp_path / "shunt.s2p"
    path.write_text(
        "[Version] 2.0\n# GHz Z RI R 50\n[Number of Ports] 2\n"
        "[Two-Port Data Order] 12_21\n[Network Data]\n1 25 0 25 0 25 0 25 0\n[End]\n"
    )
    s = read_touchstone(path).s[0]
    np.testing.assert_allclose(s, [[-0.5, 0.5], [0.5, -0.5]], atol=1e-12)


def test_v2_lower_matrix_and_wrapped_reference(tmp_path):
    path = tmp_path / "sym.s3p"
    path.write_text(
        "[Version] 2.0\n# Hz S RI\n[Number of Ports] 3\n"
        "[Reference] 50 60\n 70\n[Matrix Format] Lower\n[Network Data]\n"
        "1e9 0.1 0\n 0.2 0 0.3 0\n 0.4 0 0.5 0 0.6 0\n[End]\n"
    )
    net = read_touchstone(path)
    np.testing.assert_allclose(net.z0, [50, 60, 70])
    np.testing.assert_allclose(
        net.s[0].real, [[0.1, 0.2, 0.4], [0.2, 0.3, 0.5], [0.4, 0.5, 0.6]]
    )


def test_unsupported_parameters_rejected(tmp_path):
    path = tmp_path / "h.s2p"
    path.write_text("# GHz H RI R 50\n1 1 0 0 0 0 0 1 0\n")
    with pytest.raises(ValueError, match="H parameters"):
        read_touchstone(path)


def test_conversion_round_trips_per_port_z0():
    s = _random_s(3)
    z0 = np.array([50.0, 75.0, 30.0])
    np.testing.assert_allclose(netparams.z_to_s(netparams.s_to_z(s, z0), z0), s, atol=1e-12)
    np.testing.assert_allclose(netparams.y_to_s(netparams.s_to_y(s, z0), z0), s, atol=1e-12)
    z = netparams.s_to_z(s, z0)
    np.testing.assert_allclose(netparams.y_to_z(netparams.z_to_y(z)), z, atol=1e-9)
    np.testing.assert_allclose(netparams.z_to_y(z), netparams.s_to_y(s, z0), atol=1e-12)


def test_renormalise_matches_z_route():
    s = _random_s(2)
    z_new = np.array([25.0, 100.0])
    via_z = netparams.z_to_s(netparams.s_to_z(s, 50.0), z_new)
    np.testing.assert_allclose(netparams.renormalise(s, 50.0, z_new), via_z, atol=1e-12)
    back = netparams.renormalise(netparams.renormalise(s, 50.0, z_new), z_new, 50.0)
    np.testing.assert_allclose(back, s, atol=1e-12)


def test_mixed_mode_uncoupled_thru_pair():
    t = np.exp(-1j * np.linspace(0.1, 3.0, 4)) * 0.9
    s = np.zeros((4, 4, 4), dtype=complex)
    s[:, 2, 0] = s[:, 0, 2] = t  # pos: port 0 -> port 2
    s[:, 3, 1] = s[:, 1, 3] = t  # neg: port 1 -> port 3
    mm = netparams.single_to_mixed(s, [(0, 1), (2, 3)])
    np.testing.assert_allclose(mm.sdd[:, 1, 0], t, atol=1e-15)
    np.testing.assert_allclose(mm.scc[:, 1, 0], t, atol=1e-15)
    assert np.max(np.abs(mm.sdc)) < 1e-15
    assert np.max(np.abs(mm.scd)) < 1e-15


def test_interpolate_with_delay_removal():
    delay = 1.3e-9
    coarse = np.linspace(1e8, 10e9, 11)
    fine = np.linspace(1e8, 10e9, 777)

    def line(f: np.ndarray) -> np.ndarray:
        return np.exp(-2j * np.pi * f * delay)[:, None, None] * np.ones((1, 2, 2))

    got = netparams.interpolate(coarse, line(coarse), fine, delay_s=delay)
    assert np.max(np.abs(got - line(fine))) < 1e-6
    plain = netparams.interpolate(coarse, line(coarse), fine)
    assert np.max(np.abs(plain - line(fine))) > 0.1  # why the delay option exists


def test_interpolate_holds_end_values():
    fs = np.array([1e9, 2e9])
    data = np.array([1.0, 3.0], dtype=complex)[:, None, None]
    out = netparams.interpolate(fs, data, np.array([0.0, 1.5e9, 5e9]))
    np.testing.assert_allclose(out[:, 0, 0], [1.0, 2.0, 3.0])


def test_passivity_and_reciprocity():
    thru = np.tile(np.array([[0, 1], [1, 0]], dtype=complex), (3, 1, 1))
    np.testing.assert_allclose(netparams.passivity_violation(thru), 0.0, atol=1e-12)
    np.testing.assert_allclose(netparams.reciprocity_error(thru), 0.0)
    gain = np.tile(np.array([[0, 0], [2, 0]], dtype=complex), (3, 1, 1))
    assert np.all(netparams.passivity_violation(gain) > 0.9)
    np.testing.assert_allclose(netparams.reciprocity_error(gain), 2.0)
