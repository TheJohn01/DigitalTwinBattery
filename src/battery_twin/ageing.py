"""Empirical capacity-fade models, each fitted to peer-reviewed ageing data.

The physics model (chemistry.py) simulates a few cycles in full. This module takes
the operating conditions of those cycles (state of charge over time, cell
temperature) and predicts capacity fade over thousands of cycles with an empirical
model fitted to measured data for a commercial cell of the same chemistry.

Sources (see also README.md):
- NMC  : calendar term from NREL BLAST-Lite, LG M50 21700 (Truong Bui et al., IEEE 2021);
         cycling term with lithium plating refitted to LG HG2 data (NmcRefit below).
- LFP  : NREL BLAST-Lite, Sony-Murata 3 Ah 18650 (Naumann et al. 2018, 2020;
         model identification Gasper et al., J. Electrochem. Soc. 2022), with the
         cycling term rescaled and given a fast-charging factor (LfpAdjusted below).
- NCA  : Panasonic NCR18650B. Calendar term from NREL BLAST-Lite (Keil et al. 2016);
         cycling term refitted to Preger et al. 2020 (NcaRefit below).
- Na-ion: calendar loss by state of charge plus a linear cycling loss, fitted to TUM's tests
         of the Mushang NA18650-1250 (scripts/fit_sodium.py); see SodiumIon below.

The refitted numbers come from scripts/fit_ageing.py, which fits them to the published
values in data/published_ageing.csv (read from the papers' figures and text) and writes
them to ageing_fit.json. They are read from data/ageing_fit.json, as the physics
calibration is read from data/calibration.json, so nothing is copied by hand.
"""
import json
import re
from contextlib import contextmanager
from functools import lru_cache

import numpy as np
import pandas as pd

from ._vendor.blast_lite import (Lfp_Gr_SonyMurata3Ah_Battery, Nca_Gr_Panasonic3Ah_Battery,
                                 Nmc811_GrSi_LGM50_5Ah_Battery)
from .constants import DATA_DIR, PRECONDITION_C

with open(DATA_DIR / "ageing_fit.json") as _f:
    FIT = json.load(_f)

MIN_SOH = 50.0              # the ageing data do not go below this capacity [%]

# Life error of each ageing model: standard deviation of log(model / measured cycles to 80 %).
# NMC: out of sample, each of its 24 published conditions predicted by a fit without it
# (scripts/cv_nmc_band.py: x2.08; the in-sample error was x1.42, and the 42 MJ1 cells, used in
# no fit, fall inside the old band only 29 % of the time, 57 % with this one). The other
# three: over the data they were fitted to. LFP:
# 82 Severson cells of the fast-charge fit (x1.27). NCA: Preger's 9 lives of the Panasonic
# cell at its own level (x1.17; its 50E level rests on two cells). Sodium-ion: the spread of
# the four full-depth Mushang cells around their median (80 % after 532-1,361 cycles, x1.60).
# Recomputed from the published rows with the fit scripts' test cycles.
LIFE_LOG_SD = {"NMC": 0.731, "LFP": float(np.log(1.27)), "NCA": 0.157, "Na-ion": 0.468}
Z90 = 1.2816                # standard normal quantile of 90 %


class NcaRefit(Nca_Gr_Panasonic3Ah_Battery):
    """Panasonic NCR18650B: BLAST-Lite calendar term + cycling term refitted to Preger 2020.

    BLAST-Lite's own cycling term for this cell predicts about 5,000 equivalent full cycles
    (EFC) to 80 % at 0-100 %, 25 °C, 1C, where Preger et al. measured about 430 on the same
    cell. Its temperature and C-rate constants are so small that they have no effect. The
    cycling loss is therefore refitted to Preger's data:

        cycling loss = A * dod**B_DOD * c_dis**(-C_RATE) * EFC**P

    dod is the depth of discharge (0-1) and c_dis the mean discharge C-rate, clipped to the
    tested 0.5-2C. Preger found no clear temperature effect on cycling between 15 and 35 °C,
    so the cycling term has none; temperature still acts through the calendar term. Faster discharge giving slower fade
    is what Preger measured at all three temperatures (cause unclear).

    LEVEL_50E puts the cycling loss at the level of the Samsung INR21700-50E, the cell of the
    NCA physics model: two of its cells cycled 0-100 % with a CC-CV charge at 0.5C and a 1C
    discharge for about 530 equivalent full cycles (REBELION, data/rebelion2024). The
    Panasonic cell sets how the loss depends on depth; the 50E sets how large it is.

    The 50E's own rate effects (Huang et al. 2026, 0.5 or 1C charge, 1 or 2C discharge, 0, 23
    and 40 °C; data/huang2026) replace Preger's discharge term:
    - charging faster than its standard 0.5C multiplies the cycling loss by
      1 + K_CH * (c_ch - 0.5) * exp(-(T_ch - 25) / T_CH): about 2x at 1C and 23 °C, almost
      nothing at 40 °C (warmer cells plate less lithium);
    - a 2C discharge did not slow the fade (it was faster at 23 °C; Zhu et al. 2022 found no
      effect of 1-4C discharge on NCM/NCA cells), so DIS_RATE, the discharge exponent used,
      is 0 for the 50E; scripts/fit_ageing.py sets it to C_RATE for Preger's Panasonic rows.
    At 0 °C the 50E lost 15-28 % in 30-50 cycles at any rate; the model is far from that, and
    it is outside the tested 15-35 °C (a warning).
    """
    # Fitted by scripts/fit_ageing.py to 18 points (RMS error 2.0 %-points of capacity)
    A, B_DOD, C_RATE, P = (FIT["NCA"][k] for k in ("A", "B_DOD", "C_RATE", "P"))
    LEVEL_50E = FIT["NCA"]["LEVEL_50E"]
    K_CH, T_CH = FIT["NCA"]["K_CH"], FIT["NCA"]["T_CH"]
    DIS_RATE = 0.0

    def __init__(self):
        super().__init__()
        self.experimental_range = {"cycling_temperature": [15, 35], "dod": [0.2, 1.0],
                                   "soc": [0, 1], "max_rate_charge": 1.0,
                                   "max_rate_discharge": 2}


