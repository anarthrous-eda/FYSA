"""Design report: an HTML or PDF record of a signal-integrity review.

:func:`build_report` gathers the numbers into a :class:`Report`;
:func:`write_report` renders it. The viewer's Reports > Generate Report… and
the ``FYSA report`` CLI command are both thin wrappers over these (as in
FYPA's :mod:`fypa.report`).
"""
from __future__ import annotations

from pathlib import Path

from fysa.atomic_write import write_bytes, write_text
from fysa.report.collect import build_report
from fysa.report.model import Report, ReportSettings, report_to_json

__all__ = ["Report", "ReportSettings", "build_report", "report_to_json", "write_report"]


def write_report(report: Report, path: str | Path, fmt: str | None = None,
                 *, json_sidecar: bool = False) -> list[Path]:
    """Render ``report`` to ``path`` as ``"html"`` or ``"pdf"`` (from the
    suffix when ``fmt`` is omitted). With ``json_sidecar`` the numbers are
    also written beside it as ``<name>.json``. Returns the files written."""
    path = Path(path)
    fmt = (fmt or path.suffix.lstrip(".") or "html").lower()
    if fmt == "html":
        from fysa.report.html import render_html
        write_text(path, render_html(report))
    elif fmt == "pdf":
        from fysa.report.pdf import render_pdf
        write_bytes(path, render_pdf(report))
    else:
        raise ValueError(f"Unknown report format {fmt!r} (use html or pdf)")
    written = [path]
    if json_sidecar:
        j = path.with_suffix(".json")
        write_text(j, report_to_json(report))
        written.append(j)
    return written
