"""The two portable SI Lab PDN tutorials in the FYSA example catalogue."""
from __future__ import annotations

from fysa.examples import Example, example_designs


def pdn_examples() -> list[Example]:
    """Use the same source/frozen paths and labels as the example launcher."""
    return [e for e in example_designs() if e.is_whatif and e.path.parent.name == "Multiport_PDN"]