class NmcRefit(Nmc811_GrSi_LGM50_5Ah_Battery):
    """NMC: BLAST-Lite LG M50 calendar term + a cycling term refitted to measured data.

        cycling loss = dod**B_DOD * (K_BASE + K_PL * c_ch**N_CH * exp(-(T_ch - 25) / T_PL)) * EFC**P

    The second term grows with the charge rate c_ch (charge-weighted mean) and with colder
    cell temperature while charging, T_ch; Luh & Blank attribute this fast loss to lithium
    plating. The fit uses the LG HG2 (NMC, graphite +
    SiO) data of Luh & Blank 2024 (charge 1/3, 1 and 5/3C at 0, 10, 25 and 40 °C), Preger
    et al. 2020 and Wittman et al. 2023 (same cell), and Ohneseit et al. 2025 (NMC811 + Si
    21700). Discharge rate has no clear effect in these data (Preger: 0.5-3C; Luh & Blank:
    1/3 and 1C; Ohneseit: 1 and 2C), so it is not in the model. BLAST-Lite's own LG M50
    cycling term is not used: it aged faster when warmer and gave about 10x the life at
    3C discharge as at 1C.
    """
    # Fitted by scripts/fit_ageing.py to 24 points (typical error x1.42 in cycles to 80 %).
    # P is fixed at BLAST-Lite's LG M50 value (see the fit script).
    K_BASE, K_PL, N_CH, T_PL, P, B_DOD = (FIT["NMC"][k] for k in
                                          ("K_BASE", "K_PL", "N_CH", "T_PL", "P", "B_DOD"))
    K_HOT, T_HOT = FIT["NMC"]["K_HOT"], 35.0

    def __init__(self):
        super().__init__()
        # dod from 10 %: checked on the TUM LG MJ1 cells (scripts/validate_nmc_mj1.py); 45 °C: Zhu 2022
        self.experimental_range = {"cycling_temperature": [0, 45], "dod": [0.1, 1.0],
                                   "soc": [0, 1], "max_rate_charge": 1.67,
                                   "max_rate_discharge": 3}


class LfpAdjusted(Lfp_Gr_SonyMurata3Ah_Battery):
    """Sony-Murata 3 Ah LFP (BLAST-Lite) with the cycling term multiplied by
    SCALE * max(1, c_ch / C_TH)**M_CH.

    The Sony-Murata cell is an unusually durable high-power cell: the BLAST-Lite model gives
    about 8,000 cycles to 80 % for full cycles at 20 °C and 1C. Ohneseit et al. 2025
    measured about 1,450-1,900 for a commercial 21700 LFP cell under that test (same lab,
    protocol and cell format as the NMC data), so SCALE is fitted to about 1,600.

    Fast charging: Severson et al. 2019 charged A123 LFP cells (30 °C) at 3.6-8C; life fell
    steeply with charge rate. Preger et al. 2020 cycled the same A123 cell with 0.5C
    charging. Together they set C_TH, the charge rate above which life starts to fall, and
    M_CH, how fast it falls. No data exist between 0.5 and 3.6C for this cell, and none
    for fast charging below 30 °C.
    """
    SCALE, C_TH, M_CH = FIT["LFP"]["SCALE"], FIT["LFP"]["C_TH"], FIT["LFP"]["M_CH"]
    KNEE = FIT["LFP"]["KNEE"]
    # Heat: extra cycling wear per kelvin above T_HOT while charging, fitted to Offenburg's
    # 200 Ah LFP cells cycled at 36.5 and 52 °C (data/yagci2025; fit_ageing.py LFP step 3).
    # T_HOT = 40 °C: the top of the Sony-Murata data, and a 280 Ah LFP cell cycled at 39.6 °C
    # (Gray & Vagg 2026) wore no faster than the model without the term.
    K_HOT, T_HOT = FIT["LFP"]["K_HOT"], 40.0

    def __init__(self):
        super().__init__()
        # 50 °C: the heat term is fitted to cells cycled at up to 52 °C (Offenburg)
        self.experimental_range = dict(self.experimental_range, max_rate_charge=6,
                                       cycling_temperature=[20, 50])


@contextmanager
def lfp_level(level=1.0, **attrs):
    """Inside the with block, LfpAdjusted's cycling term is multiplied by level (another LFP
    cell's level, e.g. severson.A123_LEVEL) and attrs are set (e.g. K_HOT=0); restored after."""
    old = {k: getattr(LfpAdjusted, k) for k in ("SCALE", *attrs)}
    try:
        LfpAdjusted.SCALE = old["SCALE"] * level
        for k, v in attrs.items():
            setattr(LfpAdjusted, k, v)
        yield
    finally:
        for k, v in old.items():
            setattr(LfpAdjusted, k, v)


