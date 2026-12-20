"""Report: a techno-economic assessment following the framework of ISO/TS 14076:2025.

build_tea_report() fills the phases of ISO/TS 14076 (clause 6) with the results of one
dashboard run, after an abstract:
  1. Goal and scope definition      (6.2)
  2. Technical analysis             (6.3)
  3. Economic analysis              (6.4; life-cycle costing as in IEC 60300-3-3 and
                                     ISO 15686-5)
  4. Life cycle assessment          (6.5; summary of the screening LCA)
  5. Sensitivity analysis           (6.6)
  6. Interpretation (TEA with LCA)  (6.7)
  7. Documentation                  (7)
Only the published contents of these standards were available; the report follows their
structure but conformity has not been checked, and the study has not been reviewed.
"""
import math

from . import __version__
from .ageing import LIFE_LOG_SD, MIN_SOH, cycles_to
from .chemistry import CHEMISTRIES
from .economics import (BNEF_STATIONARY_PACK_USD_KWH, GRID_FEE_EXEMPT_UNTIL, LAZARD_WACC,
                        PNNL_RTE_NO_AUX, PNNL_RTE_WITH_AUX, POWER_CONVERSION_RTE, TAX_LOSS_CAP,
                        best_retirement, calculate_tea, inflation_text, npv_draws,
                        price_year_cases, sensitivity, tea_documentation, with_defaults)
from .environment import CFB_KEY, CFB_USE_KEY, ECOTOX_KEY, WATER_KEY
import numpy as np
from matplotlib.figure import Figure

from .report_doc import BLUE, GREY, Report, capacity_figure, fmt_eur, fmt_number as _n, setting_rows

STATEMENT = ("A techno-economic assessment following the framework of ISO/TS 14076:2025, "
             "not critically reviewed")

REFERENCES = [
    "ISO/TS 14076:2025. Environmental management - Environmental techno-economic assessment - "
    "Principles, requirements and guidance.",
    "IEC 60300-3-3:2017. Dependability management - Part 3-3: Application guide - Life cycle "
    "costing.",
    "ISO 15686-5:2017. Buildings and constructed assets - Service life planning - Part 5: "
    "Life-cycle costing.",
    "IEC 62933-2-1. Electrical energy storage (EES) systems - Part 2-1: Unit parameters and "
    "testing methods - General specification.",
    "Cole W., Ramasamy V., Olmez Turan M. (2025). Cost Projections for Utility-Scale Battery "
    "Storage: 2025 Update. NREL/TP-6A40-93281.",
    "Benchmark Mineral Intelligence (2025). Lithium Ion Battery Cell Price Assessment, June 2025.",
    "Keiner D. et al. (2026). Sodium-ion battery cost projections and their impact on the global "
    "energy system transition until 2050. Journal of Energy Storage 146, 119861.",
    "BloombergNEF (2025). Battery price survey, December 2025.",
    "Lazard (2021). Lazard's Levelized Cost of Storage Analysis, version 7.0.",
    "Steffen B. (2020). Estimating the cost of capital for renewable energy projects. Energy "
    "Economics 88, 104783.",
    "Viswanathan V. et al. (2018). Snohomish PUD MESA-1: An assessment of battery technical "
    "performance. PNNL-27237.",
    "Schimpe M. et al. (2018). Energy efficiency evaluation of a stationary lithium-ion battery "
    "container storage system. Applied Energy 210, 211-229.",
    "Dong Q. et al. (2023). Cost, energy, and carbon footprint benefits of second-life electric "
    "vehicle battery use. iScience 26, 107195.",
    "NREL (2020). Battery Second-Use Repurposing Cost Calculator, June 2020 version.",
    "Regulation (EU) 2024/1257 (Euro 7), Article 14 and Annex II: battery durability.",
    "OMIE. Day-ahead market, hourly marginal prices of the Portuguese zone.",
    "Husmann J., Ali A.-R., Cerdas F., Herrmann C. (2023). The influence of stakeholder "
    "perspectives on the end-of-life allocation in the life cycle assessment of lithium-ion "
    "batteries. Frontiers in Sustainability 4, 1163207. doi:10.3389/frsus.2023.1163207.",
    "Mohamed A., Rigo-Mariani R., Debusschere V., Pin L. (2024). Operational planning strategies "
    "to mitigate price uncertainty in day-ahead market for a battery energy system. IEEE Access "
    "12, 85388-85399. doi:10.1109/ACCESS.2024.3415811.",
    "ERSE (2025). Regulamento Tarifário do setor elétrico (Regulamento n.º 1218/2025), art. 56; "
    "Diretiva n.º 10/2025; Orientação n.º 1/2026.",
    "EY (2025). Tax Alert: Proposta de Lei do Orçamento do Estado para 2026.",
    "PwC Worldwide Tax Summaries. Portugal: Corporate - Deductions (reviewed 24 July 2026).",
    "Ordem dos Contabilistas Certificados (2023). Amortização e depreciação, parecer PT27497.",
]


_eur = fmt_eur


