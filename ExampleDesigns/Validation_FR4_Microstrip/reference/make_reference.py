"""Build the reference files in this folder from the SMA-PCB-mTRL-kit.

  git clone https://github.com/ZiadHatab/SMA-PCB-mTRL-kit
  pip install numpy scipy scikit-rf
  python make_reference.py path/to/SMA-PCB-mTRL-kit [output folder]

The multiline TRL calibration is the kit author's own (mTRL.py, "TUG" method).
"""
import contextlib
import csv
import io
import json
import sys
from pathlib import Path
import numpy as np
import skrf as rf
from scipy.optimize import minimize

C0 = 299792458.0
KIT = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).parent
sys.path.insert(0, str(KIT))
from mTRL import mTRL  # noqa: E402

FMAX = 14e9            # the kit author's limit for stable data
W50, W90, L90, H, T = 2.941e-3, 0.880e-3, 20e-3, 1.55e-3, 35e-6
LINES = {"line_0_0mm": 0, "line_2_5mm": 2.5e-3, "line_10_0mm": 10e-3,
         "line_15_0mm": 15e-3, "line_50_0mm": 50e-3}
DB = 20 / np.log(10)

def net(name):
    return rf.Network(str(KIT / "Measurements" / name))[f"0.1-{FMAX/1e9}ghz"]

def calibrate(skip=None, method="run_tug"):
    use = {k: v for k, v in LINES.items() if k != skip}
    cal = mTRL(lines=[net(k + ".s2p") for k in use], line_lengths=list(use.values()),
               reflect=[net("short_0_0mm.s2p")], reflect_est=[-1], reflect_offset=[0],
               ereff_est=3.5 + 0j, switch_term=[net("Gamma_21.s1p"), net("Gamma_12.s1p")])
    with contextlib.redirect_stdout(io.StringIO()):
        getattr(cal, method)()
    return cal

cal = calibrate()
f, w = cal.f, 2 * np.pi * cal.f
eeff50, loss50 = cal.ereff.real, cal.gamma.real * DB / 100
S = cal.apply_cal(net("step_line.s2p")).s

# Spread: the other algorithm, and each extra line left out in turn.
alt = [calibrate(method="run_multical")] + [calibrate(skip=k) for k in list(LINES)[1:4]]
d_e = np.max([abs(a.ereff.real - eeff50) for a in alt], 0)
d_l = np.max([abs(a.gamma.real * DB / 100 - loss50) for a in alt], 0)
d_s = np.max([abs(a.apply_cal(net("step_line.s2p")).s - S).max((1, 2)) for a in alt], 0)

# --- independent closed-form model (scikit-rf MLine) -------------------------
def line(width, dk, df):
    m = rf.media.MLine(rf.Frequency.from_f(f, unit="hz"), w=width, h=H, t=T, ep_r=dk,
                       tand=df, rho=1.72e-8, rough=0, model="hammerstadjensen",
                       disp="kirschningjansen", diel="djordjevicsvensson",
                       f_epr_tand=1e9)
    return m.gamma, m.z0_characteristic

def cascade(g, z, zref, length):
    """S of a line (g, z) between planes referenced to zref."""
    r = (z - zref) / (z + zref); p = np.exp(-g * length); d = 1 - (r * p) ** 2
    return r * (1 - p ** 2) / d, p * (1 - r ** 2) / d

def fit_err(x):
    g, _ = line(W50, x[0], x[1])
    e = (g.imag * C0 / w) ** 2; l = g.real * DB / 100
    return np.mean(((e - eeff50) / eeff50 / .01) ** 2) + np.mean(((l - loss50) / .02) ** 2)

fit = minimize(fit_err, [4.8, .018], method="Nelder-Mead", options={"xatol": 1e-4, "fatol": 1e-6})
dk, df = fit.x

def predict(dk_, df_):
    _, z50 = line(W50, dk_, df_); g, z = line(W90, dk_, df_)
    s11, s21 = cascade(g, z, z50, L90)
    return s11, s21, g, z, z50

