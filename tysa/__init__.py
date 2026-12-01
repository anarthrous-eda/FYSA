"""TYSA - Transmission-line Y-parameter Signal Analyser.

Signal-integrity analysis for Altium and KiCad PCB designs. The command-line
entry point is :func:`tysa.cli.main`, run through the ``TYSA.py`` launcher at
the repository root.
"""
#: The release version. Source checkouts say 0.0.0; the release workflow
#: (.github/workflows/release.yml) stamps the tag here before building.
__version__ = "0.0.0"

import os as _os  # noqa: E402

# One BLAS thread unless the user sets otherwise. TYSA's linear algebra is
# many small matrices (a circuit per frequency, a plane cavity per issue);
# OpenBLAS's default thread pool spends far longer coordinating than working
# on those (64 solves of 111 x 111 took 11 s with 16 threads, 0.06 s with
# one). It must be set before numpy is first imported, which importing this
# package does not do.
for _var in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    _os.environ.setdefault(_var, "1")
del _var