LABELS = {"capex_eur_kwh": "System cost, CAPEX (€/kWh)", "capacity_kwh": "Pack size (kWh)",
          "electricity_price_eur_kwh": "Mean buying price (€/kWh, 2025)",
          "spread_eur_kwh": "Mean spread, selling - buying (€/kWh, 2025)",
          "round_trip_eff": "Round-trip efficiency", "dod": "Depth of discharge",
          "cycles_per_year": "Cycles per year", "years": "Project lifetime (years)",
          "wacc_nominal": "Discount rate, nominal", "om_eur_kwh_yr": "O&M (€/kWh per year)",
          "warranty_pct_capex": "Warranty (share of CAPEX per year)",
          "grid_fee_eur_kwh_and_eur_kw_day_from_2030":
              "Grid fees from 2030 (€/kWh, €/kW per day)",
          "income_tax_rate": "Corporate income tax (IRC)",
          "tax_depreciation_rate": "Tax depreciation rate (per year)",
          "tax_loss_cap": "Tax losses: share of taxable income they can offset",
          "retire_below": "Retirement threshold (capacity)",
          "inflation": "Inflation (prices, O&M, grid fees)",
          "write_off_at_retirement": "Book value written off at retirement",
          "irc_surcharges": "IRC surcharges (state, municipal)",
          "disposal_cost": "Disposal cost (€)",
          "fixed_savings_eur_yr": "Peak-hour power charge avoided (€/year, 2025)",
          "reserve_income_eur_yr": "Secondary reserve (aFRR) band income (€/year, 2025)"}


def _value(v):
    """An input as text: rates by year as '2026: 19 %; ...', pairs as 'a, b', yes/no."""
    if isinstance(v, dict):
        return "; ".join(f"{k}: {100 * x:g} %" for k, x in v.items())
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if isinstance(v, tuple):
        return ", ".join(_value(x) for x in v)
    return f"{v:.4g}" if isinstance(v, float) else str(v)


def efficiency_text(rte, rte_cell=None):
    """Which round-trip efficiency the TEA uses, and why (for the report)."""
    text = (f"<b>Round-trip efficiency used: the whole system, {100 * rte:.1f} %.</b> The TEA "
            "uses the efficiency at the grid connection, as IEC 62933-2-1 defines it, because "
            "that is where the money changes hands: the battery buys and sells energy at the "
            "meter, so every loss between the meter and the cells costs money - the power "
            "conversion system (inverter, transformer), the auxiliary loads (cooling, battery "
            "management) and standby during rests. The simulated efficiency is that of the "
            "cell alone")
    if rte_cell is not None:
        default = round(min(max(rte_cell * POWER_CONVERSION_RTE, 0.5), 0.98), 2)
        text += (f" ({100 * rte_cell:.1f} %), so it is multiplied by "
                 f"{100 * PNNL_RTE_WITH_AUX:g}/{100 * PNNL_RTE_NO_AUX:g} = "
                 f"{POWER_CONVERSION_RTE:.3f}")
        if abs(rte - default) > 0.005:
            text += f" (the default would be {100 * default:.0f} %; the value used was set by hand)"
    else:
        text += (f"; the default multiplies it by {100 * PNNL_RTE_WITH_AUX:g}/"
                 f"{100 * PNNL_RTE_NO_AUX:g} = {POWER_CONVERSION_RTE:.3f}")
    return text + (f": PNNL measured {100 * PNNL_RTE_WITH_AUX:g} % with and "
                   f"{100 * PNNL_RTE_NO_AUX:g} % without auxiliary loads and rests on a 1 MW "
                   "battery at 1C (PNNL-27237, Table 2.2). The screening LCA of the same run uses "
                   "the cell efficiency instead: its system boundary is the battery, so it counts "
                   "only the battery's own losses.")


