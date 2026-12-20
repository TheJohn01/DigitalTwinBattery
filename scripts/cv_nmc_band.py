"""How wide should the NMC P10-P90 band be? Leave-one-condition-out cross-validation of the
NMC cycling fit (scripts/fit_ageing.py, NMC step), then a check on cells the fit never saw.

ageing.LIFE_LOG_SD["NMC"] used to be the spread of the fit's own residuals (0.353, x1.42):
the model was scored on the same 24 conditions it was fitted to, which makes it look better
than it is on a new condition. Here each condition is left out in turn, the six NMC
parameters are refitted on the rest (same residuals, bounds and start as fit_ageing.py), and
the left-out condition is predicted. The standard deviation of those out-of-sample log
errors (their RMS, as for the in-sample value) is the band's sigma. The same idea as the conformal intervals of the diesel NIR
project (prediction errors measured on data the model did not see).

Check: the share of the 42 LG MJ1 cells (TUM, data/tum_mj1_2024; not used in any fit) whose
measured capacity at the last check-up still at or above 80 % falls inside the band
(nominal 80 %), with the old and the new sigma.

Run:  python scripts/cv_nmc_band.py        (a few minutes)
"""
import numpy as np
import pandas as pd
from scipy.optimize import least_squares

from battery_twin.ageing import NmcRefit, Z90, add_rest, predict_capacity
from battery_twin.constants import DATA_DIR

OLD_SD = 0.353
X0 = [np.log(5e-3), np.log(5e-3), 1.0, 10.0, 0.5, 0.05]
BOUNDS = ([-15, -15, 0.3, 2.0, 0.0, 0.0], [0, 0, 4.0, 50.0, 2.0, 1.0])
ZHU_RATIO = 0.61               # Zhu et al. 2022 NCM: 45 / 35 °C cycles to 80 % (fit_ageing.py)


# --- the NMC step of fit_ageing.py (same test cycle, residuals and weights) ---------------
def test_cycle(soc_low, soc_high, c_charge, c_discharge, rest_min):
    dod = soc_high - soc_low
    t_dis, t_cha = 3600 * dod / c_discharge, 3600 * dod / c_charge
    t_cv = 1800 if soc_high >= 1 else 1
    rest = rest_min * 60 + 1
    t = np.concatenate([np.linspace(0, t_dis, 20), t_dis + rest + np.linspace(0, t_cha, 20),
                        [t_dis + rest + t_cha + t_cv, t_dis + 2 * rest + t_cha + t_cv]])
    soc = np.concatenate([np.linspace(soc_high, soc_low, 20), np.linspace(soc_low, soc_high, 20),
                          [soc_high, soc_high]])
    return t, soc


def efc_to_80(r):
    t, soc = test_cycle(r.soc_low, r.soc_high, r.c_charge, r.c_discharge, r.rest_min)
    q = np.concatenate([[1.0], predict_capacity("NMC", t, soc, np.full(len(t), float(r.temp_c)),
                                                40000)])
    below = np.flatnonzero(q < 0.8)
    if not len(below):
        return 40000.0
    i = below[0]
    return (i - 1 + (q[i - 1] - 0.8) / (q[i - 1] - q[i])) * (r.soc_high - r.soc_low)


ZHU_ROWS = [pd.Series({"soc_low": 0.0, "soc_high": 1.0, "c_charge": 0.5, "c_discharge": 1.0,
                       "rest_min": 15, "temp_c": t}) for t in (35, 45)]


def set_params(x):
    NmcRefit.K_BASE, NmcRefit.K_PL, NmcRefit.N_CH, NmcRefit.T_PL, NmcRefit.B_DOD = (
        np.exp(x[0]), np.exp(x[1]), x[2], x[3], x[4])
    NmcRefit.K_HOT = x[5]


def residuals(x, rows):
    set_params(x)
    log_err = [np.log(min(efc_to_80(r), 40000) / r.efc) for r in rows.itertuples()]
    m35, m45 = (efc_to_80(r) for r in ZHU_ROWS)
    return np.append(log_err, 3 * np.log((m45 / m35) / ZHU_RATIO))