s11, s21, g90, z90, z50 = predict(dk, df)
m11, m21 = (S[:, 0, 0] + S[:, 1, 1]) / 2, (S[:, 1, 0] + S[:, 0, 1]) / 2
rms = lambda a, b, m: float(np.sqrt(np.mean(abs(a - b)[m] ** 2)))
bands = {n: (f <= hi) for n, hi in (("0.1-5 GHz", 5e9), ("0.1-10 GHz", 10e9), ("0.1-14 GHz", 14e9))}
score = {n: {"S11_rms_error": round(rms(s11, m11, m), 4), "S21_rms_error": round(rms(s21, m21, m), 4)}
         for n, m in bands.items()}
s44 = predict(4.4, df)
score44 = {n: {"S11_rms_error": round(rms(s44[0], m11, m), 4), "S21_rms_error": round(rms(s44[1], m21, m), 4)}
           for n, m in bands.items()}
g50, _ = line(W50, dk, df)
e50 = (g50.imag * C0 / w) ** 2

# --- write -------------------------------------------------------------------
with open(OUT / "line_50ohm_eeff_loss.csv", "w", newline="") as fh:
    c = csv.writer(fh)
    c.writerow(["freq_GHz", "eeff", "eeff_spread", "loss_dB_per_cm", "loss_spread_dB_per_cm"])
    for i in range(len(f)):
        c.writerow([f"{f[i]/1e9:.4f}", f"{eeff50[i]:.5f}", f"{d_e[i]:.5f}", f"{loss50[i]:.5f}", f"{d_l[i]:.5f}"])
with open(OUT / "line_90ohm_step.s2p", "w", newline="\n") as fh:
    fh.write("! 20 mm x 0.880 mm microstrip between two 2.941 mm lines, bare 1.6 mm FR-4\n"
             "! Measured by Ziad Hatab (MIT licence), calibrated with multiline TRL\n"
             "! REFERENCE IMPEDANCE IS THE 2.941 mm LINE ITSELF, NOT EXACTLY 50 OHM.\n"
             "! 'R 50' below is a placeholder. Do not renormalise from it. See ../README.md\n"
             "! Reference planes: the two ends of the 0.880 mm section\n"
             "# GHz S RI R 50\n! freq  S11  S21  S12  S22\n")
    for i in range(len(f)):
        v = [S[i, 0, 0], S[i, 1, 0], S[i, 0, 1], S[i, 1, 1]]
        fh.write(f"{f[i]/1e9:.4f} " + " ".join(f"{x.real:.6f} {x.imag:.6f}" for x in v) + "\n")
meta = {
    "source": {"kit": "https://github.com/ZiadHatab/SMA-PCB-mTRL-kit",
               "commit": "031c6947e991b8d8807231ca0fbf627c27d32279", "licence": "MIT",
               "instrument": "R&S ZVA67", "measured": "2023-06-01"},
    "frequency_GHz": [float(f[0] / 1e9), float(f[-1] / 1e9)], "points": len(f),
    "geometry_mm_from_CAD": {"line_50ohm_width": 2.941, "line_90ohm_width": 0.880, "line_90ohm_length": 20.0,
                    "core_height": 1.55, "copper": 0.035, "solder_mask_over_lines": False},
    "nominal_dk_in_altium_files": {"mTRL.PcbDoc": 4.8, "DUTs.PcbDoc": 4.4},
    "closed_form_baseline": {"model": "Hammerstad-Jensen, Kirschning-Jansen dispersion, Djordjevic-Svensson dielectric",
                    "fitted_on": "50 ohm line only", "dk_1GHz": round(dk, 3), "df_1GHz": round(df, 4),
                    "eeff50_max_error_percent": round(float(100 * np.max(abs(e50 / eeff50 - 1))), 2),
                    "z_2.941mm_ohm_1GHz": round(float(np.interp(1e9, f, z50.real)), 1),
                    "z_0.880mm_ohm_1GHz": round(float(np.interp(1e9, f, z90.real)), 1),
                    "prediction_of_90ohm_line": score, "same_with_dk_4.4_not_fitted": score44},
    "calibration_spread_max": {n: {"eeff": round(float(d_e[m].max()), 4), "S": round(float(d_s[m].max()), 4)} for n, m in bands.items()},
}
(OUT / "reference.json").write_text(json.dumps(meta, indent=2) + "\n")
if __name__ == "__main__":
    print(json.dumps(meta, indent=2))
    np.savez("/tmp/v.npz", f=f, m11=m11, m21=m21, s11=s11, s21=s21, a11=s44[0], e=eeff50, e50=e50, l=loss50, l50=g50.real*DB/100)
