"""Economics tab: the techno-economic analysis and the TEA report."""
import json
import math
from functools import partial

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from battery_twin.ageing import (add_rest, cut_at_data_end, cycles_to_80, DC_FAST_C,
                                 EV_FIELD_SCALE, euro7_verdict, life_quantiles, MIN_SOH,
                                 predict_capacity, predict_from, second_life_curve, storage_cycle)
from battery_twin.economics import (AFRR_BAND_EUR_MW_H, arbitrage_prices, B2U_BUY_USD_KWH_LEFT,
                                    B2U_REPURPOSING_USD_KWH, calculate_tea, capex_source,
                                    car_life_cash_flows, DC_CHARGE_EUR_KWH,
                                    FIXED_ELECTRICITY_PRICE, FIXED_SPREAD, GRID_FEE_SCENARIOS,
                                    INFLATION, inflation_text, irc_text, LAZARD_WACC,
                                    NREL_LIFETIME_YEARS, NREL_SYSTEM_USD_KWH, om_text,
                                    PNNL_RTE_NO_AUX, PNNL_RTE_WITH_AUX, POWER_CONVERSION_RTE,
                                    price_files, PV_CAPEX_EUR_KWP, PV_DEGRADATION,
                                    PV_LIFETIME_YEARS, PV_OM_SHARE, pv_project,
                                    repurposed_pack_usd_kwh, reserve_income_eur_yr,
                                    second_life_capex_eur_kwh, SECOND_LIFE_PACK_RANGE_USD,
                                    second_life_vs_new, START_YEAR, STEFFEN_WACC_PORTUGAL,
                                    system_capex_eur_kwh, tea_at_best_retirement,
                                    tea_documentation, two_life_timeline, USD_PER_EUR, usd_to_eur)
from battery_twin.environment import (GRID_G_CO2_PER_KWH, production_factors,
                                      REPURPOSING_KWH_PER_KWH, second_life_carbon, two_life_lca)
from battery_twin.lca_report import lca_results
from battery_twin.report_doc import fmt_eur
from battery_twin.site import PROFILE_CLASSES, PV_SITES, read_eredes_xlsx, read_load_csv, TARIFFS
from battery_twin.update import read_csv_upload
from battery_twin.tea_report import build_tea_report, STATEMENT as TEA_STATEMENT

from dashboard.common import (arbitrage_days, capex_for, default_price_file, DEW_AQUA, DEW_LEAF,
                              DOCX_MIME, site_analysis, table, tea_analysis, tea_horizon)


