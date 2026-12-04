"""Design import: Altium and KiCad files into one board record.

Both readers produce :class:`fysa.importers.altium.extract.ExtractedProject`,
FYPA's typed board record, so the code here can later move into a package
shared with FYPA. The modules under this package are copies of FYPA's; see
the header of each file for its source and commit.

Entry point: :func:`fysa.importers.altium.extract.extract_project`, which
sends KiCad paths to the KiCad reader.
"""