# LFP knee: the cycling loss is bent so that it is unchanged at KNEE_LOSS (where cycle life
# is measured), smaller before it and larger after it. KNEE is fitted to the curve shapes of
# Severson's fast-charged cells; it applies in proportion to the fast-charge share of the
# wear (1 - 1/F, F the fast-charge factor), because slowly cycled LFP measured so far
# (Gray & Vagg 2026, 700 cycles; 21 home storage systems) fades steadily, with no knee.
KNEE_LOSS = 0.2


class SodiumIon:
    """Calendar loss plus a linear cycling loss per equivalent full cycle (EFC), fitted by
    scripts/fit_sodium.py to TUM's tests of the cell of the physics model (Mushang
    NA18650-1250, layered oxide / hard carbon; data/bahrke2026, data/rehm2026; 25 °C).

    - Calendar: K_CAL(SOC) * sqrt(years), K_CAL the median of three cells stored at each of
      10-90 % SOC for 1.5 years (1.0 % per sqrt(year) at 10-30 % SOC, 5-6.6 % at 50-90 %),
      time-weighted over the cycle's SOC. Cells stored at 45 °C aged no faster, so there is
      no temperature term (Klick et al., Batteries & Supercaps 2025, also saw similar fade at
      25 and 40 °C).
    - Cycling, full depth: four cells cycled 0-100 % at 1C reached 80 % after 1,325-1,361
      (two) and 532-543 EFC (two); their loss minus the calendar part is linear in EFC, median
      0.0175 % per EFC (FADE_PER_EFC; fastest cell 0.034 %, FADE_PER_EFC_WORST). Other makers'
      cells faded faster: Liu et al. (2026) 0.05 % per cycle (80 % after 400-450 cycles),
      Sandia's cells from the same maker 20 % in about 350 cycles at 0.5C.
    - Depth of discharge: at 60 % depth (20-80 %, Rehm et al. 2026) the cycling part is 0.068
      of the full-depth rate (median of four cells; worst 0.46). The 20 % windows at every
      SOC lost only their calendar loss. The fade per EFC is multiplied by dod_factor: 1 for
      full cycles, PARTIAL_FACTOR at 60 % depth and below, geometric in between.
    Early commercial sodium-ion cells vary a lot between manufacturers and batches, so the
    cycling rate is a user input in the dashboard.
    """
    FADE_PER_EFC = 0.000175       # Mushang, full depth, 1C: median of four cells
    FADE_PER_EFC_WORST = 0.000339  # the fastest of those four
    FADE_PER_EFC_BEST = 0.0001    # best commercial sodium-ion cells measured
    PARTIAL_DOD, PARTIAL_FACTOR = 0.6, 0.068    # 20-80 %: median cycling part / FADE_PER_EFC
    PARTIAL_FACTOR_WORST = 0.459                 # the fastest-fading of the four
    K_CAL_SOC = (0.1, 0.3, 0.5, 0.7, 0.9)
    K_CAL = (0.0103, 0.0122, 0.0508, 0.0658, 0.0634)   # loss per sqrt(year), 25 °C

    @classmethod
    def calendar_k(cls, t_secs, soc):
        """K_CAL averaged over the cycle's time (a rest counts at its own SOC)."""
        k = np.interp(soc, cls.K_CAL_SOC, cls.K_CAL)
        return float(np.trapezoid(k, t_secs) / t_secs[-1])

    @classmethod
    def dod_factor(cls, dod, partial=None):
        """Fade per EFC at this depth of discharge relative to full cycles; partial is the
        factor at 60 % depth (default PARTIAL_FACTOR).
        shortcut: held at the 60 % value below 60 % (no data); measure shallower cycles to extend."""
        x = np.clip((1.0 - dod) / (1.0 - cls.PARTIAL_DOD), 0.0, 1.0)
        return float((cls.PARTIAL_FACTOR if partial is None else partial) ** x)

    experimental_range = {"cycling_temperature": [25, 40], "dod": [0.2, 1.0],
                          "max_rate_charge": 1.0, "max_rate_discharge": 1.0,
                          "max_cycles": 2800}


AGEING_MODELS = {
    "NMC": NmcRefit,
    "LFP": LfpAdjusted,
    "NCA": NcaRefit,
    "Na-ion": SodiumIon,
}


SECONDS_PER_YEAR = 365 * 86400


def add_rest(t_secs, soc, temp_c, cycles_per_year, rest_temp_c):
    """Stretch one cycle so that it lasts as long as it does in real use.

    A battery cycled once a day spends the rest of the day idle, and it keeps ageing
    while idle (calendar ageing). Without this rest the ageing models would assume the
    cycles run back to back and under-count the calendar time. The rest is at the
    final state of charge, with the cell at the ambient temperature.

    Returns (t, soc, temp, cycles_per_year actually possible): if the cycle itself is
    longer than the requested period, no rest is added and the cycles run back to back.
    """
    t = np.asarray(t_secs, dtype=float) - float(np.asarray(t_secs)[0])
    soc = np.asarray(soc, dtype=float)
    temp = np.asarray(temp_c, dtype=float)
    period = SECONDS_PER_YEAR / float(cycles_per_year)
    if period <= t[-1] + 60:
        return t, soc, temp, SECONDS_PER_YEAR / t[-1]
    # one point a minute after the cycle (cell back at ambient), one at the end of the period
    t = np.append(t, [t[-1] + 60, period])
    soc = np.append(soc, [soc[-1], soc[-1]])
    temp = np.append(temp, [rest_temp_c, rest_temp_c])
    return t, soc, temp, float(cycles_per_year)