def render(*, car_loss, cc_run, cd_run, chem, cpy_run, cycling_c_run, earlier_kwh, economics_tab,
              euro7, ev_years, fast_pct, km_day, kwh_per_km, na_fade_run, pack_kwh,
              pack_soh=None, q_ev, result, rte_cell, run_info, soc_store, soh_curve, soh_run,
              storage_dod, t_run, t_store, temp_store, timeline=None, **_):
    """Economics tab."""
    with economics_tab:
        dod_run = storage_dod
        if pack_soh is not None:
            st.info("The economics and the LCA use the pack's weakest cell (Physics tab, Pack).")
        with st.expander("Inputs and sources", expanded=False):
            a1, a2, a3 = st.columns(3)
            capex = a1.number_input(
                "System cost, CAPEX (€/kWh)", min_value=0.0, step=5.0,
                value=round(capex_for(chem, soh_run), 1), key=f"capex_{chem}_{soh_run}",
                help=(f"Used battery: {capex_source(soh_run)}. New system: " if soh_run < 1 else "")
                     + f"NREL 2025 cost of a complete 4-hour system (${NREL_SYSTEM_USD_KWH:g}/kWh), "
                     "plus the Benchmark June 2025 cell-price difference between this chemistry and "
                     "LFP (sodium-ion: same as LFP, Keiner et al. 2026), at "
                     f"{USD_PER_EUR:g} $/€ (ECB, 2025 average).")
            rte = a2.slider("Round-trip efficiency (whole system)", 0.50, 0.98,
                            round(float(np.clip(rte_cell * POWER_CONVERSION_RTE, 0.5, 0.98)), 2), 0.01,
                            help=f"Simulated cell efficiency ({100 * rte_cell:.1f} %) × "
                                 f"{100 * PNNL_RTE_WITH_AUX:g}/{100 * PNNL_RTE_NO_AUX:g} = "
                                 f"{POWER_CONVERSION_RTE:.3f}: PNNL measured "
                                 f"{100 * PNNL_RTE_NO_AUX:g} % without and "
                                 f"{100 * PNNL_RTE_WITH_AUX:g} % with auxiliary loads and rests on a "
                                 "1 MW battery at 1C "
                                 "(PNNL-27237). IEC 62933-2-1 measures efficiency at the grid "
                                 "connection, auxiliaries included.")
            years = a2.number_input("Project lifetime (years)", min_value=1, max_value=30,
                                    value=NREL_LIFETIME_YEARS,
                                    help=f"NREL: {NREL_LIFETIME_YEARS} years.")
            dep_rate = a2.slider(
                "Tax depreciation rate (% per year)", 10, 20, 20, 1,
                help="Straight-line. Batteries are not listed in the tax tables; the closest "
                     "category, electronic equipment, has a maximum of 20 % a year (PwC, Portugal). "
                     "The minimum allowed is half the maximum (Decreto Regulamentar 25/2009).") / 100
            wacc = a3.number_input("Discount rate (WACC)", min_value=0.0, max_value=0.3,
                                   value=STEFFEN_WACC_PORTUGAL, step=0.005, format="%.3f",
                                   help=f"Steffen 2020: {100 * STEFFEN_WACC_PORTUGAL:.1f} % "
                                        "after-tax for Portugal (onshore wind, "
                                        "2017 interest rates). Lazard's storage financing gives "
                                        f"{100 * LAZARD_WACC:.1f} %.")
            fee_case = a3.selectbox(
                "Grid fees from 2030", list(GRID_FEE_SCENARIOS),
                help="ERSE Regulamento Tarifário, art. 56: storage is exempt from network access "
                     "tariffs on energy it feeds back, until the end of 2029. Afterwards the "
                     "rule is not yet known; the options use the 2026 access tariffs (ERSE "
                     "Diretiva 10/2025): energy in 'horas cheias' plus contracted power.")
            files, price_file = price_files(), None
            if files:
                names = [f.name for f in files]
                price_file = a1.selectbox(
                    "Price year (OMIE)", files, index=names.index(default_price_file()),
                    format_func=lambda f: f.stem[-4:],
                    help="One year of hourly prices, repeated every year of the project (no price "
                         "forecast is used). Default: the newest full year. Compare the years to see "
                         "how much the result depends on the price year.")
            smart = files and a1.checkbox(
                "Choose how many days to cycle (highest NPV)",
                help="Off: the battery cycles on the best days of the year, as many as the cycles "
                     "per year, even on days that lose money. On: it cycles only on the N best "
                     "days, with N chosen for the highest NPV; fewer cycles a year wear it more "
                     "slowly, so it may last longer than the project's arbitrage needs.")
            daily, price_source = arbitrage_days(cc_run, cd_run, dod_run, rte, price_file)
            if daily is None:
                st.warning("No hourly price file found, so fixed prices are used. Run "
                           "`python scripts/download_omie_prices.py 2025` to download OMIE prices.")
                price = a1.number_input("Electricity price (€/kWh)", min_value=0.0,
                                        value=FIXED_ELECTRICITY_PRICE, step=0.01)
                spread = a1.number_input("Arbitrage spread (€/kWh)", min_value=0.0,
                                         value=FIXED_SPREAD, step=0.01,
                                         help="Selling price minus buying price.")
                arb = None
            else:
                arb = arbitrage_prices(daily, cpy_run)
                price, spread = arb["electricity_price"], arb["spread"]
            st.caption(f"Operation and maintenance ({om_text()}). Depth of discharge: "
                       f"{100 * dod_run:.0f} % (storage cycle, sidebar). Operation starts in {START_YEAR}; "
                       "prices and grid fees rise with Banco de Portugal's inflation projections "
                       f"({inflation_text()}), then {100 * INFLATION:g} % a year (ECB "
                       f"target). {irc_text()}. System regulation charges: exempt (ERSE Orientação "
                       "1/2026, below 10 MVA).")

        use_case_econ = st.radio(
            "Use case", ["Grid arbitrage (OMIE)", "Home: PV self-consumption",
                         "Business: time-of-use and PV"], horizontal=True,
            help="Grid arbitrage buys and sells on the day-ahead market. A home battery stores PV "
                 "surplus for the evening. A business battery also charges off-peak and discharges "
                 "in the peak hours, which lowers the peak-hour power charge. Home and business use "
                 "a year of hourly load (E-Redes 2026 profiles or your meter data), PV (PVGIS) and "
                 "ERSE's 2026 tariffs (site.py).")
        site, reserve = None, 0.0
        if use_case_econ.startswith("Grid"):
            r1, r2, r3 = st.columns(3)
            if r1.checkbox("Add secondary reserve (aFRR band) income",
                           help="The battery also sells a symmetric secondary reserve band to REN "
                                "in the hours it does not trade: it is paid for being available, "
                                "per MW and hour."):
                hours = r2.number_input("Reserve hours a day", min_value=0.0, max_value=24.0,
                                        value=12.0, step=1.0,
                                        help="Hours a day the band is offered; the rest of the "
                                             "day is left for the arbitrage cycle.")
                band_price = r3.number_input(
                    "Band price (€/MW per hour)", min_value=0.0, value=AFRR_BAND_EUR_MW_H,
                    step=1.0, help="Mean secondary band price in Portugal in 2025 up to July "
                                   "(ERSE, Parâmetros de regulação 2026-2029, December 2025).")
                reserve = reserve_income_eur_yr(pack_kwh, dod_run, hours, band_price)
                st.caption(
                    f"Reserve income: €{reserve:,.0f} a year (2025 money) for a ±"
                    f"{pack_kwh * dod_run / 2:,.1f} kW band (it can be held for an hour either way "
                    f"from half charge) offered {hours:g} hours a day. Left out: the energy the "
                    "reserve moves when it is activated, the wear that adds, and the minimum bid "
                    "size (a battery this small would take part through an aggregator).")
        else:
            home = use_case_econ.startswith("Home")
            with st.expander("Site: load, PV, battery and tariff", expanded=True):
                u1, u2, u3 = st.columns(3)
                profile = u1.selectbox("Load profile (E-Redes 2026)", list(PROFILE_CLASSES),
                                       index=1 if home else 0, format_func=PROFILE_CLASSES.get)
                annual = u1.number_input("Consumption (kWh a year)", min_value=100.0, step=500.0,
                                         value=10612.0 if home else 60000.0,
                                         help="Mean in 2024: BTN B 10,612 kWh, BTN A 13,878 kWh "
                                              "(E-Redes).")
                meter = u1.file_uploader(
                    "Or your own meter data (at least a year)", type=["csv", "xlsx"],
                    accept_multiple_files=True, key="site_meter",
                    help="The Excel file of the E-Redes Balcão Digital (Consumos, 15 min; "
                         "several files, e.g. one a month, are joined), or a CSV: date-time, "
                         "kWh per interval. With PV already installed the meter sees only what "
                         "comes from the grid, not the whole load.")
                pv_kwp = u2.number_input("PV (kWp)", min_value=0.0, value=5.0 if home else 30.0,
                                         step=0.5)
                pv_site = u2.selectbox("PV location (PVGIS 2023)", PV_SITES)
                pv_capex = None
                if pv_kwp > 0 and u2.checkbox(
                        "Include the PV panels in the project",
                        help="Count the PV's own cost and bill saving too, as if both were "
                             "bought now. Unticked, the PV is already there."):
                    pv_capex = u2.number_input(
                        "PV system cost (€/kWp)", min_value=0.0, step=50.0,
                        value=PV_CAPEX_EUR_KWP["home" if home else "business"],
                        help="Fraunhofer ISE, Photovoltaics Report (December 2026): a 10 kWp "
                             "rooftop system in Germany cost 900-1,500 €/kWp at the end of 2025. "
                             "Default: the middle for a home, the low end for a larger business "
                             "system. Set your quote.")
                site_kwh = u3.number_input("Battery (kWh)", min_value=0.5,
                                           value=10.0 if home else 60.0, step=1.0)
                tariff = u3.selectbox("Tariff (ERSE 2026, without VAT)",
                                      [k for k in TARIFFS if k.startswith("BTN") == home])
                load = None
                if meter:
                    try:
                        tables = [read_eredes_xlsx(f) if f.name.lower().endswith(".xlsx")
                                  else read_csv_upload(f).iloc[:, :2].set_axis(["t", "kwh"], axis=1)
                                  for f in meter]
                        # months exported twice (overlapping files) count once
                        load = read_load_csv(pd.concat(tables).drop_duplicates("t"))
                    except (ValueError, UnicodeDecodeError) as err:
                        st.warning(f"Meter data not used: {err}")
                site_inputs, saving, flows = site_analysis(profile, annual, pv_kwp, pv_site,
                                                           site_kwh, tariff, rte, load, price_file)
                if site_inputs is None:
                    st.warning("The battery never discharges with these settings (no PV surplus "
                               "and no time-of-use tariff), so grid arbitrage is shown instead.")
                else:
                    load_text = ("your meter data" if load is not None
                                 else f"{PROFILE_CLASSES[profile]}, {annual:,.0f} kWh a year")
                    power_text = (f"; €{site_inputs['fixed_savings_eur_yr']:,.0f} of it is the "
                                  "peak-hour power charge"
                                  if site_inputs["fixed_savings_eur_yr"] > 0 else "")
                    grid_text = (f" and {flows['charge_grid']:,.0f} kWh off-peak from the grid"
                                 if flows["charge_grid"] > 0 else "")
                    st.caption(
                        f"Bill saving in the first year: €{saving:,.0f} (2025 money, without VAT)"
                        f"{power_text}. The battery delivers {flows['discharge']:,.0f} kWh a year "
                        f"({100 * site_inputs['dod']:.0f} % of its capacity a day on average), "
                        f"charged with {flows['charge_pv']:,.0f} kWh of PV{grid_text}. Load: "
                        f"{load_text}; PV {pv_kwp:g} kWp at {pv_site}. The CAPEX above is NREL's "
                        "utility system cost: set the price of your system. "
                        + ("A household pays no income tax on a saving, so the TEA has none. "
                           if home else "")
                        + "The Environment tab and the second life keep the storage cycle.")
                    site = {"inputs": site_inputs, "kwh": site_kwh, "home": home,
                            "pv": (pv_kwp, pv_capex, flows["pv_saving"]) if pv_capex is not None else None,
                            "text": (f"{use_case_econ}: one year of hourly load ({load_text}), PV "
                                     f"{pv_kwp:g} kWp at {pv_site} (PVGIS 2023) and the ERSE 2026 "
                                     f"{tariff} tariff without VAT; the {site_kwh:g} kWh battery "
                                     f"saves €{saving:,.0f} in the first year (2025 money)"
                                     f"{power_text}. Surplus PV is valued at 90 % of the hourly "
                                     "OMIE price (an assumption)."),
                            "basis": (f"Bill saving: ERSE Diretiva 4/2026 {tariff} tariff, E-Redes "
                                      "2026 load profile or meter data, PVGIS 2023 (site.py)")}

        # The economics use the ageing curve itself, cycle by cycle. The battery is retired at the
        # capacity threshold with the highest NPV: the run's one end of life, also used by the LCA.
        tea_inputs = {"soh_curve": soh_curve, "capex_eur_kwh": capex, "capacity_kwh": pack_kwh,
                      "electricity_price": price, "spread": spread, "round_trip_eff": rte,
                      "cycles_per_year": int(round(cpy_run)), "dod": dod_run, "years": int(years),
                      "wacc": wacc,
                      "grid_fee_eur_kwh": GRID_FEE_SCENARIOS[fee_case][0],
                      "grid_fee_eur_kw_day": GRID_FEE_SCENARIOS[fee_case][1],
                      "charge_power_kw": pack_kwh * cc_run, "depreciation_rate": dep_rate}
        arbitrage_inputs, arb_market = tea_inputs, arb   # the Compare tab and the second life
        if reserve:
            tea_inputs = dict(tea_inputs, reserve_income_eur_yr=reserve)
        if site is not None:
            # one cycle a day at the site's mean depth, on the simulated test cycle (storage_cycle)
            prof = result["profile"]
            site_cycle = storage_cycle(*add_rest(prof["Time [s]"], prof["SOC"],
                                                 prof["Temperature [°C]"], 365, t_run)[:3],
                                       site["inputs"]["dod"], cycling_c_run)
            tea_inputs = dict(tea_inputs, **site["inputs"], capacity_kwh=site["kwh"],
                              soh_curve=cut_at_data_end(predict_from(
                                  chem, *site_cycle, tea_horizon(365), soh_run,
                                  na_fade_per_efc=na_fade_run)),
                              grid_fee_eur_kwh=0.0, grid_fee_eur_kw_day=0.0, charge_power_kw=None,
                              income_tax=not site["home"])
            arb = None                                   # no market dispatch in these cases
        tea_inputs, tea, sens, retire_table, best = tea_analysis(tea_inputs)
        smart_note = None
        if smart and arb is not None and cpy_run > 50:
            # cycle on the N best days only, N chosen for the highest NPV; each N with its own
            # ageing curve (fewer cycles a year, more rest between them)
            prof = result["profile"]
            all_days = tea["NPV [€]"]
            best_n, best_npv, best_inputs = int(cpy_run), all_days, None
            for n in range(50, min(int(cpy_run), 365), 25):
                pace = storage_cycle(*add_rest(prof["Time [s]"], prof["SOC"],
                                               prof["Temperature [°C]"], n, t_run)[:3],
                                     dod_run, cycling_c_run)
                curve = cut_at_data_end(predict_from(chem, *pace, tea_horizon(n), soh_run,
                                                     na_fade_per_efc=na_fade_run))
                a = arbitrage_prices(daily, n)
                trial = dict(tea_inputs, soh_curve=curve, cycles_per_year=n,
                             electricity_price=a["electricity_price"], spread=a["spread"])
                npv = tea_at_best_retirement(trial)[1]["NPV [€]"]
                if npv > best_npv:
                    best_n, best_npv, best_inputs = n, npv, (trial, a)
            if best_inputs is None:
                smart_note = ("Cycling on every one of the best days gives the highest NPV; fewer "
                              "days (50 to 350 a year were tried) earn less than they save in wear.")
            else:
                trial, a = best_inputs
                arb = dict(arb, **a)
                price, spread = a["electricity_price"], a["spread"]
                tea_inputs, tea, sens, retire_table, best = tea_analysis(trial)
                smart_note = (f"Cycling on the {best_n} best days a year gives the highest NPV "
                              f"({fmt_eur(best_npv)}, against {fmt_eur(all_days)} on "
                              f"{int(cpy_run)} days); the battery ages at that pace.")
        retire_pct = round(100 * tea_inputs["retire_below"])        # end of life [%]
        # for both reports: the one end of life and the two efficiencies (each report explains its own)
        run_info.update({"eol_basis": "Retirement threshold with the highest NPV (TEA of this run)",
                         "rte_cell": rte_cell, "rte_system": rte})

        if arb is not None:
            st.caption(f"Electricity prices: OMIE day-ahead, Portugal, {daily['date'].min()} to "
                       f"{daily['date'].max()} ({price_source}). The battery "
                       f"cycles on the {arb['days_used']} best days ({arb['profitable_days']} of "
                       f"{len(daily)} days are profitable), charging in the cheapest hours and "
                       f"discharging in the dearest: mean buying price €{price * 1000:.0f}/MWh, "
                       f"selling price €{(price + spread) * 1000:.0f}/MWh.")
        if smart_note:
            st.caption(smart_note)
        e1, e2, e3, e4 = st.columns(4)
        irr, payback, lcos = tea["IRR [%]"], tea["Discounted payback [years]"], tea["LCOS [€/kWh]"]
        e1.metric("Net present value", fmt_eur(tea["NPV [€]"]))
        e2.metric("Internal rate of return",
                  f"{irr:.1f} %" if math.isfinite(irr) else "Not defined",
                  help="Not defined when the cash flows never add up to a profit at any interest rate.")
        e3.metric("Payback", f"{payback:.0f} years" if math.isfinite(payback) else "Never",
                  help=f"Never = the investment is not paid back within the {int(years)}-year project.")
        e4.metric("Cost of stored energy (LCOS)",
                  f"€{lcos:.3f}/kWh" if math.isfinite(lcos) else "No energy delivered")
        if site and site["pv"]:
            pv_kwp, pv_capex, pv_saved = site["pv"]
            pv = pv_project(pv_kwp, pv_capex, pv_saved, wacc, income_tax=not site["home"],
                            depreciation_rate=dep_rate)
            p1, p2, p3 = st.columns(3)
            p1.metric("NPV: PV alone", fmt_eur(pv["NPV [€]"]))
            p2.metric("NPV: battery (with the PV)", fmt_eur(tea["NPV [€]"]))
            p3.metric("NPV: PV + battery", fmt_eur(pv["NPV [€]"] + tea["NPV [€]"]))
            st.caption(
                f"The PV alone saves €{pv_saved:,.0f} a year (2025 money; the bill without PV "
                f"minus the bill with it) for €{pv['CAPEX [€]']:,.0f}, with O&M at "
                f"{100 * PV_OM_SHARE:g} % of its cost a year and {100 * PV_DEGRADATION:g} % less "
                f"output each year over {PV_LIFETIME_YEARS} years (Fraunhofer ISE; NREL ATB). The "
                "battery's NPV is what it adds to a bill that already has the PV, so the two add "
                "up to the project's NPV; each is counted over its own life"
                + (f", the PV's tax depreciation at the battery's rate ({100 * dep_rate:g} % a "
                   "year, a simplification)." if not site["home"] else "."))
        retired = tea["Retired in year"]
        if retired is None:
            st.caption(f"Investment €{tea['CAPEX [€]']:,.0f}; capacity left after {int(years)} years: "
                       f"{tea['SOH at end [%]']:.1f} %.")
        else:
            st.caption(f"Investment €{tea['CAPEX [€]']:,.0f}; the battery reaches {retire_pct} % "
                       f"capacity and is retired in year {retired} of {int(years)}.")
        if tea["NPV [€]"] < 0 and retired is not None and retired <= int(years) / 2:
            st.warning("The NPV is negative mainly because the battery wears out early: it is retired "
                       f"in year {retired}, before the arbitrage income pays back the investment.")
        backcast = None
        if arb is not None:
            # lower bound: no forecast, each day planned on the previous day's prices
            arb_bc = arbitrage_prices(arbitrage_days(cc_run, cd_run, dod_run, rte, price_file,
                                                     backcast=True)[0], cpy_run)
            backcast = {"spread": arb_bc["spread"], "npv": calculate_tea(**dict(
                tea_inputs, electricity_price=arb_bc["electricity_price"],
                spread=arb_bc["spread"]))["NPV [€]"]}
            st.caption(f"The NPV above assumes perfect foresight of each day's prices (an upper "
                       f"bound). Planning each day on the previous day's prices instead (no "
                       f"forecast, a lower bound; Mohamed et al. 2024): spread "
                       f"€{1000 * backcast['spread']:.0f}/MWh instead of €{1000 * spread:.0f}, "
                       f"NPV {fmt_eur(backcast['npv'])}. A real day-ahead bid lies in between.")

        st.info(f"**End of life: {retire_pct} % capacity**, the retirement threshold with the "
                "highest NPV. The economics, the LCA (Environment tab) and both reports all use it.")
        with st.expander("When to retire the battery"):
            st.write(f"Highest NPV when the battery is retired below **{retire_pct} %** capacity "
                     f"(NPV {fmt_eur(best['NPV [€]'])}). The table shows the NPV of every threshold "
                     "tried.")
            st.caption("A retired battery earns nothing and has no resale value here, so it pays to "
                       "keep it while one more year of arbitrage covers that year's operating costs "
                       "(O&M, warranty, grid fees). Idea: Thelen et al. (2023), who chose the "
                       "retirement of each cell from its predicted capacity curve.")
            if retire_pct <= MIN_SOH:
                st.caption(f"The best value is the lowest one tried: the ageing data end at "
                           f"{MIN_SOH:.0f} %, so the curve cannot say whether going lower pays.")
            table(retire_table)

        with st.expander("Cash flows by year (life-cycle cost breakdown)"):
            st.dataframe(tea["Table"].round(0), width="stretch", hide_index=True)
            st.caption("Cost breakdown as in IEC 60300-3-3 (life cycle costing): acquisition "
                       "(CAPEX, year 0), operation (charging energy, grid fees), maintenance "
                       "(O&M, warranty) and income tax. Nominal euro; no disposal cost (the producer "
                       "takes the battery back free of charge, Regulation (EU) 2023/1542, "
                       "art. 61(1)).")
            dl1, dl2 = st.columns(2)
            dl1.download_button("Cash flows (CSV)", tea["Table"].to_csv(index=False),
                                f"tea_cash_flows_{chem}.csv", "text/csv", width="stretch")
            dl2.download_button("All TEA inputs and their sources (JSON)",
                                json.dumps(tea_documentation(tea_inputs, chem, price_source, soh_run,
                                                     site["basis"] if site else None), indent=2,
                                           default=float),
                                f"tea_parameters_{chem}.json", "application/json", width="stretch")

        fig = go.Figure([
            go.Bar(y=sens["Parameter"], x=sens["ΔNPV at -20% [€]"], orientation="h", name="Input −20 %"),
            go.Bar(y=sens["Parameter"], x=sens["ΔNPV at +20% [€]"], orientation="h", name="Input +20 %"),
        ])
        fig.update_layout(title="What moves the NPV most?", barmode="relative", xaxis_title="Change in NPV [€]")
        st.plotly_chart(fig, width="stretch")
        top = sens.loc[(sens["ΔNPV at +20% [€]"] - sens["ΔNPV at -20% [€]"]).abs().idxmax()]
        st.caption(f"**{top['Parameter']}** matters most: 20 % less or more of it changes the NPV by "
                   f"{fmt_eur(top['ΔNPV at -20% [€]'], sign=True)} or "
                   f"{fmt_eur(top['ΔNPV at +20% [€]'], sign=True)}.")

        with st.expander("Second life: EV battery reused for storage"):
            st.write("First life in a car (one drive and one charge a day, to 100 % for LFP and "
                     "80 % for the others, parked in between at the ambient temperature), then the same battery runs the storage cycle above "
                     "(at the storage depth of discharge, sidebar) from the capacity it left the car "
                     "with.")
            st.caption(f"Car: {km_day:g} km a day for {ev_years} years at {kwh_per_km:g} kWh/km, "
                       f"charged at {cc_run:g}C, {fast_pct} % of charges DC fast at {DC_FAST_C:g}C "
                       "(sidebar).")
            s4, s5 = st.columns(2)
            sl_buy = s4.number_input(
                "Price paid for the used battery ($ per kWh it still holds)", min_value=0.0,
                value=round(B2U_BUY_USD_KWH_LEFT, 2),
                help="NREL B2U Repurposing Cost Calculator (2020) at its defaults: $19.62 per "
                     "nameplate kWh for a battery with 70 % left.")
            second_years = s5.number_input("Second-life years", min_value=1, max_value=20, value=8)
            home_price = TARIFFS["BTN simple"]["energy"]["all"]
            c1, c2 = st.columns(2)
            one_price = c1.radio(
                "Car charging price", ["ERSE home tariff + DC price", "One price"], horizontal=True,
                help=f"Home charges at ERSE's 2026 BTN simple tariff (€{home_price:.4f}/kWh, "
                     "Diretiva 4/2026, without VAT) and DC fast charges at the price beside; or one "
                     "price for every charge.") == "One price"
            if one_price:
                home_price = dc_price = c2.number_input("Charging price (€/kWh, without VAT)",
                                                        min_value=0.0, value=home_price, step=0.01)
            else:
                dc_price = c2.number_input("DC fast charging price (€/kWh, without VAT)",
                                           min_value=0.0, value=DC_CHARGE_EUR_KWH, step=0.01,
                                           help="Assumption: public DC prices on the Mobi.E network "
                                                "vary by operator and time.")
            t_age, soc_age, temp_age, sl_inputs = t_store, soc_store, temp_store, arbitrage_inputs
            sl_start = START_YEAR + int(ev_years)
            sl_capex = second_life_capex_eur_kwh(q_ev[-1], sl_buy, sl_start - 1)
            # the alternative a buyer has: a new LFP storage system (the market standard) on the
            # same storage cycle
            new_capex = system_capex_eur_kwh("LFP", sl_start - 1)
            new_curve = cut_at_data_end(predict_capacity("LFP", t_age, soc_age, temp_age,
                                                         tea_horizon(cpy_run)))

            def compare(buy=sl_buy, inputs=sl_inputs, sl_years=second_years, field=True):
                """(second-life TEA, new LFP TEA) for one change of the inputs; each system is
                retired at its own threshold of highest NPV."""
                curve = cut_at_data_end(second_life_curve(chem, t_age, soc_age, temp_age,
                                                          tea_horizon(cpy_run), car_loss, na_fade_run,
                                                          field))
                return second_life_vs_new(inputs, curve, second_life_capex_eur_kwh(q_ev[-1], buy, sl_start - 1),
                                          new_curve, sl_start, sl_years)

            dong_high = (SECOND_LIFE_PACK_RANGE_USD[1] - B2U_REPURPOSING_USD_KWH) / q_ev[-1]
            cases = [("Base case", {}),
                     ("Used battery free (repurposing only)", {"buy": 0.0}),
                     (f"Used battery at Dong et al.'s highest price "
                      f"(${SECOND_LIFE_PACK_RANGE_USD[1]:.0f}/kWh repurposed)", {"buy": dong_high}),
                     ("Arbitrage spread −20 %", {"inputs": dict(sl_inputs,
                                                               spread=sl_inputs["spread"] * 0.8)}),
                     ("Arbitrage spread +20 %", {"inputs": dict(sl_inputs,
                                                               spread=sl_inputs["spread"] * 1.2)}),
                     ("Second life of 5 years", {"sl_years": 5}),
                     ("Second life of 12 years", {"sl_years": 12})]
            if chem in EV_FIELD_SCALE:
                cases.append(("Laboratory ageing in storage (no field factors)", {"field": False}))
            compared = [compare(**c) for _, c in cases]
            sl, new = compared[0]                                  # the base case
            with timeline:
                # storage runs until the second-life years end or it falls below its retirement
                # threshold (highest NPV); NaN past the ageing data
                storage = cut_at_data_end(second_life_curve(chem, t_age, soc_age, temp_age,
                                                            tea_horizon(cpy_run), car_loss, na_fade_run))
                storage = storage[:int(second_years * cpy_run)]
                below = np.flatnonzero(~(storage >= sl["Retire below [%]"] / 100))   # NaN: below
                if below.size:
                    storage = storage[:below[0] + 1]
                sl_years_used = len(storage) / cpy_run
                fig = go.Figure([
                    go.Scatter(x=np.arange(1, len(q_ev) + 1) / 365, y=100 * q_ev, mode="lines",
                               line_color=DEW_AQUA, name="First life: in the car"),
                    go.Scatter(x=ev_years + np.arange(1, len(storage) + 1) / cpy_run,
                               y=100 * storage, mode="lines", line_color=DEW_LEAF,
                               name="Second life: storage"),
                ])
                fig.add_vline(x=ev_years, line_dash="dash", line_color="gray",
                              annotation_text="leaves the car")
                fig.update_layout(title="Capacity over the battery's life", xaxis_title="Years",
                                  yaxis_title="SOH [%]", legend=dict(orientation="h", y=-0.2))
                st.plotly_chart(fig, width="stretch")
                st.caption(f"Car: {km_day:g} km a day for {ev_years} years, one charge a day. "
                           f"Storage: the Physics tab's battery test cycle at {100 * storage_dod:.0f} % depth of "
                           f"discharge, {cpy_run:,.0f} cycles a year, until "
                           f"the second-life years ({second_years}) end or the capacity falls below "
                           f"{sl['Retire below [%]']:.0f} %, the retirement threshold of highest "
                           "NPV (Economics tab)."
                           + (" Car and storage use the NMC field factors (calendar loss ×"
                              f"{EV_FIELD_SCALE['NMC'][0]:g}, cycling loss ×"
                              f"{EV_FIELD_SCALE['NMC'][1]:g}, fitted to a fleet of cars), so they age much more slowly than the "
                              "battery test (Physics tab), which is the laboratory model."
                              if chem in EV_FIELD_SCALE else ""))
            sl_sens = pd.DataFrame({"Case": [n for n, _ in cases],
                                    "Second life minus new LFP [€]": [round(a["NPV [€]"] - b["NPV [€]"])
                                                                      for a, b in compared]})
            st.caption(f"Second-life system cost: €{sl_capex:.0f} per nameplate kWh: the used "
                       f"battery (${repurposed_pack_usd_kwh(q_ev[-1], sl_buy):.0f}/kWh, of which "
                       f"${B2U_REPURPOSING_USD_KWH:.2f} is collection, testing and repackaging, "
                       "NREL B2U; Dong et al. 2023 report "
                       f"${SECOND_LIFE_PACK_RANGE_USD[0]:.0f}–{SECOND_LIFE_PACK_RANGE_USD[1]:.0f}"
                       "/kWh) plus a new inverter, enclosure and installation (NREL system cost "
                       f"minus the BloombergNEF stationary pack price). A new LFP system costs "
                       f"€{new_capex:.0f}/kWh. Both are bought in {sl_start - 1} at NREL's projected "
                       "cost for that year (2025 money, then raised by inflation). In storage, the calendar and cycling losses each go on "
                       "from where the car left them. Each system is retired at its own threshold "
                       f"of highest NPV: second life below {sl['Retire below [%]']:.0f} %, new LFP "
                       f"below {new['Retire below [%]']:.0f} %.")
            r1, r2, r3 = st.columns(3)
            r1.metric("Capacity leaving the car", f"{100 * q_ev[-1]:.1f} %")
            euro7_ok = all(np.isnan(got) or got >= need for need, _, got, _, _ in euro7)
            euro7_call = euro7_verdict(euro7)
            r2.metric("Euro 7 durability", euro7_call,
                      help="; ".join(f"≥{100 * need:.0f} % at day {day:,}: "
                                     + ("beyond the years in the car" if np.isnan(got)
                                        else f"{100 * got:.1f} % (P10–P90 {100 * low:.1f}–{100 * high:.1f} %)")
                                     for need, day, got, low, high in euro7)
                      + ". Met: even the P10 curve meets every limit; not met: even the P90 "
                        "curve misses one; uncertain: the band crosses a limit.")
            r3.metric("Second-life NPV", fmt_eur(sl["NPV [€]"]))
            r4, r5, r6 = st.columns(3)
            r4.metric("New LFP system NPV, same years", fmt_eur(new["NPV [€]"]),
                      help=f"A new LFP storage system (the market standard, €{new_capex:.0f}/kWh) "
                           f"on the same storage cycle ({100 * storage_dod:.0f} % depth) over the second "
                           f"life's {second_years} years, "
                           f"starting in {sl_start}.")
            r5.metric("Second life minus new", fmt_eur(sl["NPV [€]"] - new["NPV [€]"]))
            st.markdown("**Does the answer hold?** Second-life NPV minus the new LFP system's, "
                        "one change at a time:")
            table(sl_sens)
            t_new_kwh = float(new["Table"]["Energy delivered [kWh]"].sum())
            sl_carbon = second_life_carbon(chem, pack_kwh,
                                           km_day * 365 * ev_years * kwh_per_km + earlier_kwh,
                                           float(sl["Table"]["Energy delivered [kWh]"].sum()),
                                           t_new_kwh,
                                           st.session_state.get("grid", GRID_G_CO2_PER_KWH))
            st.markdown("**Carbon footprint per kWh delivered** (cell production and end of life, "
                        "regulation scope; Degen et al. 2024):")
            table(pd.DataFrame({"Case": list(sl_carbon),
                                "g CO2eq per kWh delivered": [round(v, 1) for v in sl_carbon.values()]}))
            st.caption("Sharing the production between both lives divides it over all the energy "
                       "the battery delivers; 50/50 gives each life half of it; the cut-off view "
                       "leaves it with the car, so the second life carries only the repurposing "
                       f"test electricity ({REPURPOSING_KWH_PER_KWH:.2f} kWh per nameplate kWh, "
                       "NREL B2U) at the grid intensity. No allocation rule is settled yet "
                       "(Husmann et al. 2023), so all three are shown. Transport and the new "
                       "inverter and enclosure are not included (no data at cell level).")
            # Both lives on one timeline: the car's charging and resale, then the second life
            resale = usd_to_eur(sl_buy * q_ev[-1] * pack_kwh)          # what the repurposer pays
            car_flows = car_life_cash_flows(ev_years, km_day, kwh_per_km, fast_pct / 100, rte_cell,
                                            home_price, dc_price, resale)
            timeline_df, both = two_life_timeline(car_flows, sl, wacc)
            lca_both = two_life_lca(chem, pack_kwh, both["Energy delivered, car [kWh]"],
                                    both["Energy delivered, second life [kWh]"], rte_cell, rte_cell,
                                    st.session_state.get("grid", GRID_G_CO2_PER_KWH), earlier_kwh)
            price_text = (f"every charge at €{home_price:.3f}/kWh" if one_price else
                          f"home charges at €{home_price:.4f}/kWh (ERSE 2026 BTN simple), DC fast "
                          f"charges at €{dc_price:.2f}/kWh")
            st.markdown("**Both lives: the car, then storage**")
            b1, b2, b3 = st.columns(3)
            b1.metric("Car: charging cost", f"€{both['Charging cost, car [€]']:,.0f}",
                      help=f"Over {int(ev_years)} years, {price_text}, without VAT; energy bought = "
                           "energy delivered / the battery's round-trip efficiency.")
            b2.metric("Both lives: NPV", fmt_eur(both["NPV [€]"]),
                      help="Charging in the car, the resale to the repurposer, the second-life "
                           "purchase and its cash flows, discounted to the start of the car life. "
                           "The pack's own purchase price is not included.")
            b3.metric("Net cost per kWh delivered", f"€{both['Net cost per kWh delivered [€/kWh]']:.3f}",
                      help="Minus the NPV over the discounted energy the battery delivers in both "
                           "lives.")
            table(lca_both[["Life", "Energy delivered [kWh]", "Carbon, regulation scope [g CO2eq/kWh]",
                            "Carbon with losses [g CO2eq/kWh]", "Water [L/kWh]",
                            "Ecotoxicity [g 1,4-DCB eq/kWh]"]])
            st.caption(f"Car: {km_day:g} km a day for {ev_years} years at {kwh_per_km:g} kWh/km, "
                       f"{fast_pct} % of charges DC fast, {price_text}; it leaves the car with "
                       f"{100 * q_ev[-1]:.1f} % and is sold to a repurposer for €{resale:,.0f} (NREL "
                       "B2U price). Each life carries a share of making and recycling the battery in "
                       "proportion to its energy (Degen et al. 2024), its own battery losses at the "
                       "grid intensity, and the second life the repurposing test electricity. The "
                       "pack's purchase price is not included (no sourced price for an EV pack).")
            with st.expander("Both lives, year by year"):
                st.dataframe(timeline_df.round(0), width="stretch", hide_index=True)
            second = {"ev_years": int(ev_years), "km_day": km_day, "fast_pct": fast_pct,
                      "kwh_per_km": kwh_per_km, "price_text": price_text, "resale": resale,
                      "both": both, "car_flows": car_flows, "lca_both": lca_both,
                      "capacity_left": float(q_ev[-1]),
                      "euro7_ok": euro7_ok, "euro7_verdict": euro7_call,
                      "buy_usd_kwh_left": sl_buy, "repurposing_usd_kwh": B2U_REPURPOSING_USD_KWH,
                      "pack_usd_kwh": repurposed_pack_usd_kwh(q_ev[-1], sl_buy), "capex": sl_capex,
                      "years": int(second_years), "start_year": sl_start, "dod": storage_dod,
                      "npv": sl["NPV [€]"],
                      "new_capex": new_capex, "sensitivity": sl_sens, "carbon": sl_carbon,
                      "npv_new": new["NPV [€]"], "eol": sl["Retire below [%]"],
                      "eol_new": new["Retire below [%]"],
                      "co2_t": pack_kwh * production_factors("LFP")["gwp"] / 1000}
            r6.metric("New LFP cells avoided", f"{second['co2_t']:.1f} t CO2eq",
                      help="The cells the new LFP system would need (Degen et al. 2024, per kWh "
                           "of capacity).")
            if not math.isfinite(sl["SOH at start [%]"]):
                st.caption(f"The battery leaves the car below {MIN_SOH:.0f} % capacity, so it has "
                           "nothing left for a second life.")

        st.info(f"**{TEA_STATEMENT}.** The report documents goal and scope, technical analysis, "
                "economic analysis (cash flows by year), the LCA results, sensitivity analysis and "
                "a combined interpretation for this run, with an abstract that explains the result.")
        report_prices = ({"site": site["text"], "site_basis": site["basis"], "home": site["home"]}
                         if site else
                         None if arb is None else {
            "source": price_source, "first": daily["date"].min(), "last": daily["date"].max(),
            "days": len(daily), "days_used": arb["days_used"],
            "profitable_days": arb["profitable_days"], "backcast": backcast})
        # The TEA report includes the LCA of this run, which the Environment tab sets up, so its
        # download buttons are added to this place after that tab (see the end of the script).
        tea_report_slot = st.container()
    return {k: v for k, v in locals().items() if k in ("arb", "arb_market", "arbitrage_inputs",
        "fee_case", "new", "price_file", "price_source", "report_prices", "retire_pct",
        "retire_table", "rte", "second", "sens", "site", "sl", "sl_years_used", "tea",
        "tea_inputs", "tea_report_slot", "use_case_econ", "years")}


