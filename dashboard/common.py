"""Constants and helpers shared by the dashboard's tabs (cached runs, tables, charts)."""
import math
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

from battery_twin.ageing import (cut_at_data_end, cycles_to_80, ev_first_life, from_soh,
                                 predict_from, USED_CAR_YEARS, USED_HORIZON)
from battery_twin.chemistry import (CHEMISTRIES, cooling_conditions, PROJECTION_CYCLES,
                                    run_battery_test)
from battery_twin.economics import (daily_arbitrage, load_prices, second_life_capex_eur_kwh,
                                    sensitivity, system_capex_eur_kwh, tea_at_best_retirement)
from battery_twin.environment import CFB_KEY
from battery_twin.lca_report import lca_results
from battery_twin.pack import pack_ageing
from battery_twin.report_doc import fmt_number
from battery_twin.site import (period_shares, pv_saving, simulate_site, site_tea_inputs, TARIFFS,
                              year_frame)

VALIDATION_FIGURE = Path(__file__).parents[1] / "docs" / "calibration_fit.png"
# Dewpoint aqua, leaf and line colours: the same in Daylight and Dusk, so they read on both
DEW_AQUA, DEW_LEAF, DEW_LINE = "#2bb8e6", "#62c13c", "#4f86ad"
LFP_SHAPE_FIGURE = Path(__file__).parents[1] / "docs" / "lfp_shape_severson.png"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
# battery test and grid storage: one cycle a day (NREL ATB utility-scale storage; EIA)
CYCLES_PER_YEAR = 365


@st.cache_data(show_spinner=False, max_entries=50)
def simulate(chemistry, model_type, c_charge, c_discharge, n_cycles, ambient_c, cooling, na_fade,
             start_soh, cycles_per_year, path=False):
    h_cooling, cycling_c = cooling_conditions(cooling, ambient_c, c_charge)
    return run_battery_test(chemistry, model_type, c_charge, c_discharge, n_cycles, ambient_c,
                            h_cooling, na_fade, cycles_per_year, cycling_c, aged_windows=True,
                            start_soh=start_soh, path=path)


@st.cache_data(show_spinner=False, max_entries=50)
def arbitrage_days(c_charge, c_discharge, dod, rte, price_file=None, backcast=False):
    """Best daily cycle for every day of an OMIE price file (default: the newest full year;
    None if there is no file); backcast: planned on the previous day's prices."""
    prices = load_prices(price_file)
    if prices is None:
        return None, None
    return (daily_arbitrage(prices, c_charge, c_discharge, dod, rte, backcast),
            prices.attrs["source"])


@st.cache_data(show_spinner=False, max_entries=50)
def tea_analysis(tea_inputs):
    """TEA with the battery retired at the threshold of highest NPV (the run's one end of
    life), its sensitivity and the NPV of every threshold. Cached, because every click on
    any widget reruns the whole script."""
    inputs, tea, retire_table, best = tea_at_best_retirement(tea_inputs)
    return inputs, tea, sensitivity(inputs, base_npv=tea["NPV [€]"]), retire_table, best


@st.cache_data(show_spinner=False, max_entries=50)
def compare_chemistries(t, soc, temp, na_fade, car, tea_inputs, pack_kwh, use_case,
                        lca_args, start_soh=1.0, field=True):
    """Every chemistry on the same cycle (t, soc, temp: the simulated battery test cycle), each
    with its own ageing model and its own end of life (the retirement threshold of highest NPV,
    used by its TEA and its LCA), and in the same car (car: the arguments of ev_first_life
    after the chemistry, up to fast_share). field=False: every car on its laboratory model."""
    rows = []
    for name in CHEMISTRIES:
        try:
            q = cut_at_data_end(predict_from(name, t, soc, temp,
                                             tea_horizon(tea_inputs["cycles_per_year"]), start_soh,
                                             na_fade_per_efc=na_fade))
            left = ev_first_life(name, *car, na_fade, start_soh=start_soh, field=field)[0][-1]
        except ValueError:          # its model never ages this far: no row of numbers
            rows.append({"Chemistry": name, "Capacity leaving the car":
                         f"never falls to {100 * start_soh:.0f} %"})
            continue
        _, chem_tea, _, best = tea_at_best_retirement(
            dict(tea_inputs, soh_curve=q, capex_eur_kwh=capex_for(name, start_soh)))
        eol = float(best["Retire below [%]"])
        chem_lca = lca_results(name, pack_kwh, q, use_case, **dict(
            lca_args, eol_soh=eol / 100,
            earlier_kwh=earlier_car_kwh(name, car, na_fade, start_soh, field)))["ind"]
        rows.append({"Chemistry": name,
                     "Capacity leaving the car": f"{100 * left:.1f} %",
                     "Cycles until 80 % (battery test)": cycles_text(cycles_to_80(q, start_soh)),
                     "System cost [€]": round(chem_tea["CAPEX [€]"]),
                     "NPV [€]": round(chem_tea["NPV [€]"]),
                     "LCOS [€/kWh]": round(chem_tea["LCOS [€/kWh]"], 3),
                     "End of life (highest NPV)": f"{eol:.0f} %",
                     "Retired in year": (f"year {chem_tea['Retired in year']}"
                                         if chem_tea["Retired in year"] else "still working"),
                     "Carbon [g CO2eq/kWh delivered]": round(chem_lca[CFB_KEY], 1)})
    return pd.DataFrame(rows)