def _sigmoid(x, y_inf, k, p):
    with np.errstate(over="ignore"):       # exp overflows to inf for large x: limit is y_inf
        return 2 * y_inf * (0.5 - 1 / (1 + np.exp((k * x) ** p)))


def cycles_to(q, level):
    """First cycle (1-based) whose capacity fraction q is below level; inf if never.
    NaN (below the ageing data) counts as below. The one definition used everywhere."""
    below = np.flatnonzero(~(np.asarray(q, dtype=float) >= level))
    return float(below[0] + 1) if len(below) else float("inf")


USED_HORIZON = 10      # a used battery's curve is searched over this many times the horizon
USED_CAR_YEARS = 200   # and a used car's over this many extra years


def from_soh(q, start_soh, n):
    """n points of curve q from the first one at or below start_soh: a battery bought used
    with that capacity goes on the way the model's battery does once it has lost as much
    (the loss is matched, as in second_life_curve). NaN past the end of q. Raises ValueError
    if q never falls that low."""
    q = np.asarray(q, dtype=float)
    if start_soh >= 1.0:
        return q[:n]
    reach = np.flatnonzero(q <= start_soh)
    if not reach.size:
        raise ValueError(f"This battery never falls to {100 * start_soh:.0f} % in the model "
                         f"({len(q):,} cycles or days), so it cannot start there.")
    out = q[reach[0]:reach[0] + n]
    return np.concatenate([out, np.full(n - len(out), np.nan)])


def predict_from(chemistry, t_secs, soc, temp_c, n_cycles, start_soh=1.0, **kwargs):
    """predict_capacity for a battery that starts at start_soh (1 = new; see from_soh)."""
    horizon = n_cycles if start_soh >= 1.0 else USED_HORIZON * n_cycles
    return from_soh(predict_capacity(chemistry, t_secs, soc, temp_c, horizon, **kwargs),
                    start_soh, n_cycles)


def predict_path(chemistry, cycle_at, n_cycles, step=0.05, **kwargs):
    """predict_capacity with the repeating cycle updated as the cell ages (path dependence,
    Karger et al. 2022): every `step` of capacity lost, cycle_at(soh) gives the cycle of the
    aged cell (t_secs, soc, temp_c), and the calendar and cycling losses each go on from where
    they are along that cycle's own loss curve (matched as in second_life_curve). Below
    MIN_SOH the last cycle is kept. kwargs go to predict_capacity.
    shortcut: a loss that the new cycle's curve never reaches within 2 x n_cycles is held."""
    done, q, soh = np.zeros(2), [], 1.0
    while len(q) < n_cycles:
        parts = np.array(predict_capacity(chemistry, *cycle_at(soh), 2 * n_cycles, parts=True,
                                          **kwargs))
        # 1e-12: the loss reached is a sum of differences; rounding must not skip a cycle
        start = [int(np.searchsorted(np.r_[0.0, p], d - 1e-12)) for p, d in zip(parts, done)]
        m = 2 * n_cycles - max(start)
        grow = np.array([np.r_[0.0, p][s + 1:s + 1 + m] - np.r_[0.0, p][s]
                         for p, s in zip(parts, start)])
        loss = done.sum() + grow.sum(axis=0)
        below = np.flatnonzero(1 - loss <= soh - step)
        last = soh - step < MIN_SOH / 100 or not below.size
        k = min(len(loss) - 1 if last else below[0], n_cycles - len(q) - 1)
        q.extend(1 - loss[:k + 1])
        done, soh = done + grow[:, k], 1 - (done + grow[:, k]).sum()
        if last and len(q) < n_cycles:                       # held to the horizon
            q.extend([q[-1]] * (n_cycles - len(q)))
    return np.clip(np.array(q[:n_cycles]), 0.0, 1.0)


def cycles_to_80(q, start_soh=1.0):
    """Cycles until the capacity first falls below 80 %; NaN for a battery bought used at or
    below 80 %, which has no such cycle."""
    return np.nan if start_soh <= 0.8 else cycles_to(q, 0.8)


def life_quantiles(q, chemistry):
    """P10 and P90 curves (shorter and longer life) around the model curve q, capacity after
    cycles 1, 2, ...: the cycle axis is stretched by the chemistry's life error (LIFE_LOG_SD,
    log-normal), so the cycles to any capacity move by exp(-/+ 1.28 sd). NaN past the curve.
    shortcut: the whole path is stretched alike (calendar and cycling); upgrade with a Bayesian
    calibration of each term when per-cell data allow it."""
    q = np.asarray(q, dtype=float)
    n = np.arange(1, len(q) + 1)
    f = np.exp(Z90 * LIFE_LOG_SD[chemistry])
    return np.interp(n * f, n, q, right=np.nan), np.interp(n / f, n, q)


def cut_at_data_end(q):
    """Capacity fractions below MIN_SOH become NaN: the ageing data end there."""
    q = np.asarray(q, dtype=float)
    return np.where(q >= MIN_SOH / 100, q, np.nan)


def depth_and_discharge_rate(t_secs, soc):
    """Depth of discharge (0-1) and mean discharge C-rate of one cycle."""
    t_secs = np.asarray(t_secs, dtype=float)
    soc = np.asarray(soc, dtype=float)
    dod = float(soc.max() - soc.min())
    d_soc = np.diff(soc)
    d_hours = np.diff(t_secs) / 3600
    falling = d_soc < 0
    if not falling.any():
        return dod, 0.0
    return dod, float(-d_soc[falling].sum() / d_hours[falling].sum())


