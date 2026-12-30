"""The dielectric library: its values against the estimate they come from and
the frequency the loss model takes them at."""
from __future__ import annotations

import inspect

import pytest

from fysa.materials import (
    EMC,
    GENERIC,
    LIBRARY,
    Material,
    dk_at_1ghz,
    fr4_dk,
    matches,
    material_label,
)
from fysa.sim.loss import djordjevic_sarkar


def test_fr4_dk_limits():
    assert fr4_dk(0.0) == pytest.approx(6.1) and fr4_dk(1.0) == pytest.approx(3.2)


def test_library():
    """The estimates as shown, none with the values of another entry."""
    assert [(m.name, m.dk) for m in GENERIC] == [
        ("FR-4, general", 4.5), ("FR-4 106, 72 % resin", 3.7), ("FR-4 1080, 62 % resin", 3.9),
        ("FR-4 2116, 53 % resin", 4.1), ("FR-4 7628, 43 % resin", 4.4),
        ("Mid loss, generic", 3.8), ("Low loss, generic", 3.6),
        ("Very low loss, generic", 3.3), ("Ultra low loss, generic", 3.0)]
    assert all(matches(m.dk, m.df) == (m,) for m in GENERIC)
    assert matches(4.05, 0.02) == () == matches(None, None)


def _emc(name: str) -> Material:
    return next(m for m in LIBRARY if m.name == f"EMC {name}")


def test_emc_values_as_the_datasheets_give_them():
    """The products asked for, at 1 GHz; one quoted at 10 GHz only is
    converted, and its note says so."""
    for name, dk, df in (("EM-888, 50 % resin", 3.8, 0.0055),
                         ("EM-890, 55 % resin", 3.5, 0.0033),
                         ("EM-890, 70 % resin", 3.1, 0.0027),
                         ("EM-892K2, 70 % resin", 2.85, 0.0010)):
        m = _emc(name)
        assert (m.dk, m.df) == (dk, df) and "Quoted at" not in m.note
    m = _emc("EM-A56, 50 % resin")
    assert (m.dk, m.df) == (3.73, 0.005) and "Quoted at 10 GHz (Dk 3.7, Df 0.005)" in m.note
    assert "preliminary" in _emc("EM-S570, 50 % resin").note
    names = [m.name for m in LIBRARY]
    assert len(set(names)) == len(names) and len({m.product for m in LIBRARY if m.maker == EMC}) == 43
    assert all(1 < m.dk < 5 and 0 < m.df < 0.03 for m in LIBRARY)


def test_products_with_the_same_values_are_named_together():
    m = _emc("EM-888(S), 50 % resin")
    found = matches(m.dk, m.df)
    assert m in found
    assert material_label(found) == "EMC EM-888 / EM-888(S) / EM-888(S)(A), 50 % resin"


def test_conversion_agrees_with_the_loss_model():
    for dk, df, ghz in ((4.0, 0.02, 10), (3.9, 0.007, 10), (3.4, 0.013, 2)):
        eps = complex(djordjevic_sarkar(1e9, dk, df, ghz * 1e9))
        assert dk_at_1ghz(dk, df, ghz) == pytest.approx(eps.real, abs=0.005)
        assert -eps.imag / eps.real == pytest.approx(df, rel=0.03)


def test_values_are_at_the_loss_models_frequency():
    """The library says 1 GHz: what the loss model takes Dk and Df at."""
    assert inspect.signature(djordjevic_sarkar).parameters["f_ref"].default == 1e9
    m = LIBRARY[0]
    eps = complex(djordjevic_sarkar(1e9, m.dk, m.df))
    assert eps.real == pytest.approx(m.dk) and -eps.imag / eps.real == pytest.approx(m.df)