def render_tea_report(*, chem, fee_case=None, lca_args=None, report_prices=None, retire_table=None,
                         run_info, second=None, sens=None, soh_run, tea=None, tea_inputs=None,
                         tea_report_slot=None, **_):
    """TEA report downloads (in the Economics tab), with the LCA of the TEA's own battery."""
    with tea_report_slot:
        # the TEA's own battery, curve, depth and pace (they differ from the storage cycle of the
        # Environment tab for a home or business battery, or when the days to cycle are chosen)
        tea_curve = tea_inputs["soh_curve"]
        run_tea = dict(run_info, cycles_to_80=cycles_to_80(tea_curve, soh_run),
                       cycles_to_80_p10_p90=tuple(cycles_to_80(c, soh_run)
                                                  for c in life_quantiles(tea_curve, chem)),
                       storage_dod=tea_inputs["dod"])
        lca_for_tea = lca_results(chem, tea_inputs["capacity_kwh"], tea_curve, "stationary",
                                  **dict(lca_args, dod=tea_inputs["dod"],
                                         cycles_per_year=tea_inputs["cycles_per_year"]))["ind"]
        tea_report = partial(build_tea_report, chem, run_tea, tea_inputs, report_prices, fee_case,
                             lca_for_tea, tea=tea, sens=sens, retirement=retire_table,
                             second=second)
        t1, t2 = st.columns(2)
        t1.download_button("📄 Download TEA report (PDF)", tea_report,
                           f"TEA_{chem}.pdf", "application/pdf", width="stretch")
        t2.download_button("📝 Download TEA report (Word)", partial(tea_report, fmt="docx"),
                           f"TEA_{chem}.docx", DOCX_MIME, width="stretch")
        st.caption("The LCA results in this report are for the battery and storage cycle of "
                   "this TEA (stationary use).")
    return {k: v for k, v in locals().items() if k in ("lca_for_tea",)}
