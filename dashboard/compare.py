"""Compare chemistries tab."""
import plotly.express as px
import streamlit as st

from battery_twin.ageing import SodiumIon
from battery_twin.economics import arbitrage_prices

from dashboard.common import arbitrage_days, compare_chemistries, DEW_AQUA, table


def render(*, arb_market=None, arbitrage_inputs=None, car, cc_run, cd_run, compare_tab, cpy_run,
              cycling_c_run, lca_args=None, na_fade_run, pack_kwh, price_file=None, result,
              rte=None, soh_run, storage_dod, t_run, use_case=None, **_):
    """Compare chemistries tab."""
    with compare_tab:
        st.info("**This tab uses the battery test cycle** (as the Physics tab): the simulated "
                f"full cycle of the run ({cc_run:g}C charge, {cd_run:g}C discharge, cells at "
                f"{cycling_c_run:.0f} °C while cycling and {t_run} °C at rest, {cpy_run:,.0f} cycles "
                "per year), the same for every chemistry, each with its own empirical ageing model. "
                "Costs, prices and the LCA settings are those of the Economics and Environment "
                "tabs, but at full depth; those tabs use the storage cycle "
                f"({100 * storage_dod:.0f} % depth), so their values differ.")
        t_test, soc_test, temp_test = result["ageing_cycle"]
        test_inputs = dict(arbitrage_inputs, dod=1.0)
        if arb_market is not None:      # the best hours for a full cycle
            test_inputs.update({k: v for k, v in arbitrage_prices(
                arbitrage_days(cc_run, cd_run, 1.0, rte, price_file)[0], cpy_run).items()
                if k in ("electricity_price", "spread")})
        lab_only = st.checkbox(
            "Laboratory ageing models for every chemistry (no NMC field factors)",
            help="By default NMC cars use calendar x0.54 and cycling x0.21, fitted to real cars "
                 "(Smart e.d. fleet); LFP, NCA and sodium-ion keep their laboratory models (LFP "
                 "matches a Tesla Model 3; no car data for the others). Tick for the same "
                 "treatment for all.")
        compare = compare_chemistries(t_test, soc_test, temp_test, na_fade_run, car, test_inputs,
                                      pack_kwh, use_case, dict(lca_args, dod=1.0), soh_run,
                                      field=not lab_only)
        st.caption(f"Sodium-ion uses {100 * na_fade_run:.3f} % loss per full cycle (sidebar setting when "
                   f"sodium-ion was last run; {100 * SodiumIon.FADE_PER_EFC:.4f} % otherwise), "
                   "plus its calendar loss.")
        table(compare)
        st.caption("The two capacity columns measure different things. **Capacity leaving the "
                   "car** is the car's daily use: a shallow cycle once a day, parked the rest of the "
                   "time, so its loss is mostly calendar ageing. Every car is driven, charged and kept "
                   "at the same temperature; two things differ by chemistry: LFP cars are charged "
                   "to 100 % every day (the others to 80 %), and NMC cars use field factors fitted "
                   "to real cars, the others their laboratory models"
                   + (" (ticked above: laboratory models for all)" if lab_only else "") + ". "
                   "**Cycles until 80 %** is "
                   "the battery test: full cycles back to back, so its loss is mostly cycling. A "
                   "chemistry can do well in one and badly in the other: LFP lasts many full cycles "
                   "but loses more capacity just sitting full.")
        st.caption("Combined interpretation (ISO/TS 14076, eTEA): cost (LCOS) and carbon footprint "
                   "share the same functional unit, 1 kWh delivered, the same ageing curve and the "
                   "same end of life: each chemistry is retired at its own threshold of highest NPV, "
                   "and its LCA counts the energy delivered until then.")
        st.plotly_chart(px.bar(compare, x="Chemistry", y="NPV [€]", title="Net present value"),
                        width="stretch")
        fig = px.scatter(compare, x="LCOS [€/kWh]", y="Carbon [g CO2eq/kWh delivered]",
                         text="Chemistry", title="Cost and carbon of each kWh delivered "
                                                 "(lower left is better)")
        fig.update_traces(marker_size=14, marker_color=DEW_AQUA, textposition="top center")
        st.plotly_chart(fig, width="stretch")
