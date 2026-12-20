"""Screening life cycle assessment (LCA) of a battery pack.

A screening LCA following ISO 14040/14044, NOT critically reviewed. lca_report.py turns
the results into a report with the five ISO elements (goal and scope, inventory, impact
assessment, interpretation, reporting).

Data:
- Production (cradle-to-gate, per kWh of CELL capacity): Degen, Mitterfellner & Kampker
  (2024), J. Industrial Ecology, doi 10.1111/jiec.13594. Ecoinvent 3.10 with ReCiPe 2016
  (H): global warming (GWP100), water consumption (WCP) and freshwater ecotoxicity
  (FETP). Values read from their Fig. 6 and 7 (data/lca_degen2024.csv). Pack parts
  (housing, battery management system, cooling) are not included.
- Functional unit and total energy: JRC rules for the carbon footprint of industrial
  batteries (CFB-IND, Andreasi Bassi et al. 2025) under Regulation (EU) 2023/1542:
  1 kWh of energy delivered over the service life; end of service life at >= 70 % of the
  initial capacity; at most 1000 equivalent full cycles per year of service life.
- Use phase (battery losses only) and end-of-life credit are reported separately: the
  regulation's carbon footprint excludes the use phase, and the recycling credit is an
  assumption (eol_credit_kg_per_kg in chemistry.py), not sourced data.
"""
import numpy as np
import pandas as pd

from .ageing import cycles_to
from .chemistry import CHEMISTRIES
from .constants import CFB_MAX_CYCLES_PER_YEAR, CFB_MIN_EOL_SOH, DATA_DIR

FACTORS = pd.read_csv(DATA_DIR / "lca_degen2024.csv")

# Pack-level GWP (cradle-to-gate, global average 2020) from Llamas-Orozco et al. (2023),
# PNAS Nexus 2, pgad361: used only as a cross-check in the interpretation.
PACK_GWP_CROSSCHECK = {"NMC": 77.4, "NCA": 82.3, "LFP": 55.0}

# Defaults (assumptions; the dashboard lets the user change them)
# Portugal, 2025 mean, flow-traced (imports included), life-cycle emission factors: Electricity
# Maps, Grid in review 2025: Portugal (100.2 g in 2024; hourly mean 105-138 g, lowest around
# midday when the battery charges)
GRID_G_CO2_PER_KWH = 117.2      # grid carbon intensity [g CO2eq/kWh]
LIFETIME_KM, KWH_PER_KM = 200000, 0.16   # electric vehicle use

# Indicator names used by the dashboard and both reports
CFB_KEY = "Carbon footprint, regulation scope [g CO2eq/kWh delivered]"
CFB_USE_KEY = "Carbon footprint incl. use-phase losses [g CO2eq/kWh delivered]"
WATER_KEY = "Water consumption [L/kWh delivered]"
ECOTOX_KEY = "Freshwater ecotoxicity [g 1,4-DCB eq/kWh delivered]"


def default_cell_rte(rte_cell):
    """Default round-trip efficiency of the LCA: the simulated cell's, rounded as the dashboard
    slider shows it (the report says when another value was set by hand)."""
    return round(float(np.clip(rte_cell, 0.70, 0.98)), 2)


def production_factors(chemistry, config="HE"):
    """GWP [kg CO2eq], water [m3] and freshwater ecotoxicity [kg 1,4-DCB eq] per kWh of
    cell capacity, from Degen et al. 2024. config: "HE" (high energy) or "HP" (high power)."""
    row = FACTORS[(FACTORS.chemistry == chemistry) & (FACTORS.config == config)].iloc[0]
    return {"gwp": float(row.gwp_kg_co2e_per_kwh), "water": float(row.wcp_m3_per_kwh),
            "ecotox": float(row.fetp_kg_dcb_per_kwh), "cell": row.degen_cell}


