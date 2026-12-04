"""What-if mode: pre-layout signal-integrity experiments with no board.

A *topology* (:mod:`fysa.prelayout.topology`) is a schematic of blocks -
drivers and receivers (ideal or IBIS), transmission lines (typed in, from a
cross-section, RLGC or Touchstone), passive parts, terminations and
S-parameter blocks - joined by wires, saved as a JSON ``.whatif`` file.
:mod:`fysa.prelayout.run` simulates it at the chosen IBIS corners and over any
parameter sweeps, with either engine:

* **Live** (:mod:`fysa.prelayout.engine_linear`): every IBIS buffer linearised
  at its DC operating point, the whole circuit solved in the frequency
  domain - fast enough to follow edits as they are made;
* **Accurate** (:mod:`fysa.prelayout.engine_nonlinear`): the buffers' full I-V
  tables and V-t switching, stepped in time against the linear
  interconnect's impulse response.

Nothing here reads a board; What-if never depends on a design being open.
"""