def charge_conditions(t_secs, soc, temp_c):
    """Mean charge C-rate (weighted by charge, so a CV tail counts little) and mean cell
    temperature while charging."""
    t_secs = np.asarray(t_secs, dtype=float)
    soc = np.asarray(soc, dtype=float)
    temp_c = np.asarray(temp_c, dtype=float)
    d_soc = np.diff(soc)
    d_hours = np.diff(t_secs) / 3600
    rising = (d_soc > 0) & (d_hours > 0)
    if not rising.any():
        return 0.0, float(temp_c.mean())
    rate = d_soc[rising] / d_hours[rising]
    c_ch = float(np.sum(rate * d_soc[rising]) / np.sum(d_soc[rising]))
    t_mid = (temp_c[:-1] + temp_c[1:]) / 2
    t_ch = float(np.sum(t_mid[rising] * d_hours[rising]) / np.sum(d_hours[rising]))
    return c_ch, t_ch


def predict_capacity(chemistry, t_secs, soc, temp_c, n_cycles,
                     na_fade_per_efc=SodiumIon.FADE_PER_EFC, parts=False, na_partial=None):
    """Relative capacity (1 = new) at the end of cycles 1..n_cycles.

    t_secs, soc, temp_c describe ONE representative cycle (from the physics model),
    which is assumed to repeat. The BLAST-Lite models compute their degradation rates
    from this cycle; because the rates are then constant, their capacity-loss
    trajectories have the closed forms used below (exact, and independent of step size).
    na_fade_per_efc is only used for sodium-ion (fraction lost per equivalent full cycle), and
    na_partial (its factor at 60 % depth, default SodiumIon.PARTIAL_FACTOR).
    parts=True returns the two capacity losses instead: (calendar, cycling).
    """
    t_secs = np.asarray(t_secs, dtype=float) - float(np.asarray(t_secs)[0])
    soc = np.clip(np.asarray(soc, dtype=float), 0.0, 1.0)
    temp_c = np.asarray(temp_c, dtype=float)

    n = np.arange(1, int(n_cycles) + 1)
    efc_per_cycle = np.sum(np.abs(np.diff(soc))) / 2
    days_per_cycle = t_secs[-1] / 86400
    efc, t_days = n * efc_per_cycle, n * days_per_cycle

    if chemistry == "Na-ion":
        dod = float(soc.max() - soc.min())
        cyc = float(na_fade_per_efc) * SodiumIon.dod_factor(dod, na_partial) * efc
        cal = SodiumIon.calendar_k(t_secs, soc) * np.sqrt(t_days / 365)
        return (cal, cyc) if parts else np.clip(1 - cal - cyc, 0.0, 1.0)

    model = AGEING_MODELS[chemistry]()
    model.update_battery_state(t_secs, soc, temp_c)      # computes the degradation rates
    r = {k: float(v[-1]) for k, v in model.rates.items()}
    p = model._params_life

    dod, c_dis = depth_and_discharge_rate(t_secs, soc)
    c_ch, t_ch = charge_conditions(t_secs, soc, temp_c)

    if chemistry == "NMC":       # calendar (BLAST-Lite LG M50) + refitted cycling with plating
        c = NmcRefit
        plating = c.K_PL * c_ch ** c.N_CH * np.exp(-(t_ch - 25.0) / c.T_PL)
        hot = 1 + c.K_HOT * max(t_ch - c.T_HOT, 0.0)      # side reactions in the heat
        k_cyc = dod ** c.B_DOD * (c.K_BASE * hot + plating) if dod > 0 else 0.0
        cal, cyc = r["k_cal"] * (t_days / 1e4) ** p["p_cal"], k_cyc * efc ** c.P
    elif chemistry == "NCA":     # Panasonic NCR18650B: calendar (BLAST-Lite) + refitted cycling
        c = NcaRefit
        fast = 1 + c.K_CH * max(c_ch - 0.5, 0.0) * np.exp(-(t_ch - 25.0) / c.T_CH)
        k_cyc = (c.LEVEL_50E * fast * c.A * dod ** c.B_DOD
                 * np.clip(c_dis, 0.5, 2.0) ** (-c.DIS_RATE) if dod > 0 else 0.0)
        cal, cyc = r["k_cal"] * t_days ** p["qcal_p"], k_cyc * efc ** c.P
    else:                        # LFP Sony-Murata: sigmoid in time, power law in throughput
        cal = _sigmoid(t_days, r["q1"], p["q2"], r["q3"])
        fast = max(1.0, c_ch / LfpAdjusted.C_TH) ** LfpAdjusted.M_CH
        hot = 1 + LfpAdjusted.K_HOT * max(t_ch - LfpAdjusted.T_HOT, 0.0)
        cyc = LfpAdjusted.SCALE * fast * hot * (r["q5"] * efc) ** p["q6"]
        knee = 1 + (LfpAdjusted.KNEE - 1) * (1 - 1 / fast)
        cyc = KNEE_LOSS * (cyc / KNEE_LOSS) ** knee
        if efc_per_cycle / days_per_cycle > 3:          # break-in, only for > 3 cycles/day
            cyc = cyc + _sigmoid(efc, r["q7"], p["q8"], p["q9"])
    return (cal, cyc) if parts else np.clip(1.0 - cal - cyc, 0.0, 1.0)


