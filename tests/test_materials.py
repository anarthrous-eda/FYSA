"""The dielectric library: its values against the estimate they come from and
the frequency the loss model takes them at."""
from __future__ import annotations

import inspect

import pytest

from fysa.materials import LIBRARY, find, fr4_dk
from fysa.sim.loss import djordjevic_sarkar


def test_fr4_dk_limits():
    assert fr4_dk(0.0) == pytest.approx(6.1) and fr4_dk(1.0) == pytest.approx(3.2)


def test_library():
    """The estimates as shown, and no two entries look the same
    to :func:`find`."""
    assert [(m.name, m.dk) for m in LIBRARY] == [
        ("FR-4, general", 4.5), ("FR-4 106, 72 % resin", 3.7), ("FR-4 1080, 62 % resin", 3.9),
        ("FR-4 2116, 53 % resin", 4.1), ("FR-4 7628, 43 % resin", 4.4),
        ("Mid loss, generic", 3.8), ("Low loss, generic", 3.6),
        ("Very low loss, generic", 3.3), ("Ultra low loss, generic", 3.0)]
    assert all(find(m.dk, m.df) is m for m in LIBRARY)
    assert find(4.0, 0.02) is None and find(None, None) is None


def test_values_are_at_the_loss_models_frequency():
    """The library says 1 GHz: what the loss model takes Dk and Df at."""
    assert inspect.signature(djordjevic_sarkar).parameters["f_ref"].default == 1e9
    m = LIBRARY[0]
    eps = complex(djordjevic_sarkar(1e9, m.dk, m.df))
    assert eps.real == pytest.approx(m.dk) and -eps.imag / eps.real == pytest.approx(m.df)
