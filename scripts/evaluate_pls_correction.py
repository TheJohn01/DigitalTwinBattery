"""Can a PLS model learn what the NMC ageing model misses, from the first check-ups of a cell?

The same partial least squares (PLS) regression used for the diesel NIR spectra: many
correlated inputs, few samples, the number of components chosen by 5-fold cross-validation
(the fewest within 5 % of the lowest error). Data: the 42 LG MJ1 cells of the TUM study
(data/tum_mj1_2024), used in no fit; cells with six or more check-ups are kept.

Each method sees a cell's first three check-ups after the initial one and predicts its
capacity at the last check-up:
- persistence: the capacity stays at its last seen value;
- twin: the program's NMC model for that cell's test (as scripts/validate_nmc_mj1.py);
- twin + update: battery_twin.update fitted to the seen check-ups (Section 8.5);
- PLS, data only: test conditions, seen capacities, EFC and days -> last capacity;
- twin + PLS: PLS on the same inputs plus the twin's curve -> the twin's error there.
Scored by leave-one-cell-out: each cell is predicted by a model trained on the others.

This is a study, not a dashboard feature: the PLS learns the MJ1 cells' behaviour, not the
user's cell, so it only applies to cells like them.

Needs scikit-learn (in the dev extra).  Run:  python scripts/evaluate_pls_correction.py
"""
import numpy as np
import pandas as pd
from sklearn.cross_decomposition import PLSRegression
from sklearn.model_selection import KFold, LeaveOneOut, cross_val_predict

from battery_twin.ageing import add_rest, predict_capacity
from battery_twin.constants import DATA_DIR
from battery_twin.update import update_scale, updated_curve

SEEN = 4                       # the initial check-up and the next three
RATED_CHARGE_C = 0.5           # the MJ1's standard charge


def test_cycle(soc_low, soc_high, c_charge, c_discharge=1.0):
    """As scripts/validate_nmc_mj1.py: CC discharge at 1C, CC charge, over the SOC window."""
    dod = soc_high - soc_low
    t_dis, t_cha = 3600 * dod / c_discharge, 3600 * dod / c_charge
    t = np.concatenate([np.linspace(0, t_dis, 20), t_dis + 1 + np.linspace(0, t_cha, 20),
                        [t_dis + t_cha + 2]])
    soc = np.concatenate([np.linspace(soc_high, soc_low, 20), np.linspace(soc_low, soc_high, 20),
                          [soc_high]])
    return t, soc


def cells():
    rows = []
    for cell, g in pd.read_csv(DATA_DIR / "tum_mj1_2024" / "mj1_rpt.csv").groupby("cell", sort=False):
        if len(g) < SEEN + 2:
            continue
        lo, hi = g.soc_low_pct.iloc[0] / 100, g.soc_high_pct.iloc[0] / 100
        temp, cc = float(g.temp_c.iloc[0]), float(g.c_charge.iloc[0])
        cycles = np.maximum((g.efc.to_numpy() / (hi - lo)).astype(int), 1)
        t, soc = test_cycle(lo, hi, cc)
        t, soc, temps, _ = add_rest(t, soc, np.full(len(t), temp),
                                    cycles[-1] / max(g.days.iloc[-1], 1.0) * 365, temp)
        model = predict_capacity("NMC", t, soc, temps, int(cycles[-1]) + 1)
        q = (g.capacity_mah / g.capacity_mah.iloc[0]).to_numpy()
        twin_seen = model[cycles[1:SEEN] - 1]
        k = update_scale(cycles[:SEEN], q[:SEEN], model, noise=0.02)
        rows.append({"cell": cell, "c_charge": cc, "measured": q[-1], "twin": model[-1],
                     "update": updated_curve(model, k)[-1], "persistence": q[SEEN - 1],
                     "x": [temp, hi - lo, cc, *q[1:SEEN], *g.efc.iloc[1:SEEN], g.efc.iloc[-1],
                           g.days.iloc[-1], model[-1], *(q[1:SEEN] - twin_seen)]})
    return pd.DataFrame(rows)


def n_components(X, y):
    """Fewest PLS components with a 5-fold CV error within 5 % of the lowest."""
    cv = KFold(5, shuffle=True, random_state=42)
    err = np.array([np.sqrt(np.mean((cross_val_predict(PLSRegression(k), X, y, cv=cv).ravel()
                                     - y) ** 2))
                    for k in range(1, min(8, X.shape[1], len(y) - 6) + 1)])
    return int(np.argmax(err <= 1.05 * err.min())) + 1


def leave_one_out(X, y):
    out = np.empty(len(y))
    for train, test in LeaveOneOut().split(X):
        k = n_components(X[train], y[train])
        out[test] = PLSRegression(k).fit(X[train], y[train]).predict(X[test]).ravel()
    return out


if __name__ == "__main__":
    d = cells()
    X, y, twin = np.array(d.x.tolist()), d.measured.to_numpy(), d.twin.to_numpy()
    d["PLS, data only"] = leave_one_out(X, y)
    d["twin + PLS"] = twin + leave_one_out(X, y - twin)
    methods = ["persistence", "twin", "update", "PLS, data only", "twin + PLS"]
    rated = d.c_charge <= RATED_CHARGE_C
    rms = lambda col, m: 100 * float(np.sqrt(np.mean((d[col][m] - y[m]) ** 2)))
    print(f"{len(d)} MJ1 cells with {SEEN + 2}+ check-ups; first {SEEN - 1} after the initial seen; "
          "RMS error of the capacity at the last check-up [%-points]")
    print(pd.DataFrame({"all cells": [rms(m, slice(None)) for m in methods],
                        f"charge <= {RATED_CHARGE_C}C ({rated.sum()})": [rms(m, rated) for m in methods],
                        f"faster charge ({(~rated).sum()})": [rms(m, ~rated) for m in methods]},
                       index=methods).round(2).to_string())
