"""Environment tab: the screening life cycle assessment."""
from functools import partial

import numpy as np
import plotly.express as px
import streamlit as st

from battery_twin.constants import CFB_MIN_EOL_SOH
from battery_twin.environment import (CFB_KEY, CFB_USE_KEY, ECOTOX_KEY, GRID_G_CO2_PER_KWH,
                                      WATER_KEY)
from battery_twin.lca_report import build_lca_report, lca_results, STATEMENT as LCA_STATEMENT

from dashboard.common import DEW_AQUA, DEW_LEAF, DEW_LINE, DOCX_MIME


def render(*, chem, cpy_run, earlier_kwh, environment_tab, ev_years, km_day, kwh_per_km, pack_kwh,
              retire_pct=None, rte_cell, run_info, second=None, soh_curve, storage_dod, years=None,
              **_):
    """Environment tab."""
    with environment_tab:
        with st.expander("Assumptions", expanded=False):
            b1, b2 = st.columns(2)
            stationary = b1.radio("Use", ["Stationary storage (this simulation)",
                                          "Electric vehicle"]).startswith("Stationary")
            eol_pct = retire_pct              # the run's one end of life (Economics tab)
            if stationary:
                b1.caption(f"End of service life: **{eol_pct} %** capacity, the retirement threshold "
                           "with the highest NPV (Economics tab).")
                service_years = b1.number_input("Service life cap (years)", min_value=1,
                                                max_value=30, value=int(years))
            else:
                service_years = int(ev_years)
                b1.caption(f"Vehicle: {km_day:g} km a day for {ev_years} years at {kwh_per_km:g} "
                           "kWh/km (sidebar, Vehicle).")
            lifetime_km = km_day * 365 * ev_years
            grid = b2.number_input("Grid carbon intensity (g CO2eq/kWh)", value=GRID_G_CO2_PER_KWH,
                                   step=10.0, key="grid",
                                   help=f"Default: Portugal's 2025 mean, {GRID_G_CO2_PER_KWH:g} g "
                                        "(Electricity Maps; about 105 g around midday, when the "
                                        "battery charges). Set it to the grid that charges the "
                                        "battery. Also used for the second life (Economics tab).")
            rte_lca = b2.slider("Round-trip efficiency ", 0.70, 0.98,
                                round(float(np.clip(rte_cell, 0.70, 0.98)), 2), 0.01,
                                help="Default: the energy efficiency of the simulated cycles (the "
                                     "cell; the battery's own losses).")

        use_case = "stationary" if stationary else "ev"
        lca_args = {"eol_soh": eol_pct / 100, "service_years": service_years,
                    "cycles_per_year": cpy_run, "round_trip_eff": rte_lca,
                    "grid_g_co2_per_kwh": grid, "lifetime_km": lifetime_km,
                    "kwh_per_km": kwh_per_km, "dod": storage_dod, "earlier_kwh": earlier_kwh}
        lca = lca_results(chem, pack_kwh, soh_curve, use_case, **lca_args)
        phases, ind = lca["phases"], lca["ind"]

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Carbon, EU scope (g CO2eq/kWh)", f"{ind[CFB_KEY]:.0f}",
                  help="Production + end of life, per kWh delivered over the service life "
                       "(Regulation (EU) 2023/1542 excludes the use phase).")
        c2.metric("With battery losses (g CO2eq/kWh)", f"{ind[CFB_USE_KEY]:.0f}")
        c3.metric("Water (L/kWh)", f"{ind[WATER_KEY]:.2f}",
                  help="ReCiPe 2016 water consumption potential, production only (Degen et al. 2024).")
        c4.metric("Ecotoxicity (g DCB/kWh)", f"{ind[ECOTOX_KEY]:.1f}",
                  help="Freshwater ecotoxicity in g 1,4-dichlorobenzene equivalent: ReCiPe 2016, "
                       "production only (Degen et al. 2024).")
        fig = px.bar(phases.iloc[:-1], x="Phase", y="Emissions [kg CO2eq]", color="Phase",
                     text_auto=",.0f", title="Climate change by life-cycle stage",
                     color_discrete_sequence=[DEW_AQUA, DEW_LINE, DEW_LEAF])
        fig.update_layout(showlegend=False, xaxis_title=None)
        st.plotly_chart(fig, width="stretch")
        st.caption("Making the cells causes most of the emissions; the battery's own losses while "
                   "it works add more; recycling gives some back (a credit, so below zero).")
        st.dataframe(phases.round(1).astype(object).where(phases.notna(), "not assessed").astype(str),
                     width="stretch", hide_index=True)
        life_text_lca = (f"{lca['cycles']:,} cycles until {eol_pct} % capacity or the "
                         f"{service_years}-year cap" if stationary else
                         f"{lifetime_km:,.0f} km")
        st.caption(f"Functional unit: 1 kWh delivered over the service life "
                   f"({lca['energy_kwh'] / 1000:,.1f} MWh in total; {life_text_lca}). "
                   f"Pack mass ≈ {ind['Pack mass [kg]']:,.0f} kg. Production data: Degen et al. "
                   "2024 (ecoinvent 3.10, ReCiPe 2016), cell level; pack parts not included. The "
                   "grid intensity and recycling credit are assumptions.")
        if stationary and eol_pct < 100 * CFB_MIN_EOL_SOH:
            st.warning(f"The end of life ({eol_pct} %) is below the {100 * CFB_MIN_EOL_SOH:.0f} % "
                       "minimum of the EU carbon-footprint rules (JRC CFB-IND), so the "
                       "regulation-scope value is not a conforming declaration. The LCA report "
                       f"shows the value at {100 * CFB_MIN_EOL_SOH:.0f} % in its sensitivity check.")
        st.info(f"**{LCA_STATEMENT}.** The report below documents goal and scope, inventory, "
                "impact assessment, interpretation (with a sensitivity check) and reporting for "
                "this run.")
        # Reports are built only when a download button is pressed (partial = a function to call)
        lca_report = partial(build_lca_report, chem, pack_kwh, soh_curve, use_case, run_info,
                             lca_args, second=second)
        r1, r2 = st.columns(2)
        r1.download_button("📄 Download screening LCA report (PDF)", lca_report,
                           f"screening_LCA_{chem}.pdf", "application/pdf", width="stretch")
        r2.download_button("📝 Download screening LCA report (Word)", partial(lca_report, fmt="docx"),
                           f"screening_LCA_{chem}.docx", DOCX_MIME, width="stretch")
    return {k: v for k, v in locals().items() if k in ("lca_args", "use_case")}