def cross_validate(nmc):
    """Out-of-sample log(model / measured) of each row, its condition left out of the fit."""
    keep = {k: getattr(NmcRefit, k) for k in ("K_BASE", "K_PL", "N_CH", "T_PL", "B_DOD", "K_HOT")}
    groups = nmc.groupby(["temp_c", "soc_low", "soc_high", "c_charge", "c_discharge"]).ngroup()
    out = np.empty(len(nmc))
    try:
        for g in np.unique(groups):
            test = (groups == g).to_numpy()
            fit = least_squares(residuals, X0, bounds=BOUNDS, args=(nmc[~test],))
            set_params(fit.x)
            out[test] = [np.log(min(efc_to_80(r), 40000) / r.efc) for r in nmc[test].itertuples()]
            print(f"  left out condition {g + 1}/{groups.max() + 1}: error {np.exp(out[test]).round(2)}")
    finally:
        for k, v in keep.items():
            setattr(NmcRefit, k, v)
    return out, groups


# --- check on the MJ1 cells (same rebuilt test as scripts/validate_nmc_mj1.py) ------------
def mj1_cover(sd):
    d = pd.read_csv(DATA_DIR / "tum_mj1_2024" / "mj1_rpt.csv")
    inside = []
    for _, g in d.groupby("cell", sort=False):
        lo, hi = g.soc_low_pct.iloc[0] / 100, g.soc_high_pct.iloc[0] / 100
        temp, cc = float(g.temp_c.iloc[0]), float(g.c_charge.iloc[0])
        cycles = np.maximum((g.efc.to_numpy() / (hi - lo)).astype(int), 1)
        q = (g.capacity_mah / g.capacity_mah.iloc[0]).to_numpy()
        j = np.flatnonzero(q >= 0.8)[-1]             # the models are fitted down to 80 %
        dod = hi - lo
        t = np.concatenate([np.linspace(0, 3600 * dod, 20),
                            3600 * dod + 1 + np.linspace(0, 3600 * dod / cc, 20),
                            [3600 * dod * (1 + 1 / cc) + 2]])
        soc = np.concatenate([np.linspace(hi, lo, 20), np.linspace(lo, hi, 20), [hi]])
        t, soc, temps, _ = add_rest(t, soc, np.full(len(t), temp),
                                    cycles[-1] / max(g.days.iloc[-1], 1.0) * 365, temp)
        model = predict_capacity("NMC", t, soc, temps, int(cycles[j] * 3) + 2)
        n, f = np.arange(1, len(model) + 1), np.exp(Z90 * sd)
        low, high = np.interp(cycles[j] * f, n, model), np.interp(cycles[j] / f, n, model)
        inside.append((cc <= 0.5, low <= q[j] <= high))
    a = np.array(inside)
    return a[:, 1].mean(), a[a[:, 0] == 1, 1].mean()


if __name__ == "__main__":
    data = pd.read_csv(DATA_DIR / "published_ageing.csv")
    nmc = data[data.chemistry == "NMC"].reset_index(drop=True)
    print(f"Leave-one-condition-out over {len(nmc)} NMC rows:")
    cv, groups = cross_validate(nmc)
    sd = float(np.sqrt(np.mean(cv ** 2)))       # RMS, as the in-sample value
    print(f"\nsigma of log(model / measured) cycles to 80 %: in-sample {OLD_SD} (x{np.exp(OLD_SD):.2f}), "
          f"cross-validated {sd:.3f} (x{np.exp(sd):.2f})")
    for name, s in (("old", OLD_SD), ("cross-validated", sd)):
        all_cells, rated = mj1_cover(s)
        print(f"MJ1 cells inside the P10-P90 band, {name} sigma: {all_cells:.0%} of 42, "
              f"{rated:.0%} of those charged at 0.5C or slower (nominal 80 %)")
