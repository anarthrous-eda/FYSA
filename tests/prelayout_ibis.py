"""A synthetic IBIS file for the What-if tests, with known answers.

The driver's transistors are linear resistors (``r_on`` each), its clamps
diodes with a 0.3 V knee and 5 ohm slope, and its switching a linear ramp of
``Ku``, ``Kd`` over ``t_edge`` after ``t_delay``. Its V-t waveforms are
generated here by integrating that model into each fixture, so extracting
the switching coefficients back from them has an exact answer.

A current-mode differential driver (``lvds_out``: 3.5 mA steering with a
1.2 V common mode, as an LVDS transmitter), an input with clamps, a pair in
[Diff Pin] with a 100 ohm [Series Pin Mapping] model, and a
[Model Selector] are included.

Two power-aware copies of the driver have known answers too. ``drv_cc`` adds
a [Composite Current] table under every V-t table: the current through the
pull-up (and power clamp) into the fixture, which the model gives exactly,
plus a known extra current :func:`extra_current` - a ``sin^2`` crowbar
pulse of ``IX_PEAK`` over the edge, of charge ``IX_PEAK * T_EDGE / 2``.
``drv_pa`` also has [ISSO PU] / [ISSO PD] tables that fall linearly with
the rail shift, ``Ksso(Vt) = 1 - ISSO_SLOPE * Vt / VCC``, and the component
a [Pin Mapping] with its POWER and GND pins.
"""
from __future__ import annotations

import functools

import numpy as np

VCC = 1.8
R_ON = 40.0
C_COMP = 1e-12
T_DELAY = 0.2e-9
T_EDGE = 0.5e-9
IX_PEAK = 4e-3
ISSO_SLOPE = 0.5


def extra_current(t: np.ndarray) -> np.ndarray:
    """The crowbar current (A) of the power-aware models at *t* after an
    edge's trigger, flowing from the power rail to the ground rail."""
    x = (np.asarray(t, float) - T_DELAY) / T_EDGE
    return np.where((x > 0) & (x < 1), IX_PEAK * np.sin(np.pi * x) ** 2, 0.0)


def ksso(vt: float) -> float:
    """The power-aware model's gate modulation at rail shift *vt* (V)."""
    return 1.0 - ISSO_SLOPE * vt / VCC


def composite_current(rising: bool, r_fix: float, v_fix: float
                      ) -> tuple[np.ndarray, np.ndarray]:
    """``(t, I)``: the current from the power rail into the synthetic
    driver while it switches into its fixture."""
    t, v = waveform(rising, r_fix, v_fix)
    ku, _ = _k(t, rising)
    i_pc = np.maximum(0.0, (v - VCC) - 0.3) / 5.0
    return t, ku * (VCC - v) / R_ON - i_pc + extra_current(t)


def _k(t: np.ndarray, rising: bool) -> tuple[np.ndarray, np.ndarray]:
    x = np.clip((t - T_DELAY) / T_EDGE, 0.0, 1.0)
    on = x if rising else 1.0 - x
    return on, 1.0 - on


def _i_dev(v: float, ku: float, kd: float) -> float:
    """Current into the pad of the synthetic driver (clamps included)."""
    i_pu = -(VCC - v) / R_ON
    i_pd = v / R_ON
    i_gc = min(0.0, v + 0.3) / 5.0
    i_pc = max(0.0, (v - VCC) - 0.3) / 5.0
    return ku * i_pu + kd * i_pd + i_gc + i_pc


@functools.lru_cache(maxsize=None)
def waveform(rising: bool, r_fix: float, v_fix: float, t_end: float = 2e-9,
             n: int = 201) -> tuple[np.ndarray, np.ndarray]:
    """Die voltage of the synthetic driver into its fixture (RK4 on
    C dV/dt = -I_dev - (V - Vfix)/R)."""
    t = np.linspace(0.0, t_end, n)
    # Start at the DC state.
    v = _dc(not rising, r_fix, v_fix)
    out = [v]
    sub = 20
    h = (t[1] - t[0]) / sub

    def f(tt: float, vv: float) -> float:
        ku, kd = _k(np.array([tt]), rising)
        return (-_i_dev(vv, float(ku[0]), float(kd[0])) - (vv - v_fix) / r_fix) / C_COMP
    tt = 0.0
    for _ in range(1, n):
        for _ in range(sub):
            k1 = f(tt, v)
            k2 = f(tt + h / 2, v + h / 2 * k1)
            k3 = f(tt + h / 2, v + h / 2 * k2)
            k4 = f(tt + h, v + h * k3)
            v += h / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
            tt += h
        out.append(v)
    return t, np.array(out)


def _dc(high: bool, r_fix: float, v_fix: float) -> float:
    ku, kd = (1.0, 0.0) if high else (0.0, 1.0)
    lo, hi = -2.0, 4.0
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if _i_dev(mid, ku, kd) + (mid - v_fix) / r_fix > 0:
            hi = mid
        else:
            lo = mid
    return 0.5 * (lo + hi)