def total_energy_kwh(capacity_kwh, soh_curve, eol_soh=CFB_MIN_EOL_SOH, dod=1.0,
                     service_years=None, cycles_per_year=None):
    """Energy delivered over the service life [kWh] and the cycles counted.

    Each cycle delivers capacity x its remaining capacity fraction x depth of discharge,
    until the capacity first falls below eol_soh (the CFB-IND rules require >= 70 %).
    If service_years is given, the service life is also limited to service_years x
    min(cycles_per_year, 1000) cycles."""
    q = np.asarray(soh_curve, dtype=float)
    n = int(min(cycles_to(q, eol_soh) - 1, len(q)))   # the cycles before the first below
    if service_years:
        n = min(n, int(service_years * min(cycles_per_year or CFB_MAX_CYCLES_PER_YEAR,
                                           CFB_MAX_CYCLES_PER_YEAR)))
    return float(capacity_kwh * dod * np.sum(q[:n])), n


def calculate_lca(chemistry, capacity_kwh, throughput_kwh, round_trip_eff=0.90,
                  grid_g_co2_per_kwh=GRID_G_CO2_PER_KWH, config="HE", eol_credit=True,
                  production_share=1.0):
    """Phase results and indicators per functional unit (1 kWh delivered).
    throughput_kwh: energy delivered over the service life (e.g. from total_energy_kwh with
    the simulated ageing curve, or km x kWh/km for a car).
    production_share: the part of making and recycling the battery this study carries (below
    1 for a battery bought used: the rest goes with the energy it delivered before)."""
    c = CHEMISTRIES[chemistry]
    f = production_factors(chemistry, config)
    mass_kg = capacity_kwh * 1000.0 / c["wh_per_kg"]

    production = {k: production_share * capacity_kwh * f[k] for k in ("gwp", "water", "ecotox")}
    losses_kwh = throughput_kwh * (1.0 / round_trip_eff - 1.0)
    use_gwp = losses_kwh * grid_g_co2_per_kwh / 1000.0
    eol_gwp = -production_share * mass_kg * c["eol_credit_kg_per_kg"] if eol_credit else 0.0
    total_gwp = production["gwp"] + use_gwp + eol_gwp

    phases = pd.DataFrame({
        "Phase": ["Production (cells, cradle-to-gate)", "Use (battery losses)",
                  "End of life (recycling credit, assumption)", "TOTAL"],
        "Emissions [kg CO2eq]": [production["gwp"], use_gwp, eol_gwp, total_gwp],
        "Water consumption [m3]": [production["water"], np.nan, np.nan, production["water"]],
        "Freshwater ecotoxicity [kg 1,4-DCB eq]": [production["ecotox"], np.nan, np.nan,
                                                   production["ecotox"]],
    })
    # number of functional units; none delivered (retired at once): per kWh is undefined
    fu = throughput_kwh if throughput_kwh > 0 else np.nan
    # Totals per phase are in `phases`; per kWh delivered here (g/kWh = kg/MWh).
    indicators = {
        "Pack mass [kg]": mass_kg,
        "Reference flow [kg battery/kWh delivered]": mass_kg / fu,
        "Battery losses [kWh]": losses_kwh,
        CFB_KEY: 1000.0 * (production["gwp"] + eol_gwp) / fu,
        CFB_USE_KEY: 1000.0 * total_gwp / fu,
        WATER_KEY: 1000.0 * production["water"] / fu,
        ECOTOX_KEY: 1000.0 * production["ecotox"] / fu,
    }
    return phases, indicators



# Repurposing (NREL B2U calculator, June 2020 defaults): each module is charged for 45 minutes
# at 1C during testing, from a charger 85 % efficient, at 70 % of its capacity:
# 0.75 h x 0.70 / 0.85 = 0.62 kWh of electricity per nameplate kWh. Transport, labour and the
# facility are left out (no carbon data in the calculator).
REPURPOSING_KWH_PER_KWH = 0.75 * 0.70 / 0.85


