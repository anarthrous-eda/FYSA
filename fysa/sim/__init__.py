"""Circuit simulation for crosstalk, supply noise, SI and channel analysis.

One frequency-domain engine (:mod:`fysa.sim.circuit`) serves every phase:
lumped parts, coupled transmission lines and N-port blocks are stamped into a
nodal matrix per frequency, and waveforms come back through the FFT.
"""