def _table(vs: np.ndarray, fn) -> str:
    return "\n".join(f"{v:9.4f}  {fn(v):.6e}  {fn(v):.6e}  {fn(v):.6e}" for v in vs)


def _wave_block(rising: bool, r_fix: float, v_fix: float) -> str:
    t, v = waveform(rising, r_fix, v_fix)
    kw = "Rising" if rising else "Falling"
    rows = "\n".join(f"{ti:.6e}  {vi:.6f}  {vi:.6f}  {vi:.6f}" for ti, vi in zip(t, v, strict=True))
    return (f"[{kw} Waveform]\nR_fixture = {r_fix:g}\nV_fixture = {v_fix:g}\n"
            f"V_fixture_min = {v_fix:g}\nV_fixture_max = {v_fix:g}\n{rows}\n")


def _wave_block_cc(rising: bool, r_fix: float, v_fix: float) -> str:
    """A V-t table with its [Composite Current] table."""
    t, i = composite_current(rising, r_fix, v_fix)
    rows = "\n".join(f"{ti:.6e}  {ii:.6e}  {ii:.6e}  {ii:.6e}" for ti, ii in zip(t, i, strict=True))
    return _wave_block(rising, r_fix, v_fix) + f"[Composite Current]\n{rows}\n"


def _power_aware_model(name: str, tables: str, isso: bool) -> str:
    waves = "".join(_wave_block_cc(r, rf, vf) for r in (True, False)
                    for rf, vf in ((50.0, 0.0), (50.0, VCC)))
    vt = np.linspace(-VCC, VCC, 37)
    isso_text = ""
    if isso:
        isso_text = ("[ISSO PD]\n" + _table(vt, lambda v: VCC / R_ON * ksso(v)) + "\n"
                     "[ISSO PU]\n" + _table(vt, lambda v: -VCC / R_ON * ksso(v)) + "\n")
    return f"""[Model]  {name}
Model_type  Output
Polarity  Non-Inverting
C_comp  1pF  1pF  1pF
[Voltage Range]  {VCC}  {VCC * 0.95}  {VCC * 1.05}
{tables}
{isso_text}[Ramp]
dV/dt_r  0.6/0.3n  0.6/0.4n  0.6/0.2n
dV/dt_f  0.6/0.3n  0.6/0.4n  0.6/0.2n
R_load = 50
{waves}
|
"""


