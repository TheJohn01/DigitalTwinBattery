"""Summary tab: the car, the battery and the answers in short."""
import streamlit as st

from battery_twin.chemistry import CHEMISTRIES
from battery_twin.environment import CFB_KEY
from battery_twin.report_doc import fmt_eur


def render(*, cells_needed, chem, ev_years, km_day, kwh_per_km, label, meta, pack_kwh, q_ev,
              q_ev_worst, summary_tab, **_):
    """Summary tab; creates the overview and timeline containers."""
    with summary_tab:
        st.subheader(label)
        overview = st.container()     # "In short" and headline cards, filled at the end of the script
        m1, m4 = st.columns(2)
        m1.metric("Capacity leaving the car",
                  f"{100 * q_ev[-1]:.1f} %" if q_ev_worst is None
                  else f"{100 * q_ev_worst[-1]:.1f}–{100 * q_ev[-1]:.1f} %",
                  help=f"After {ev_years} years in the car ({km_day:g} km a day); see the chart below.")
        m4.metric(f"Cells for {pack_kwh:g} kWh", f"{cells_needed:,}")
        st.caption(f"One simulated cell: {meta['cell_capacity_ah']:.2f} Ah, "
                   f"{meta['cell_energy_wh']:.2f} Wh. " + CHEMISTRIES[chem].get("cell_note", ""))
        if q_ev_worst is not None:
            daily = min(km_day * kwh_per_km / pack_kwh, 1.0)
            st.caption(f"Sodium-ion in the car: the car uses about {100 * daily:.0f} % of the "
                       "battery a day, so it fades at the partial-depth rate of Rehm et al. "
                       "(2026): the median of their four cells gives the higher value, the "
                       "fastest-fading cell the lower. Both include the calendar loss by state "
                       "of charge from TUM's storage tests.")

        timeline = st.container()     # filled in the Economics tab, where the second life is computed
        with st.expander("What do these words mean?"):
            st.markdown(
                "- **SOH (state of health)**: the capacity a battery has left, in % of when it was "
                "new. Cars usually retire a battery at 70–80 %.\n"
                "- **C-rate**: how fast it is charged or discharged. 1C empties a full battery in "
                "one hour, 0.5C in two hours, 2C in half an hour.\n"
                "- **Depth of discharge**: how much of the capacity one cycle uses (80 % = from 90 % "
                "down to 10 %).\n"
                "- **Cycle**: one discharge and one recharge.\n"
                "- **Second life**: a battery that leaves a car still holds most of its capacity, so "
                "it can store electricity for the grid or a building for some more years.\n"
                "- **NPV (net present value)**: all money in minus all money out over the project, "
                "where money later counts for less than money now. Above zero, the project pays.\n"
                "- **IRR (internal rate of return)**: the yearly interest the investment earns.\n"
                "- **LCOS (levelised cost of storage)**: what each kWh the battery gives back "
                "costs, all costs included.\n"
                "- **Arbitrage**: buying electricity when it is cheap and selling it when it is dear.\n"
                "- **g CO2eq/kWh**: greenhouse gases from making and recycling the battery, shared "
                "over every kWh it delivers.")
    return {k: v for k, v in locals().items() if k in ("overview", "timeline")}


def render_overview(*, arb=None, ev_years, km_day, lca_for_tea=None, new=None, overview=None,
                       price_source=None, q_ev, q_ev_worst, site=None, sl=None, sl_years_used=None,
                       soh_run, tea=None, use_case_econ=None, years=None, **_):
    """The 'In short' answers, filled once the TEA and LCA are known."""
    with overview:
        npv_new, carbon = tea["NPV [€]"], lca_for_tea[CFB_KEY]
        left = q_ev_worst[-1] if q_ev_worst is not None else q_ev[-1]
        lasts = "🟢" if left >= 0.8 else "🟡" if left >= 0.7 else "🔴"
        pays = "🟢" if npv_new > 0 else "🔴"
        second = "🟢" if sl["NPV [€]"] > new["NPV [€]"] else "🔴"
        bought = f", bought used at {100 * soh_run:.0f} %" if soh_run < 1 else ""
        with st.container(border=True):
            st.markdown(
                f"**In short**\n\n"
                f"{lasts} **Does it last?** After {ev_years} years in the car ({km_day:g} km a day"
                f"{bought}) the battery keeps **{100 * left:.0f} %** of its capacity (cars usually retire a "
                "battery at 70–80 %).\n\n"
                f"{pays} **Does it pay?** {'Bought new' if soh_run >= 1 else 'At that used capacity'} "
                + (f"as a {use_case_econ.split(':')[0].lower()} battery ({use_case_econ.split(': ')[1]}), "
                   if site else "as a grid battery that buys cheap and sells dear electricity, ")
                + f"it would {'earn' if npv_new > 0 else 'lose'} "
                f"**€{abs(npv_new):,.0f}** over {int(years)} years (today's money, "
                f"{'ERSE 2026 tariffs' if site else 'prices of ' + price_source[-8:-4] if arb is not None else 'assumed prices'}).\n\n"
                f"{second} **Second life?** Reused for storage after the car, it works about "
                f"**{sl_years_used:.0f} more years** and does {'better' if second == '🟢' else 'worse'} "
                f"than a new LFP battery (NPV {fmt_eur(sl['NPV [€]'] - new['NPV [€]'], sign=True)}).\n\n"
                f"🌍 **Carbon:** making and recycling it costs **{carbon:.0f} g CO2eq per kWh** it "
                "stores and gives back.")
        k2, k3, k4 = st.columns(3)
        k2.metric("Second life", f"{sl_years_used:.0f} years")
        k3.metric("NPV as storage", fmt_eur(npv_new))
        k4.metric("Carbon (g CO2eq/kWh)", f"{carbon:.0f}")