# Daily charge limit in a car: 80 % is the usual everyday setting for nickel cells (NMC,
# NCA); LFP cars are charged to 100 % (Tesla advises it for its LFP cars, also so the BMS can
# find the SOC on LFP's flat voltage curve).
EV_TOP_SOC = {"LFP": 1.0}
EV_TOP_SOC_DEFAULT = 0.8

# Euro 7 minimum battery durability for cars (Regulation (EU) 2024/1257):
# (capacity fraction, years, km), whichever of years and km comes first
EURO7_DURABILITY = [(0.80, 5, 100_000), (0.72, 8, 160_000)]

# Automotive NMC cells age more slowly than the laboratory cells behind the model. (calendar,
# cycling) factors fitted by scripts/fit_field_ageing.py to six Smart e.d. cars (NMC, Rücker
# et al. 2024; RMSE 1.5 points); the same factors match the ID.3 cell's highway lab test with
# fast charging (Schreiber et al. 2025), so they belong to the cell, and they are also used in
# the second life of a car battery (second_life_curve). A new storage system keeps the
# laboratory model (it agrees with home storage field data, Figgener et al. 2024). No field
# factors for LFP (the laboratory model matches a Tesla Model 3) or NCA (no data).
EV_FIELD_SCALE = {"NMC": (0.54, 0.21)}

# Mean C-rate of a DC fast charge from 20 to 80 % in 28-34 minutes (VW ID.3 at 100-120 kW,
# Schreiber et al. 2025)
DC_FAST_C = 1.2
FAST_DOD = 0.6            # a DC fast charge: 20 % to 80 %


def ev_daily_profile(km_per_day, pack_kwh, kwh_per_km, charge_c, ambient_c, top_soc=0.8):
    """One day in the car: a one-hour drive from top_soc, a charge at charge_c back to it,
    parked the rest of the day. Cell temperature = ambient.
    shortcut: no physics run and no fast/slow charging mix; upgrade when a vehicle duty
    cycle is simulated with PyBaMM."""
    dod = min(km_per_day * kwh_per_km / pack_kwh, top_soc)
    t_drive, t_charge = 3600.0, 3600.0 * dod / charge_c
    t = np.array([0.0, t_drive, t_drive + 60, t_drive + 60 + t_charge, 86400.0])
    soc = np.array([top_soc, top_soc - dod, top_soc - dod, top_soc, top_soc])
    return t, soc, np.full(len(t), float(ambient_c))


def ev_first_life(chemistry, years, km_per_day, pack_kwh, kwh_per_km, charge_c, ambient_c,
                  fast_share=0.0, na_fade_per_efc=SodiumIon.FADE_PER_EFC, na_partial=None,
                  start_soh=1.0, field=True):
    """Capacity fraction after each day in the car, the Euro 7 checks
    [(required, at day, model capacity there, its P10, its P90)] (see euro7_verdict), and the
    (calendar, cycling) losses at the end.
    fast_share: fraction of the charges done by DC fast charging at DC_FAST_C.
    na_fade_per_efc: sodium-ion loss per equivalent full cycle (as in predict_capacity).
    A DC fast charge is a trip from 80 % down to 20 % and a charge back to 80 % at DC_FAST_C,
    with the pack pre-conditioned to PRECONDITION_C while charging (as cars do before a DC fast
    charge); it moves the same charge per day as a normal day, so it comes every
    FAST_DOD / dod days.
    shortcut: the cycling losses of normal and fast days are mixed by their share of the
    charge moved (exact for the models' power laws at equal throughput); calendar ageing is
    the normal day's. Upgrade with a simulated trip if the trip's own heat matters.
    start_soh < 1: a car bought used with that capacity (from_soh); the Euro 7 checks stay those
    of the car from new. field=False: the laboratory model for every chemistry (no
    EV_FIELD_SCALE), for a like-for-like comparison."""
    top = EV_TOP_SOC.get(chemistry, EV_TOP_SOC_DEFAULT)
    t, soc, temp = ev_daily_profile(km_per_day, pack_kwh, kwh_per_km, charge_c, ambient_c, top)
    in_car = int(round(365 * years))
    days = in_car if start_soh >= 1.0 else in_car + 365 * USED_CAR_YEARS
    days = int(np.ceil(days * np.exp(Z90 * LIFE_LOG_SD[chemistry]))) + 1   # room for the P10
    cal, cyc = predict_capacity(chemistry, t, soc, temp, days, na_fade_per_efc, parts=True,
                                na_partial=na_partial)
    if fast_share > 0:
        dod = soc[0] - soc.min()
        period = 86400.0 * FAST_DOD / dod                  # same charge moved per day
        # the trip is driven at the daily drive's power
        t_dis, t_cha = 3600.0 * FAST_DOD / dod, 3600.0 * FAST_DOD / DC_FAST_C
        tf = np.array([0.0, t_dis, t_dis + 60, t_dis + 60 + t_cha, period])
        socf = np.array([0.8, 0.8 - FAST_DOD, 0.8 - FAST_DOD, 0.8, 0.8])
        tempf = np.array([ambient_c, ambient_c, max(ambient_c, PRECONDITION_C),
                          max(ambient_c, PRECONDITION_C), ambient_c], dtype=float)
        n_fast = int(np.ceil(days * dod / FAST_DOD)) + 1
        cyc_f = predict_capacity(chemistry, tf, socf, tempf, n_fast, na_fade_per_efc,
                                 parts=True, na_partial=na_partial)[1]
        efc = dod * np.arange(1, days + 1)                 # the normal days' throughput
        cyc_fast = np.interp(efc, FAST_DOD * np.arange(1, n_fast + 1), cyc_f)
        cyc = (1 - fast_share) * cyc + fast_share * cyc_fast
    a, b = EV_FIELD_SCALE.get(chemistry, (1.0, 1.0)) if field else (1.0, 1.0)
    cal, cyc = a * cal, b * cyc
    q = np.clip(1.0 - cal - cyc, 0.0, 1.0)
    checks = []
    f = np.exp(Z90 * LIFE_LOG_SD[chemistry])           # P10-P90 as in life_quantiles
    n = np.arange(1, len(q) + 1)
    for required, limit_years, limit_km in EURO7_DURABILITY:
        day = int(min(365 * limit_years, limit_km / max(km_per_day, 1e-9)))
        if day <= in_car:
            got = (float(q[day - 1]), float(np.interp(day * f, n, q)), float(np.interp(day / f, n, q)))
        else:
            got = (np.nan, np.nan, np.nan)
        checks.append((required, day, *got))
    start = 0 if start_soh >= 1.0 else int(np.argmax(q <= start_soh))
    end = min(start + in_car, len(q)) - 1
    return from_soh(q, start_soh, in_car), checks, (float(cal[end]), float(cyc[end]))