def text() -> str:
    vs = np.linspace(-VCC, 2 * VCC, 55)
    pd = _table(vs, lambda v: v / R_ON)
    pu = _table(vs, lambda vt: -vt / R_ON)
    gc = _table(vs, lambda v: min(0.0, v + 0.3) / 5.0)
    pc = _table(vs, lambda vt: max(0.0, -vt - 0.3) / 5.0)
    # The LVDS driver: each leg steers 3.5 mA (pull-down sinks it, pull-up
    # sources it) behind 1 kohm to a 1.2 V common mode. Into 100 ohm across
    # the pair: Vdiff = 2 x 3.5 mA / (2/100 + 1/1000) = 0.333 V.
    lv_pd = _table(vs, lambda v: 3.5e-3 + (v - 1.2) / 1000.0)
    lv_pu = _table(vs, lambda vt: -3.5e-3 + ((VCC - vt) - 1.2) / 1000.0)
    waves = "".join(_wave_block(r, rf, vf) for r in (True, False)
                    for rf, vf in ((50.0, 0.0), (50.0, VCC)))
    iv = f"[Pulldown]\n{pd}\n[Pullup]\n{pu}\n[GND Clamp]\n{gc}\n[POWER Clamp]\n{pc}"
    power_aware = (_power_aware_model("drv_cc", iv, False)
                   + _power_aware_model("drv_pa", iv, True))
    return f"""[IBIS Ver]  6.1
[File Name]  synth.ibs
[File Rev]  1.0
[Component]  SYNTH
[Manufacturer]  FYSA tests
[Package]
| variable typ min max
R_pkg  0.2  0.1  0.3
L_pkg  1nH  0.8nH  1.2nH
C_pkg  0.3pF  0.2pF  0.4pF
[Pin]  signal_name  model_name  R_pin  L_pin  C_pin
1  OUT  drv
2  IN  rcv
3  TXP  lvds_out
4  TXN  lvds_out
5  RXP  lvds_in
6  RXN  lvds_in
7  SEL  drv_sel
8  OUTPA  drv_pa
9  OUTCC  drv_cc
10  VDD  POWER
11  VSS  GND
[Pin Mapping]  pulldown_ref  pullup_ref  gnd_clamp_ref  power_clamp_ref
8  GNDBUS  PWRBUS  GNDBUS  PWRBUS
9  GNDBUS  PWRBUS
10  NC  PWRBUS
11  GNDBUS  NC
[Diff Pin]  inv_pin  vdiff  tdelay_typ  tdelay_min  tdelay_max
3  4  0.1  20p  30p  10p
5  6  0.1  NA  NA  NA
[Series Pin Mapping]  pin_2  model_name
5  6  R_odt_100
[Model Selector]  drv_sel
drv  The CMOS driver
rcv  The input
|
[Model]  drv
Model_type  Output
Polarity  Non-Inverting
C_comp  1pF  1pF  1pF
[Temperature Range]  25  100  0
[Voltage Range]  {VCC}  {VCC * 0.95}  {VCC * 1.05}
[Pulldown]
{pd}
[Pullup]
{pu}
[GND Clamp]
{gc}
[POWER Clamp]
{pc}
[Ramp]
dV/dt_r  0.6/0.3n  0.6/0.4n  0.6/0.2n
dV/dt_f  0.6/0.3n  0.6/0.4n  0.6/0.2n
R_load = 50
{waves}
|
[Model]  rcv
Model_type  Input
Vinl = 0.6
Vinh = 1.2
C_comp  2pF  1.8pF  2.2pF
[Algorithmic Model]
Executable  Windows_cl19_64  rx_win64.dll  rx.ami
Executable  Linux_gcc_x86_64  rx_linux64.so  rx.ami
Executable  Darwin_clang_64  rx_mac64.dylib  rx.ami
[End Algorithmic Model]
[Model Spec]
Vinh  1.2  1.1  1.3
Vinl  0.6  0.55  0.65
[Voltage Range]  {VCC}  {VCC * 0.95}  {VCC * 1.05}
[GND Clamp]
{gc}
[POWER Clamp]
{pc}
|
[Model]  lvds_out
Model_type  Output
C_comp  1pF  1pF  1pF
[Voltage Range]  {VCC}  {VCC}  {VCC}
[Algorithmic Model]
Executable  Windows_cl19_64  tx_win64.dll  tx.ami
Executable  Linux_gcc_x86_64  tx_linux64.so  tx.ami
Executable  Darwin_clang_64  tx_mac64.dylib  tx.ami
[End Algorithmic Model]
[Pulldown]
{lv_pd}
[Pullup]
{lv_pu}
[Ramp]
dV/dt_r  0.2/0.15n  0.2/0.2n  0.2/0.1n
dV/dt_f  0.2/0.15n  0.2/0.2n  0.2/0.1n
|
[Model]  lvds_in
Model_type  Input
C_comp  1.5pF  1.5pF  1.5pF
[Voltage Range]  {VCC}  {VCC}  {VCC}
[GND Clamp]
{gc}
[POWER Clamp]
{pc}
[Algorithmic Model]
Executable  Windows_cl19_64  rx_win64.dll  rx.ami
Executable  Linux_gcc_x86_64  rx_linux64.so  rx.ami
Executable  Darwin_clang_64  rx_mac64.dylib  rx.ami
[End Algorithmic Model]
|
[Model]  R_odt_100
Model_type  Series
C_comp  0  0  0
[Voltage Range]  {VCC}  {VCC}  {VCC}
[R Series]  100  110  90
|
{power_aware}[End]
"""


AMI_TEXT = """(rx
  (Reserved_Parameters
    (AMI_Version (Usage Info) (Type String) (Value "7.1"))
    (Init_Returns_Impulse (Usage Info) (Type Boolean) (Value True))
    (GetWave_Exists (Usage Info) (Type Boolean) (Value True))
    (Ignore_Bits (Usage Info) (Type Integer) (Value 300))
    (Max_Init_Aggressors (Usage Info) (Type Integer) (Value 4))
    (Modulation (Usage In) (Type String) (Value "NRZ"))
  )
  (Model_Specific
    (CTLE
      (Mode (Usage In) (Type Integer) (List 1 2 3) (Default 2)
        (Description "Peaking"))
      (Gain_dB (Usage InOut) (Type Float) (Range 0 -3 6))
    )
    (Debug (Usage Info) (Type Boolean) (Default False))
  )
)
"""


TX_AMI_TEXT = """(tx
  (Reserved_Parameters
    (Init_Returns_Impulse (Usage Info) (Type Boolean) (Value True))
    (GetWave_Exists (Usage Info) (Type Boolean) (Value True))
    (Max_Init_Aggressors (Usage Info) (Type Integer) (Value 4))
  )
  (Model_Specific
    (Tap_Post (Usage In) (Type Float) (Range 0 -0.3 0))
  )
)
"""


def write(path) -> None:
    """The IBIS file, its .ami file and empty stand-ins for the AMI
    libraries (tests load a Python stand-in in their place)."""
    from pathlib import Path
    p = Path(path)
    p.write_text(text(), encoding="latin-1")
    (p.parent / "rx.ami").write_text(AMI_TEXT, encoding="latin-1")
    (p.parent / "tx.ami").write_text(TX_AMI_TEXT, encoding="latin-1")
    for n in ("rx", "tx"):
        for lib in (f"{n}_win64.dll", f"{n}_linux64.so", f"{n}_mac64.dylib"):
            (p.parent / lib).write_bytes(b"")