@st.cache_data(show_spinner=False, max_entries=50)
def pack_lives(chemistry, profile, n_row, heat, flow, coolant, cycles_per_year, ambient_c,
               start_soh):
    """Coolant rise [K] and cycles to 80 % of each cell along the channel (Physics tab, Pack).
    Cached: the expander's code runs on every rerun, and this takes seconds for long rows."""
    horizon = PROJECTION_CYCLES * (1 if start_soh >= 1 else USED_HORIZON)
    offsets, caps = pack_ageing(chemistry, profile, n_row, heat, flow, coolant,
                                cycles_per_year, ambient_c, horizon)
    caps = np.array([from_soh(c, start_soh, PROJECTION_CYCLES) for c in caps])
    return offsets, [cycles_to_80(c, start_soh) for c in cut_at_data_end(caps)]


@st.cache_data(show_spinner=False)
def default_price_file():
    """Name of the price file load_prices picks by default (cached: it reads every file)."""
    return load_prices().attrs["source"]


@st.cache_data(show_spinner=False, max_entries=50)
def site_analysis(profile, annual_kwh, pv_kwp, pv_site, battery_kwh, tariff, rte, load=None,
                  price_file=None):
    """A home or business battery over one year (site.py): TEA inputs, the yearly bill saving
    [2025 €] and the yearly energy flows [kWh]. The battery charges and discharges at 0.5C."""
    year = year_frame(profile, annual_kwh, pv_kwp, pv_site, load, price_file)
    shares = period_shares(year["hour"], year["summer"], TARIFFS[tariff]["periods"])
    mode = "self" if tariff.startswith("BTN") else "tou"
    flows = simulate_site(year, battery_kwh, 0.5 * battery_kwh, 0.8, rte, mode, shares)
    inputs, saving = site_tea_inputs(year, flows, tariff, battery_kwh, rte)
    totals = {"load": year["load"].sum(), "pv": year["pv"].sum(), **flows.sum().to_dict(),
              "pv_saving": pv_saving(year, tariff) if pv_kwp > 0 else 0.0}
    return inputs, saving, totals


def earlier_car_kwh(chemistry, car, na_fade, start_soh, field=True):
    """Energy a used battery delivered before it was bought: the days its model takes to fall
    to start_soh in a car driven like this one (car: as in compare_chemistries).
    shortcut: the earlier owner is assumed to drive and charge the same way; nothing else is
    known about them."""
    if start_soh >= 1.0:
        return 0.0
    years, km_day, pack, kwh_km, c_ch, temp, fast = car
    q = ev_first_life(chemistry, years + USED_CAR_YEARS, km_day, pack, kwh_km, c_ch, temp,
                      fast, na_fade, field=field)[0]
    return int(np.argmax(q <= start_soh)) * km_day * kwh_km


def tea_horizon(cycles_per_year):
    """Cycles a curve for the TEA and LCA needs: the longest project (30 years, the inputs'
    maximum) must fit, or the TEA would retire a healthy battery where the curve ends."""
    return max(PROJECTION_CYCLES, math.ceil(30 * cycles_per_year))


def capex_for(chemistry, start_soh):
    """System cost [€/kWh]: new, or a used battery priced like a second-life one."""
    return (system_capex_eur_kwh(chemistry) if start_soh >= 1.0
            else second_life_capex_eur_kwh(start_soh))


def cycles_text(n):
    """A cycle count; "over 20,000" beyond the ageing curve; NaN: a used battery bought below
    the level (cycles_to_80)."""
    return "already below when bought" if n != n else fmt_number(
        n, missing=f"over {PROJECTION_CYCLES:,}")


def table(df):
    st.dataframe(df.round(3), width="stretch", hide_index=True)


def cycle_charts(series):
    """Voltage and temperature of the fully simulated cycles, one line per cycle."""
    for y, title in [("Voltage [V]", "Cell voltage"), ("Temperature [°C]", "Cell temperature")]:
        st.plotly_chart(px.line(series, x="Time [min]", y=y, color="Cycle", title=title),
                        width="stretch")