def build_tea_report(chemistry, run, tea_inputs, prices, fee_case, lca_ind=None, fmt="pdf",
                     tea=None, sens=None, retirement=None, second=None):
    """Return the TEA report as PDF bytes (fmt="pdf") or Word bytes (fmt="docx").

    run: settings and simulated values of the dashboard run (as for the LCA report).
    tea_inputs: the inputs of calculate_tea (including soh_curve).
    prices: dict with source, first, last, days, days_used, profitable_days
            (None if fixed prices were used).
    lca_ind: LCA indicators of the same run (lca_report.lca_results(...)["ind"]), or None.
    tea, sens: calculate_tea(**tea_inputs) and sensitivity(tea_inputs), if already computed.
    retirement: the best_retirement table (NPV of each threshold), if already computed.
    run may hold rte_cell (simulated cell efficiency), used to explain the efficiency.
    second: the dashboard's second-life results (dict, see dashboard/economics.py), or
    None."""
    c = CHEMISTRIES[chemistry]
    i = with_defaults(tea_inputs)
    site = (prices or {}).get("site")                  # a home or business battery (site.py)
    home = bool((prices or {}).get("home"))
    purpose = ("PV self-consumption at a home" if site and home else
               "time-of-use shifting with PV at a business" if site else "energy arbitrage")
    doc_params = tea_documentation(i, chemistry, prices.get("source") if prices else None,
                                   run.get("start_soh", 1.0),
                                   (prices or {}).get("site_basis"))
    if tea is None:
        tea = calculate_tea(**i)
    if sens is None:
        sens = sensitivity(i, base_npv=tea["NPV [€]"])
    if retirement is None:
        retirement, _ = best_retirement(i)
    table = tea["Table"]
    retire = i["retire_below"]
    best_pct = float(retirement.loc[retirement["NPV [€]"].idxmax(), "Retire below [%]"])
    at_optimum = abs(best_pct - 100 * retire) < 1e-6
    eol_basis = ("the threshold with the highest NPV, section 3.5" if at_optimum else
                 f"a set threshold; the highest NPV would be at {best_pct:.0f} %, section 3.5")
    cycles_to_eol = cycles_to(i["soh_curve"], retire)      # first cycle below, 1-based
    eol_text = (_n(cycles_to_eol) if math.isfinite(cycles_to_eol)
                else f"more than the modelled ({len(i['soh_curve']):,})")
    rte, dod, cpy = i["round_trip_eff"], i["dod"], i["cycles_per_year"]
    buy, sell = i["electricity_price"], i["electricity_price"] + i["spread"]
    margin = sell - buy / rte                       # € per kWh delivered (2025 prices)
    capex_kwh = i["capex_eur_kwh"]
    breakeven = capex_kwh / (margin * dod) if margin > 0 else None
    retired = tea["Retired in year"]
    npv, irr, lcos = tea["NPV [€]"], tea["IRR [%]"], tea["LCOS [€/kWh]"]
    pack = i["capacity_kwh"]
    energy = table["Energy delivered [kWh]"].sum()
    tax_total, fees_total = table["Income tax [€]"].sum(), table["Grid fees [€]"].sum()
    start_year, years = i["start_year"], int(i["years"])
    end_year = start_year + years - 1

    doc = Report(f"TEA - {chemistry}", STATEMENT)
    doc.h1(f"Techno-economic assessment of a battery for {purpose}: {c['label']}")
    doc.intro(" (section 7)")

    # Abstract ------------------------------------------------------------------------
    doc.h1("Abstract")
    verdict = ("positive" if npv > 0 else "negative")
    use_text = (f"stores the surplus of a home's PV for the evening, lowering the electricity "
                f"bill (one cycle a day at {100 * dod:.0f} % mean depth)" if site and home else
                "stores PV surplus and off-peak grid energy for the peak hours of a business, "
                f"lowering the electricity bill (one cycle a day at {100 * dod:.0f} % mean depth)"
                if site else
                "buys electricity on the Portuguese day-ahead market in the cheapest hours of "
                f"each day and sells it in the dearest hours, {cpy:,.0f} cycles a year")
    doc.p(
        f"A {pack:g} kWh {chemistry} battery {use_text}, from {start_year}. Its capacity fade comes from a physics "
        "model combined with empirical ageing models fitted to published cell tests; it is "
        f"retired when its capacity falls below {100 * retire:.0f} % ({eol_basis}), which "
        f"happens in year {retired if retired else 'n/a (not within the project)'}. "
        + ("The screening LCA uses the same end of life. " if lca_ind else "")
        + "With a sourced system "
        f"cost of {_eur(capex_kwh)}/kWh ({_eur(tea['CAPEX [€]'])}), the net present value at "
        f"a {100 * i['wacc']:.1f} % discount rate is <b>{_eur(npv)}</b> "
        f"({verdict}); the levelised cost of storage is {_eur(lcos, 3)} per kWh delivered "
        "and the internal rate of return "
        f"{'%.1f %%' % irr if math.isfinite(irr) else 'is not defined'}.")
    if site:
        doc.p(
            "<b>Context: where the money comes from.</b> The battery earns the bill saving. "
            f"Each kWh it stores is worth a mean of {_eur(1000 * buy)}/MWh (the PV sale forgone "
            "or the off-peak price) and each kWh it delivers avoids a mean of "
            f"{_eur(1000 * sell)}/MWh of grid purchases (2025 money, without VAT); after the "
            f"round-trip losses ({100 * rte:.0f} % efficiency) it earns {_eur(margin, 3)} per "
            "kWh delivered"
            + (f", plus {_eur(i['fixed_savings_eur_yr'])} a year of peak-hour power charge"
               if i["fixed_savings_eur_yr"] > 0 else "")
            + ". Recovering the system cost from the energy saving alone, without discounting, "
            f"operation or tax, would take about {_n(breakeven)} cycles; the battery first falls "
            f"below {100 * retire:.0f} % capacity in cycle {eol_text}. The system cost is NREL's "
            "utility-scale cost unless set by hand; a home or business system usually costs "
            "more per kWh.")
    else:
        doc.p(
            "<b>Context: why the NPV of battery arbitrage is often negative.</b> (1) The margin "
            f"per cycle is small compared with the investment. In this run the daily cycle buys "
            f"at a mean of {_eur(1000 * buy)}/MWh and sells at {_eur(1000 * sell)}/MWh; after "
            f"the round-trip losses ({100 * rte:.0f} % efficiency) it earns {_eur(margin, 3)} per "
            f"kWh delivered. Recovering the system cost alone, without discounting, operation or "
            f"tax, would take about {_n(breakeven)} cycles. (2) The battery does not last "
            f"that long: it first falls below {100 * retire:.0f} % capacity in cycle "
            f"{eol_text}, and the "
            "energy it can sell shrinks as it fades. (3) The investment is paid at the start and "
            "the income arrives over years, so discounting lowers the value of the income. "
            "(4) Losses in the cell, inverter and auxiliary systems (PNNL measured "
            f"{100 * PNNL_RTE_WITH_AUX:g} % at the grid against {100 * PNNL_RTE_NO_AUX:g} % without "
            "auxiliaries) mean that more energy is bought than sold. "
            "(5) Arbitrage is only one of several revenue streams: in Lazard's 2021 California "
            "case study, a standalone battery with a 23.7 % project IRR earned only $747 of its "
            "$2,771/kW revenue from energy arbitrage, the rest from resource adequacy (capacity), "
            "frequency regulation and reserves. Commercial projects therefore stack services; "
            + (f"here the battery also earns {_eur(i['reserve_income_eur_yr'])} a year (2025 "
               "money) from the secondary reserve band (aFRR), without the energy or wear of "
               "its activation." if i["reserve_income_eur_yr"] > 0 else
               "this assessment values arbitrage alone, so it is a lower bound for a real "
               "project."))
    doc.p(
        "Cell, inverter and installation costs fall quickly (BloombergNEF: stationary packs at "
        f"${BNEF_STATIONARY_PACK_USD_KWH:g}/kWh in 2025), so results depend strongly on the "
        "year of the cost data. "
        "Every input, its source and the remaining assumptions are listed in section 7.",
        "small")

    # 1 Goal and scope ----------------------------------------------------------------
    doc.h1("1. Goal and scope definition (ISO/TS 14076, 6.2)")
    doc.h2("1.1 Goal")
    doc.p(
        "<b>Intended application:</b> estimate the profitability and cost of stored energy of "
        f"the simulated battery in {purpose}, and show which inputs drive them. "
        "<b>Intended audience:</b> the project team and supervisors. <b>Level:</b> a "
        "pre-feasibility study, which shows whether a project is worth a detailed study, with "
        "the range of outcomes in section 5. It is not fit to commit money: that needs the "
        "project's own quotes, the warranty of the product bought, a price outlook and an "
        "independent review. It is not fit for public comparisons either: that needs a "
        "critical review.")
    doc.h2("1.2 Basis of production, functional unit and reference flow")
    doc.p(
        f"<b>Basis of production (ISO/TS 14076, 4.3):</b> one battery system of {pack:g} kWh "
        f"usable energy, charging at {run['c_charge']:g}C and discharging at "
        f"{run['c_discharge']:g}C, {cpy:,.0f} cycles a year. <b>Functional unit:</b> 1 kWh of "
        "energy delivered over the service life, the same as in the screening LCA. "
        f"<b>Reference flow:</b> {_n(energy)} kWh delivered over the project "
        f"({start_year}-{end_year}) by one system.")
    doc.h2("1.3 System boundary and time horizon")
    doc.table([
        ["Element", "Included?", "How"],
        ["Battery system (cells, power electronics, enclosure, installation)", "Yes",
         "System cost, NREL 2025 + Benchmark cell prices"],
        ["Electricity bought and sold", "Yes", "OMIE day-ahead prices, Portugal"],
        ["Operation and maintenance, warranty", "Yes", "Lazard LCOS 7.0"],
        ["Grid access tariffs and system charges", "Yes",
         f"ERSE: exempt until {GRID_FEE_EXEMPT_UNTIL}; afterwards: {fee_case}"],
        ["Corporate income tax", "Yes", "IRC rates of the 2026 State Budget, PwC deductions"],
        ["Capacity fade, retirement", "Yes", "Physics and ageing models (section 2)"],
        ["Ancillary services, capacity payments, intraday trading", "No", "Not modelled"],
        ["Disposal or recycling cost or value", "No",
         "The producer takes the battery back free of charge (Regulation (EU) 2023/1542, "
         "art. 61(1))"],
        ["Financing structure (debt and equity separately)", "No",
         "One discount rate for the whole project"],
    ], [6.5, 2.2, 7.8], caption="System boundary: what the assessment includes and how.")
    doc.p(
        f"Time horizon: {years} years ({start_year}-{end_year}). Currency: "
        "nominal euro; 2025 prices (also the CAPEX and O&M of a system bought later) rise with Banco de Portugal's inflation projections "
        f"({inflation_text()}; Boletim Económico June 2026), then "
        f"{100 * i['inflation']:g} % a year (ECB target), and are discounted at a nominal rate "
        "(ISO 15686-5).", "small")

    # 2 Technical analysis -------------------------------------------------------------
    doc.h1("2. Technical analysis (ISO/TS 14076, 6.3)")
    doc.table([
        ["Quantity", "Value", "Source"],
        ["Chemistry", c["label"], "Setting"],
        ["Physics model", run["model"], "PyBaMM (Sulzer et al. 2021)"],
        ["Battery at the start", "new" if run.get("start_soh", 1.0) >= 1 else
         f"used, {100 * run['start_soh']:.0f} % capacity (all curves start there)", "Setting"],
        *setting_rows(run),
        ["Cell capacity / energy",
         f"{_n(run['cell_capacity_ah'], 2)} Ah / {_n(run['cell_energy_wh'], 2)} Wh",
         "Simulated"],
        ["Ambient / cycling temperature, cooling",
         f"{run['ambient_c']:g} / {run['cycling_c']:g} °C, {run['cooling']}", "Setting"],
        ["Mean cell temperature while cycling", f"{_n(run['mean_cell_temp'], 1)} °C",
         "Simulated"],
        ["Cycles to 80 % capacity (this TEA's cycle)", _n(run["cycles_to_80"]) + (f" (P10–P90 {_n(run['cycles_to_80_p10_p90'][0], 0)}–{_n(run['cycles_to_80_p10_p90'][1], 0)})"
            if run.get("cycles_to_80_p10_p90") else "") if run["cycles_to_80"] == run["cycles_to_80"]
         else "already below 80 % when bought",
         "Empirical ageing model; P10–P90 from its error on the fitted data"],
        [f"Cycles to {100 * retire:.0f} % (retirement)", eol_text, "Empirical ageing model"],
        ["Depth of discharge", f"{100 * dod:.0f} %",
         "Storage cycle: the simulated test cycle at this depth"],
        ["Round-trip efficiency (whole system)", f"{100 * rte:.1f} %",
         f"{doc_params['parameters']['round_trip_eff'][1]}; IEC 62933-2-1 definition"],
    ], [5.5, 4.5, 6.5], caption="Technical inputs and simulated values of this run.")
    if site:
        doc.p(f"<b>Dispatch.</b> {site}")
    elif prices:
        doc.p(
            f"<b>Dispatch.</b> For each day of the OMIE price file ({prices['source']}, "
            f"{prices['first']} to {prices['last']}, {prices['days']} days), the battery finds "
            "its best single cycle with perfect foresight of that day: it charges in the "
            "cheapest hours before some hour and discharges in the dearest hours after it. It "
            f"uses the {prices['days_used']} best days; {prices['profitable_days']} days are "
            f"profitable. Mean buying price {_eur(1000 * buy)}/MWh, selling price "
            f"{_eur(1000 * sell)}/MWh, margin {_eur(margin, 3)} per kWh delivered."
            + (f" Perfect foresight makes this an upper bound. Planning each day on the "
               f"previous day's prices instead (no forecast, a lower bound; the back-casting "
               f"baseline of Mohamed et al. 2024) gives a spread of "
               f"{_eur(1000 * prices['backcast']['spread'])}/MWh and an NPV of "
               f"{_eur(prices['backcast']['npv'])}; a real day-ahead bid lies in between."
               if prices.get("backcast") else ""))
    else:
        doc.p("<b>Dispatch.</b> No hourly price file was available: a fixed buying price of "
              f"{_eur(buy, 3)}/kWh and selling price of {_eur(sell, 3)}/kWh were used "
              "(assumptions).")
    doc.p(efficiency_text(rte, run.get("rte_cell")))
    doc.figure(capacity_figure(i["soh_curve"], cpy, years, retire,
                               f"retirement threshold ({100 * retire:.0f} %)"),
               f"Capacity of the battery over the project, from its empirical ageing model on "
               f"the storage cycle ({100 * dod:.0f} % depth, {cpy:,.0f} cycles a year)"
               + (f", starting from the used battery's {100 * run['start_soh']:.0f} %"
                  if run.get("start_soh", 1.0) < 1 else "")
               + ". The battery is retired at its first cycle below the dashed line.")

    # 3 Economic analysis --------------------------------------------------------------
    doc.h1("3. Economic analysis (ISO/TS 14076, 6.4)")
    doc.h2("3.1 Method")
    doc.p(
        "Life-cycle costing with a cost breakdown into acquisition (CAPEX, year 0), operation "
        "(charging energy, grid fees), maintenance (O&amp;M and warranty) and income tax "
        "(IEC 60300-3-3). Yearly cash flow = revenue - charging cost - O&amp;M - grid fees - "
        "tax; net present value = sum over the years of cash flow / (1 + r)^year. Tax "
        "= rate x (EBITDA - depreciation - losses carried forward, at most "
        f"{100 * TAX_LOSS_CAP:.0f} % of the year's taxable income). LCOS (before tax) = "
        "discounted life-cycle costs / discounted kWh delivered. The battery is retired at its "
        f"first cycle below {100 * retire:.0f} % capacity ({eol_basis}); afterwards it earns "
        "and costs nothing, and its remaining book value is written off. This threshold is "
        "also the end of service life of the screening LCA, so both share one functional unit.")
    doc.h2("3.2 Inputs")
    rows = [["Parameter", "Value", "Source or status"]]
    for name, (value, source) in doc_params["parameters"].items():
        rows.append([LABELS.get(name, name.replace("_", " ")), _value(value), source])
    doc.table(rows, [5, 3.5, 8], caption="Economic inputs, with their source or status.")
    doc.h2("3.3 Cash flows by year (nominal €)")
    show = table[(table["Energy delivered [kWh]"] > 0) | (table["Year"] <= 1)]
    rows = [["Year", "Energy out (kWh)", "Revenue", "Charging", "O&amp;M", "Grid fees",
             "Tax", "Cash flow"]]
    rows.append(["0 (CAPEX)", "", "", "", "", "", "", _eur(-tea["CAPEX [€]"])])
    for _, r in show.iterrows():
        rows.append([f"{int(r['Year'])} ({int(r['Calendar year'])})",
                     _n(r["Energy delivered [kWh]"]), _eur(r["Revenue [€]"]),
                     _eur(r["Charging cost [€]"]), _eur(r["O&M and warranty [€]"]),
                     _eur(r["Grid fees [€]"]), _eur(r["Income tax [€]"]),
                     _eur(r["Cash flow [€]"])])
    rows.append(["Total", _n(energy), _eur(table["Revenue [€]"].sum()),
                 _eur(table["Charging cost [€]"].sum()),
                 _eur(table["O&M and warranty [€]"].sum()), _eur(fees_total),
                 _eur(tax_total), _eur(tea["Cash flow [€]"].sum())])
    doc.table(rows, [2.4, 2.2, 1.9, 1.9, 1.8, 1.8, 1.6, 2.4], caption="Cash flows by year (nominal euro): energy delivered, revenue, costs, tax and the year's cash flow.")
    disc = tea["Cash flow [€]"] / (1 + i["wacc"]) ** np.arange(years + 1)
    fig = Figure(figsize=(7, 2.8))
    ax = fig.subplots()
    ax.bar(np.arange(years + 1), disc, color=BLUE, label="discounted cash flow of the year")
    ax.plot(np.arange(years + 1), np.cumsum(disc), color="black", marker="o", ms=3,
            label="cumulative (the NPV at the last year)")
    ax.axhline(0, color=GREY, lw=0.8)
    ax.set(xlabel="Year (0 = investment)", ylabel="€")
    ax.legend(frameon=False, fontsize=8)
    ax.grid(alpha=0.3)
    doc.figure(fig, f"Discounted cash flows at {100 * i['wacc']:.1f} %: year 0 is the investment; "
               "the line ends at the net present value. Where it crosses zero, the battery has "
               "paid for itself.")
    if retired:
        doc.p(f"Years after {start_year + retired - 1} are zero: the battery is retired in year "
              f"{retired}.", "small")
    doc.h2("3.4 Results")
    doc.table([
        ["Indicator", "Value"],
        ["Investment (CAPEX)", _eur(tea["CAPEX [€]"])],
        ["Net present value (after tax)", _eur(npv)],
        ["Internal rate of return", f"{irr:.1f} %" if math.isfinite(irr) else "not defined"],
        ["Discounted payback", f"{tea['Discounted payback [years]']:.0f} years"
         if math.isfinite(tea["Discounted payback [years]"]) else "not within the project"],
        ["Levelised cost of storage (before tax)", f"{_eur(lcos, 3)}/kWh"],
        ["Retired in year", str(retired) if retired else "not within the project"],
        ["Income tax paid / grid fees paid", f"{_eur(tax_total)} / {_eur(fees_total)}"],
        ["Break-even cycles for CAPEX alone (undiscounted)", _n(breakeven)],
    ], [9, 7.5], caption="Results of the techno-economic assessment.")
    doc.h2("3.5 End of life: NPV of each retirement threshold")
    doc.p("A retired battery earns nothing and costs nothing, and it has no resale value, so it "
          "pays to keep it while one more year of use covers that year's operating costs "
          "(O&amp;M, warranty, grid fees). The program tries the thresholds below and retires "
          "the battery at the one with the highest NPV (idea: Thelen et al. 2023, who chose the "
          f"retirement of each cell from its predicted capacity curve). The ageing data end at "
          f"{MIN_SOH:.0f} %, so lower thresholds cannot be assessed.")
    rows = [["Retire below", "NPV", "Retired in year", "LCOS (€/kWh)", ""]]
    for _, r in retirement.iterrows():
        year = r["Retired in year"]
        rows.append([f"{r['Retire below [%]']:.0f} %", _eur(r["NPV [€]"]),
                     "not within the project" if year is None or year != year else f"{year:.0f}",
                     _eur(r["LCOS [€/kWh]"], 3),
                     "used" if abs(r["Retire below [%]"] - 100 * retire) < 1e-6 else ""])
    doc.table(rows, [3, 3.5, 3.8, 3.2, 3], caption="Net present value for each retirement threshold; the one used is marked.")

    if second:
        d = second
        doc.h2("3.6 Second life: the battery after a first life in a car")
        doc.p(
            f"The same battery first spends {d['ev_years']} years in a car ({_n(d['km_day'])} "
            f"km a day, {_n(d['km_day'] * 365 * d['ev_years'])} km, "
            f"{_n(d.get('fast_pct', 0))} % of charges DC fast) and leaves it with "
            f"{100 * d['capacity_left']:.1f} % of its capacity "
            f"(Euro 7 durability {d.get('euro7_verdict', 'met' if d['euro7_ok'] else 'not met')}, "
            "judged on the P10–P90 band of the capacity). It is then bought "
            f"for ${d['buy_usd_kwh_left']:.2f} per kWh it still holds and repurposed for "
            f"${d['repurposing_usd_kwh']:.2f} per nameplate kWh (collection, testing, labour, "
            "facility and warranty; NREL B2U calculator, June 2020, at its defaults): "
            f"${d['pack_usd_kwh']:.0f} per nameplate kWh in all (Dong et al. 2023 report "
            "$44-180/kWh). A new inverter, enclosure and installation are added. In storage, its "
            "calendar and cycling losses each go on from where the car left them. It is compared "
            "with what a buyer would otherwise install: a new LFP storage system (the market "
            "standard) on the same storage cycle "
            f"({100 * d.get('dod', 1.0):.0f} % depth of discharge) over the same years. Each is "
            "retired at its own threshold of highest NPV, the end-of-life rule of this report: "
            f"the second life below {d['eol']:.0f} %, the new system below "
            f"{d['eol_new']:.0f} % capacity.")
        doc.table([
            ["", "Second life", "New LFP system"],
            [f"System cost (€ per nameplate kWh, bought in {d['start_year'] - 1}, 2025 money)", _eur(d["capex"]), _eur(d["new_capex"])],
            [f"NPV over {d['years']} years from {d['start_year']}", _eur(d["npv"]),
             _eur(d["npv_new"])],
            ["Cell production (t CO2eq, Degen et al. 2024)", "0 (made for the car)",
             _n(d["co2_t"], 1)],
        ], [7, 4.75, 4.75], caption="Second life of the car's battery against a new LFP storage system over the same years.")
        doc.p(f"Second life is {_eur(abs(d['npv'] - d['npv_new']))} "
              f"{'better' if d['npv'] >= d['npv_new'] else 'worse'} than a new system. The "
              "repurposed battery replaces only the pack; the inverter, enclosure and "
              "installation, most of the system cost, are needed either way.")
        if "sensitivity" in d:
            doc.p("Second-life NPV minus the new LFP system's, one change at a time:", "small")
            doc.table([["Case", "Second life minus new LFP"]]
                      + [[r.Case, _eur(r[2])] for r in d["sensitivity"].itertuples()], [11, 5.5], caption="Second-life NPV minus the new LFP system's, one change at a time.")
        if "carbon" in d:
            doc.p("Carbon footprint, regulation scope (cell production and end of life; "
                  "Degen et al. 2024), per kWh delivered. Sharing the production between both "
                  "lives divides it over all the energy the battery delivers; 50/50 gives each "
                  "life half of it; the cut-off view leaves it with the car, so the second life "
                  "carries only the repurposing test electricity (NREL B2U). No allocation rule "
                  "is settled yet (Husmann et al. 2023).", "small")
            doc.table([["Case", "g CO2eq/kWh"]]
                      + [[k, _n(v, 1)] for k, v in d["carbon"].items()], [11, 5.5], caption="Carbon footprint per kWh delivered for the battery's two lives and the new LFP alternative.")
        if "both" in d:
            b = d["both"]
            doc.h2("3.7 Both lives: the car, then storage")
            doc.p(
                f"Over its {d['ev_years']} years in the car the battery delivers "
                f"{_n(b['Energy delivered, car [kWh]'])} kWh ({_n(d['km_day'])} km a day at "
                f"{d['kwh_per_km']:g} kWh/km, {_n(d.get('fast_pct', 0))} % of charges DC fast). "
                f"Charging it costs {_eur(b['Charging cost, car [€]'])} ({d['price_text']}; "
                "without VAT; the energy bought is the energy delivered divided by the battery's "
                "round-trip efficiency, charger losses not included). At the end the repurposer "
                f"pays {_eur(d['resale'])} for it (NREL B2U price, 2025 money), and in its second "
                f"life it delivers {_n(b['Energy delivered, second life [kWh]'])} kWh. On one "
                "timeline from the start of the car life, discounted at the WACC, the battery's "
                f"two lives have an NPV of {_eur(b['NPV [€]'])}: a net cost of "
                f"{_eur(b['Net cost per kWh delivered [€/kWh]'], 3)} per kWh delivered over both "
                "lives. The resale (income of the car owner) and the second-life purchase (cost "
                "of the storage owner) largely cancel for the battery as a whole. The pack's own "
                "purchase price is not included: no sourced price for an EV pack.")
            flows = d["car_flows"]
            doc.table([["Car year", "Energy delivered (kWh)", "Energy bought (kWh)",
                        "Charging cost (€)", "Resale (€)"]]
                      + [[str(int(r["Calendar year"])), _n(r["Energy delivered [kWh]"]),
                          _n(r["Energy bought [kWh]"]), _eur(r["Charging cost [€]"]),
                          _eur(r["Resale [€]"]) if r["Resale [€]"] else "-"]
                         for _, r in flows.iterrows()],
                      [3, 3.5, 3.5, 3.25, 3.25],
                      caption="The battery's first life in the car, year by year (nominal euro).")
            if "lca_both" in d:
                doc.table([["Life", "Energy delivered (kWh)", "g CO2eq/kWh, regulation scope",
                "g CO2eq/kWh with losses", "Water (L/kWh)", "Ecotoxicity (g 1,4-DCB eq/kWh)"]]
               + [[r["Life"], _n(r["Energy delivered [kWh]"], 0),
                   _n(r["Carbon, regulation scope [g CO2eq/kWh]"], 1),
                   _n(r["Carbon with losses [g CO2eq/kWh]"], 1), _n(r["Water [L/kWh]"], 2),
                   _n(r["Ecotoxicity [g 1,4-DCB eq/kWh]"], 1)]
                  for _, r in d["lca_both"].iterrows()],
                          [3.6, 2.6, 2.7, 2.6, 2.3, 2.7],
                          caption="Environmental footprint of each life, each with its share of "
                                  "making and recycling the battery by energy delivered.")

    # 4 LCA ----------------------------------------------------------------------------
    doc.h1("4. Life cycle assessment (ISO/TS 14076, 6.5)")
    if lca_ind:
        doc.p(
            "The environmental part is the screening LCA of the same run (separate report, "
            "ISO 14040/14044, not critically reviewed), with the same functional unit: carbon "
            f"footprint {_n(lca_ind[CFB_KEY], 1)} g CO2eq/kWh (regulation scope) and "
            f"{_n(lca_ind[CFB_USE_KEY], 1)} g CO2eq/kWh including the battery's losses; water "
            f"consumption {_n(lca_ind[WATER_KEY], 2)} L/kWh; freshwater "
            f"ecotoxicity {_n(lca_ind[ECOTOX_KEY], 2)} "
            "g 1,4-DCB eq/kWh.")
    else:
        doc.p("Not included in this report (see the screening LCA report).")

    # 5 Sensitivity --------------------------------------------------------------------
    doc.h1("5. Sensitivity analysis (ISO/TS 14076, 6.6)")
    rows = [["Input changed by ±20 % (one at a time)", "NPV change at -20 %", "at +20 %"]]
    for _, r in sens.iterrows():
        rows.append([r["Parameter"], _eur(r["ΔNPV at -20% [€]"]), _eur(r["ΔNPV at +20% [€]"])])
    doc.table(rows, [8, 4.25, 4.25], caption="Change in the net present value when one input moves by 20 %.")
    fig = Figure(figsize=(7, 2.8))
    ax = fig.subplots()
    ax.barh(sens["Parameter"], sens["ΔNPV at -20% [€]"], color=BLUE, label="input -20 %")
    ax.barh(sens["Parameter"], sens["ΔNPV at +20% [€]"], color="#9fd6f3", label="input +20 %")
    ax.axvline(0, color=GREY, lw=0.8)
    ax.set(xlabel="Change in NPV [€]")
    ax.legend(frameon=False, fontsize=8)
    doc.figure(fig, "Change in the net present value when one input moves by 20 % down or up, "
               "the others staying at the base case: the longest bars matter most.")
    doc.p("Scenarios (one change at a time from the base case):", "small")
    scen = [(f"Discount rate {100 * LAZARD_WACC:.1f} % (Lazard financing)", {"wacc": LAZARD_WACC}),
            ("No income tax", {"income_tax": False}),
            ("System cost -30 %", {"capex_eur_kwh": 0.7 * capex_kwh})]
    rows = [["Scenario", "NPV", "LCOS (€/kWh)"], ["Base case", _eur(npv), _eur(lcos, 3)]]
    for name, change in scen:
        r = calculate_tea(**dict(i, **change))
        rows.append([name, _eur(r["NPV [€]"]), _eur(r["LCOS [€/kWh]"], 3)])
    doc.table(rows, [9, 3.75, 3.75], caption="Scenarios, one change at a time from the base case.")

    # the range of outcomes: every price year and both dispatch bounds, then all inputs at once
    cases = (price_year_cases(run["c_charge"], run["c_discharge"], dod, rte, cpy)
             if prices and not site and "c_charge" in run else None)
    if cases is not None and len(cases):
        rows = [["Price year", "Perfect foresight", "Previous-day plan"]]
        for _, r in cases.iterrows():
            rows.append([r["Price year"]] + [_eur(calculate_tea(**dict(
                i, electricity_price=r[f"buy, {b}"], spread=r[f"spread, {b}"]))["NPV [€]"])
                for b in ("perfect", "previous day")])
        doc.table(rows, [5.5, 5.5, 5.5],
                  caption="NPV on each year of OMIE prices, with perfect foresight of each day "
                          "(an upper bound) and with each day planned on the previous day's "
                          "prices (a lower bound).")
    draws = npv_draws(i, cases, LIFE_LOG_SD.get(chemistry, 0.0))
    p10, p50, p90 = np.percentile(draws, [10, 50, 90])
    positive = 100 * float(np.mean(draws > 0))
    doc.p(
        f"<b>Range of outcomes.</b> All uncertain inputs drawn at once, {len(draws)} times: "
        + ("a price year of the table at random, with a dispatch between the previous-day plan "
           "and perfect foresight" if cases is not None and len(cases) else
           "the value of each kWh delivered ±20 %")
        + "; the cycle life by the ageing model's own error "
        f"(×{math.exp(LIFE_LOG_SD.get(chemistry, 0.0)):.2f} for one standard deviation); the "
        "system cost ±20 %"
        + (", the reserve income ±20 %" if i["reserve_income_eur_yr"] > 0 else "")
        + f"; the discount rate between {100 * i['wacc']:.1f} % and "
        f"{100 * max(i['wacc'], LAZARD_WACC):.1f} % (Lazard's financing). The NPV is "
        f"{_eur(p10)} at P10, {_eur(p50)} at P50 and {_eur(p90)} at P90, and positive in "
        f"{positive:.0f} % of the draws. The ±20 % bands are the tornado's, an assumption, "
        "not a sourced distribution; the retirement threshold stays the base case's.")

    # 6 Interpretation -----------------------------------------------------------------
    doc.h1("6. Interpretation: TEA combined with LCA (ISO/TS 14076, 6.7)")
    combined = [["Indicator per kWh delivered", "Value"],
                ["Levelised cost of storage", f"{_eur(lcos, 3)}/kWh"]]
    if lca_ind:
        combined.append(["Carbon footprint (regulation scope)",
                         f"{_n(lca_ind[CFB_KEY], 1)} g CO2eq/kWh"])
    doc.table(combined, [9, 7.5], caption="Cost and carbon footprint per kWh delivered (the shared functional unit).")
    top = sens.assign(span=(sens["ΔNPV at +20% [€]"] - sens["ΔNPV at -20% [€]"]).abs()) \
        .sort_values("span", ascending=False)["Parameter"].head(3).tolist()
    doc.p(
        f"<b>Significant issues.</b> The inputs that move the NPV most are: {', '.join(top)}. "
        "Both cost and carbon per kWh delivered fall when the battery lasts longer, so the "
        "operating conditions that slow ageing (cooling, moderate charge rates) improve both. "
        + ("<b>Limitations.</b> One year of hourly load, PV (2023) and 2026 tariffs is "
           "repeated every year; the battery follows a simple rule (site.py), not an optimised "
           "schedule; prices are without VAT; costs are US and global values converted to euro; "
           "the discount rate is for onshore wind. <b>Conclusion.</b> "
           if site else
           "<b>Limitations.</b> One year of prices is repeated every year with perfect daily "
           "foresight (an upper bound for arbitrage; section 5 gives the other price years "
           "and the previous-day plan); costs are US and global values converted "
           "to euro; the discount rate is for onshore wind; the grid-fee rule after "
           f"{GRID_FEE_EXEMPT_UNTIL} is not known; "
           + ("ancillary services other than the secondary reserve band (its availability "
              "only) are not valued. " if i["reserve_income_eur_yr"] > 0 else
              "ancillary services are not valued. ")
           + "<b>Conclusion.</b> ")
        + ("The bill saving does not pay back this battery at this system cost; a lower "
           "installed price, a larger PV surplus or a wider tariff spread would be needed."
           if npv < 0 and site else
           "Day-ahead arbitrage alone does not pay back this battery; stacking other services, "
           "a lower system cost or a longer cycle life would be needed." if npv < 0 else
           "Under these inputs the battery pays back its investment.")
        + f" Across the ranges of section 5 the NPV is positive in {positive:.0f} % of the "
          "draws.")

    # 7 Documentation ------------------------------------------------------------------
    doc.h1("7. Documentation (ISO/TS 14076, 7)")
    doc.p(f"<b>{STATEMENT}.</b> Method: {doc_params['method']} Functional unit: "
          f"{doc_params['functional_unit']}.")
    doc.p("<b>Assumptions (not sourced):</b> " + "; ".join(doc_params["assumptions"]) + ".")
    doc.p("The yearly cash flows (CSV) and all inputs with their sources (JSON) can be "
          f"downloaded from the dashboard. Program: Battery Digital Twin v{__version__}.",
          "small")
    doc.h2("References")
    for ref in REFERENCES:
        doc.p(f"- {ref}", "small")
    return doc.docx() if fmt == "docx" else doc.pdf()
