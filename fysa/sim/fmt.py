"""Engineering-unit formatting for tables, the CLI and reports."""
from __future__ import annotations

import math


def eng(v: float | None, unit: str = "", digits: int = 3) -> str:
    """``0.00123, "V"`` -> ``1.23 mV``; ``None`` -> ``-``."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "-"
    if v == 0:
        return f"0 {unit}".strip()
    for scale, suf in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"),
                       (1e-6, "µ"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f")):
        if abs(v) >= scale * 0.9995:
            return f"{v / scale:.{digits}g} {suf}{unit}".strip()
    return f"{v:.{digits}g} {unit}".strip()
