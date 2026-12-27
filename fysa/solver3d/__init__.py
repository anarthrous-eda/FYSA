"""3D field solving of one board structure (a via, a plane crossing, a small
footprint) with openEMS.

openEMS is a separate program (GPL-3.0-or-later, https://openems.de). FYSA
neither contains nor links it: it writes a model file, starts the program and
reads the probe files it leaves. ``install`` downloads it on request.

* :mod:`model`    the structure to solve, solver-independent;
* :mod:`extract`  builds it from a board;
* :mod:`mesh`     places the grid lines;
* :mod:`openems`  writes the model file, runs the program, follows it;
* :mod:`ports`    turns probe records into S-parameters at the via's centre;
* :mod:`solve`    the whole run, with its result and the second-mesh check;
* :mod:`store`    results kept with the project, found again by geometry.
"""