def two_life_lca(chemistry, pack_kwh, car_kwh, storage_kwh, rte_car, rte_storage,
                 grid_g_co2_per_kwh=GRID_G_CO2_PER_KWH, earlier_kwh=0.0):
    """The battery's two lives, each with its share of making and recycling the battery (its
    energy over all the energy the battery delivers, earlier_kwh included for a battery bought
    used), its own battery losses at the grid intensity, and the second life's repurposing test
    electricity. Rows: car life, second life, both. Per kWh: g CO2eq (regulation scope and with
    losses), water [L] and freshwater ecotoxicity [g 1,4-DCB eq]."""
    total = earlier_kwh + car_kwh + storage_kwh
    repurposing_kg = pack_kwh * REPURPOSING_KWH_PER_KWH * grid_g_co2_per_kwh / 1000.0
    rows = []
    for name, kwh, rte, extra in (("Car life", car_kwh, rte_car, 0.0),
                                  ("Second life (storage)", storage_kwh, rte_storage,
                                   repurposing_kg)):
        phases, _ = calculate_lca(chemistry, pack_kwh, kwh, round_trip_eff=rte,
                                  grid_g_co2_per_kwh=grid_g_co2_per_kwh,
                                  production_share=kwh / total if total else 0.0)
        e = phases.set_index("Phase")
        rows.append({"Life": name, "Energy delivered [kWh]": kwh,
                     "Making and recycling [kg CO2eq]": float(
                         e.iloc[0]["Emissions [kg CO2eq]"] + e.iloc[2]["Emissions [kg CO2eq]"]),
                     "Battery losses and repurposing [kg CO2eq]":
                         float(e.iloc[1]["Emissions [kg CO2eq]"]) + extra,
                     "Water [m3]": float(e.iloc[0]["Water consumption [m3]"]),
                     "Ecotoxicity [kg 1,4-DCB eq]": float(
                         e.iloc[0]["Freshwater ecotoxicity [kg 1,4-DCB eq]"])})
    d = pd.DataFrame(rows)
    both = d.drop(columns="Life").sum()
    d = pd.concat([d, pd.DataFrame([{"Life": "Both lives", **both.to_dict()}])], ignore_index=True)
    kwh = d["Energy delivered [kWh]"].where(d["Energy delivered [kWh]"] > 0)
    d["Carbon, regulation scope [g CO2eq/kWh]"] = 1000 * d["Making and recycling [kg CO2eq]"] / kwh
    d["Carbon with losses [g CO2eq/kWh]"] = 1000 * (d["Making and recycling [kg CO2eq]"]
                                                    + d["Battery losses and repurposing [kg CO2eq]"]) / kwh
    d["Water [L/kWh]"] = 1000 * d["Water [m3]"] / kwh            # m3 -> L
    d["Ecotoxicity [g 1,4-DCB eq/kWh]"] = 1000 * d["Ecotoxicity [kg 1,4-DCB eq]"] / kwh
    return d


def second_life_carbon(chemistry, pack_kwh, car_kwh, storage_kwh, new_kwh,
                       grid_g_co2_per_kwh=GRID_G_CO2_PER_KWH):
    """Carbon footprint, regulation scope (cell production and end of life, as CFB_KEY), in
    g CO2eq per kWh delivered, for the battery's two lives and the new LFP alternative.

    car_kwh: delivered in the car; storage_kwh: delivered in the second life; new_kwh:
    delivered by a new LFP storage system over the same years. Production is shared by both
    lives (one battery, all the energy it delivers), split 50/50 between them, or left with
    the car (cut-off: the second life carries only the repurposing electricity). The choice
    changes the result a lot and no rule is adopted yet (Husmann et al. 2023; the Battery
    Regulation's Circular Footprint Formula is not applied, see README 10.5)."""
    def per_kwh(chem, kwh, share=1.0):
        return calculate_lca(chem, pack_kwh, throughput_kwh=kwh,
                             production_share=share)[1][CFB_KEY]
    repurposing_g = pack_kwh * REPURPOSING_KWH_PER_KWH * grid_g_co2_per_kwh
    both = car_kwh + storage_kwh
    return {"Car life only": per_kwh(chemistry, car_kwh),
            "Car and second life (production shared)":
                per_kwh(chemistry, both) + repurposing_g / both,
            "Second life alone (50/50: half the production)":
                per_kwh(chemistry, storage_kwh, 0.5) + repurposing_g / storage_kwh
                if storage_kwh else np.nan,
            "Second life alone (cut-off)": repurposing_g / storage_kwh if storage_kwh else np.nan,
            "New LFP storage system": per_kwh("LFP", new_kwh)}