def euro7_verdict(checks):
    """'met' if even the P10 (shorter-life) curve meets every Euro 7 check in the car, 'not met'
    if the P90 curve misses one, else 'uncertain' (the band crosses a limit). Checks beyond the
    years in the car (NaN) are skipped. Same idea as a pass/uncertain/fail call with a
    prediction interval."""
    inside = [c for c in checks if not np.isnan(c[2])]
    if all(low >= need for need, _, _, low, _ in inside):
        return "met"
    if any(high < need for need, _, _, _, high in inside):
        return "not met"
    return "uncertain"


def second_life_curve(chemistry, t_secs, soc, temp_c, n_cycles, car_parts,
                      na_fade_per_efc=SodiumIon.FADE_PER_EFC, field=True):
    """Capacity fraction after each of n_cycles storage cycles, for a battery that left the
    car with car_parts = (calendar loss, cycling loss). Each loss goes on from where the car
    left it, at the storage cycle's own rate: the rate at the point of the storage curve
    with the same loss. A loss the storage cycle never reaches stays as it is.
    field=False uses the laboratory model in storage (no EV_FIELD_SCALE), for sensitivity.
    shortcut: the storage curve is searched up to 4 x n_cycles; beyond that a loss is held."""
    parts = predict_capacity(chemistry, t_secs, soc, temp_c, 4 * n_cycles, na_fade_per_efc,
                             parts=True)
    scale = EV_FIELD_SCALE.get(chemistry, (1.0, 1.0)) if field else (1.0, 1.0)  # the car's cells
    parts = [f * part for f, part in zip(scale, parts)]
    q = np.ones(n_cycles)
    for done, part in zip(car_parts, parts):
        part = np.concatenate([[0.0], part])               # loss after 0, 1, 2 ... cycles
        start = min(int(np.searchsorted(part, done)), len(part) - 1)
        grow = part[start + 1:start + 1 + n_cycles] - part[start]
        grow = np.concatenate([grow, np.full(n_cycles - len(grow), grow[-1] if len(grow) else 0.0)])
        q = q - done - grow
    return np.clip(q, 0.0, 1.0)


def storage_cycle(t_secs, soc, temp_c, dod, cycling_c):
    """A cycle squeezed to depth dod around 50 % SOC, for the second life. The heat of a cycle
    at the same current scales with its charge moved, so the warming above the coolant
    (cycling_c) does too.
    shortcut: keeps the test cycle's timing; upgrade by simulating the storage cycle with the
    physics model if its exact temperature matters."""
    temp_c = np.asarray(temp_c, dtype=float)
    soc = 0.5 + dod * (np.asarray(soc, dtype=float) - 0.5)
    temp = temp_c - (1 - dod) * np.maximum(temp_c - cycling_c, 0.0)
    return np.asarray(t_secs, dtype=float), soc, temp


MJ1_FAST_FADE_C = 0.66     # slowest charge rate at which the MJ1 cells failed fast


# The combination check of validity_warnings. NMC and NCA: Hotelling's T² of the condition
# against the tested conditions (a Mahalanobis distance; 95 % limit for a new point). LFP and
# sodium-ion: their tests sit in a few tight clusters (Severson's cells at 30 °C and 4C, Mushang
# cells all at 25 °C with charge = discharge rate), where T² flags almost everything, so these
# use the distance to the nearest test instead, each variable over its experimental_range width.
T2_CHEMISTRIES = ("NMC", "NCA")
NEAREST_LIMIT = 0.25           # a test within a quarter of the range on every axis counts
_SODIUM_TESTS = {"00_100_1C": (1.0, 1.0), "00_100_2C": (1.0, 2.0), "00_100_C2": (1.0, 0.5),
                 "00_20_1C": (0.2, 1.0), "20_40_1C": (0.2, 1.0), "40_60_1C": (0.2, 1.0),
                 "60_80_1C": (0.2, 1.0), "80_100_1C": (0.2, 1.0), "20_80_1C": (0.6, 1.0)}


@lru_cache(maxsize=None)
def tested_conditions(chemistry):
    """Distinct ageing-test conditions behind a model: array of (temperature °C, depth of
    discharge, charge C-rate, discharge C-rate), from the data the fits use."""
    pub = pd.read_csv(DATA_DIR / "published_ageing.csv")
    pub = pub[pub.chemistry == chemistry]
    rows = list(zip(pub.temp_c, pub.soc_high - pub.soc_low, pub.c_charge, pub.c_discharge))
    if chemistry == "NMC":                 # Zhu et al. 2022 NCM cells (K_HOT)
        rows += [(t, 1.0, 0.5, 1.0) for t in (35, 45)]
    elif chemistry == "NCA":               # Huang et al. 2026 Samsung 50E (charge rate)
        h = pd.read_csv(DATA_DIR / "huang2026" / "nca_50e_fade.csv")
        rows += list(zip(h.temp_c, np.ones(len(h)), h.c_charge, h.c_discharge))
    elif chemistry == "LFP":               # Severson et al. 2019: mean charge rate to 80 %, 4C
        for p in pd.read_csv(DATA_DIR / "severson2019_cycle_life.csv").charging_policy:
            c1, q1, c2 = map(float, re.match(r"([\d.]+)C\(([\d.]+)%\)-([\d.]+)C", p).groups())
            rows.append((30.0, 1.0, 0.8 / (q1 / 100 / c1 + (0.8 - q1 / 100) / c2), 4.0))
    elif chemistry == "Na-ion":            # TUM Mushang cells (bahrke2026, rehm2026), 25 °C
        rows += [(25.0, dod, c, c) for dod, c in _SODIUM_TESTS.values()]
    return np.unique(np.array(rows, dtype=float), axis=0)


def condition_check(chemistry, temp_c, c_charge, c_discharge, dod):
    """None if the combination of conditions is close to the tested ones, else a note.
    Rates below every tested rate are raised to the lowest one first: a gentler cycle than any
    test is not counted as far (the models wear less at lower rates)."""
    from scipy.stats import f as f_dist
    X = tested_conditions(chemistry)
    x = np.array([temp_c, dod, c_charge, c_discharge], dtype=float)
    x[2:] = np.maximum(x[2:], X[:, 2:].min(axis=0))
    rng = AGEING_MODELS[chemistry]().experimental_range
    width = np.array([np.ptp(rng["cycling_temperature"]), 1.0 - min(rng["dod"]),
                      rng["max_rate_charge"], rng["max_rate_discharge"]])
    if chemistry in T2_CHEMISTRIES:
        n, p = len(X), X.shape[1]
        d = x - X.mean(axis=0)
        t2 = float(d @ np.linalg.inv(np.cov(X.T)) @ d)
        limit = p * (n - 1) * (n + 1) / (n * (n - p)) * f_dist.ppf(0.95, p, n - p)
        far, why = t2 > limit, f"Hotelling T² {t2:.0f}, 95 % limit {limit:.0f}"
    else:
        # one-sided in the rates: a test at the same or a higher rate covers a lower one
        gap = np.column_stack([X[:, :2] - x[:2], np.maximum(x[2:] - X[:, 2:], 0)]) / width
        far, why = np.sqrt((gap ** 2).sum(axis=1)).min() > NEAREST_LIMIT, "no test nearby"
    if not far:
        return None
    near = X[np.argmin((((X - x) / width) ** 2).sum(axis=1))]
    return (f"this combination ({temp_c:.0f} °C, {dod:.0%} depth, {c_charge:g}C charge, "
            f"{c_discharge:g}C discharge) is far from every ageing test behind the {chemistry} "
            f"model ({why}); the closest test: {near[0]:.0f} °C, {near[1]:.0%}, "
            f"{near[2]:.2g}C charge, {near[3]:.2g}C discharge")


def validity_warnings(chemistry, temp_c, c_charge, c_discharge, dod, n_cycles=0):
    """Plain-language warnings when the conditions are outside the tested range."""
    rng = AGEING_MODELS[chemistry]().experimental_range
    notes = []
    t_low, t_high = rng["cycling_temperature"]
    if not t_low - 2 <= temp_c <= t_high + 2:
        notes.append(f"cell temperature {temp_c:.0f} °C (tested {t_low}–{t_high} °C)")
    if c_charge > rng["max_rate_charge"] + 1e-9:
        notes.append(f"charge rate {c_charge:g}C (tested up to {rng['max_rate_charge']:g}C)")
    if c_discharge > rng["max_rate_discharge"] + 1e-9:
        notes.append(f"discharge rate {c_discharge:g}C (tested up to {rng['max_rate_discharge']:g}C)")
    if dod < min(rng["dod"]) - 0.05:
        notes.append(f"depth of discharge {dod:.0%} (tested from {min(rng['dod']):.0%})")
    if chemistry == "NMC" and c_charge >= MJ1_FAST_FADE_C and dod >= 0.5:
        notes.append(f"charging at {c_charge:g}C over {dod:.0%} of the capacity: energy cells "
                     "with silicon (LG MJ1, TUM) lost 40-70 % within a few hundred cycles at "
                     f"{MJ1_FAST_FADE_C:g}C or faster over half or more of their capacity, far "
                     "more than this model (fitted to the LG HG2 power cell) predicts")
    if n_cycles > rng.get("max_cycles", float("inf")):
        notes.append(f"{n_cycles:,} cycles (measured up to {rng['max_cycles']} cycles)")
    combo = condition_check(chemistry, temp_c, c_charge, c_discharge, dod)
    if combo:
        notes.append(combo)
    return notes
