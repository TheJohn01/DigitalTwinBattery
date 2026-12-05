"""Physics tab: the battery test, its ageing and the pack."""
import math

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from battery_twin.ageing import (cut_at_data_end, cycles_to_80, from_soh, life_quantiles, MIN_SOH,
                                 SodiumIon, USED_HORIZON)
from battery_twin.chemistry import CALIBRATION, CHEMISTRIES, DETAILED_CYCLES
from battery_twin.estimator import estimate
from battery_twin.pack import (CELL_LOG_LIFE_SD, COOLANTS, mean_heat_w, PACK_VOLTAGE,
                               spread_factor, weakest_cell_curve)
from battery_twin.report_doc import fmt_number
from battery_twin.update import (read_csv_upload, read_measurements, update_scale,
                                 updated_curve)

from dashboard.common import (cycle_charts, cycles_text, DEW_AQUA, LFP_SHAPE_FIGURE, pack_lives,
                              table, tea_horizon, VALIDATION_FIGURE)


def render(*, cc_run, cd_run, cells_needed, chem, cool_run, cpy_run, cycles_df, cycling_c_run,
              data_end, eff_df, ev_years, life_80, life_text, max_temp, meta, model_run, n_run,
              na_fade_run, path_run, physics_tab, projection, result, run_info, series_df,
              soc_store, sodium_run, soh_curve, soh_final, soh_run, soh_text, storage_dod, t_run,
              t_store, temp_store, **_):
    """Physics tab; returns the pack's weakest-cell curve, which then replaces the single cell."""
    with physics_tab:
        st.info("**This tab is the battery test:** full cycles back to back at the sidebar's rates "
                f"({cpy_run:,.0f} a year for {ev_years} years), simulated with the physics model and "
                "aged with the laboratory ageing model. The Compare chemistries tab uses the same "
                "cycle; the Summary, Economics and Environment tabs use the car's daily cycle and "
                f"the storage cycle (this test cycle at {100 * storage_dod:.0f} % depth, sidebar).")
        m2, m3 = st.columns(2)
        m2.metric("Cycles until 80 %", life_text)
        m3.metric("Peak cell temperature", f"{max_temp:.1f} °C")
        years_80 = life_80 / cpy_run
        st.write(
            f"**Battery test** (full cycles back to back): charging at **{cc_run:g}C** and discharging at **{cd_run:g}C** at **{t_run} °C** "
            f"with **{cool_run.lower()}** cooling (cells cycling at {cycling_c_run:.0f} °C), "
            f"the battery keeps **{soh_text}** of its capacity after **{n_run:,} cycles**. "
            + (f"It reaches 80 % after about **{life_80:,.0f} cycles** "
               f"(≈ {years_80:.1f} years at {cpy_run:,.0f} cycles per year)." if math.isfinite(life_80) else ""))

        if not math.isfinite(soh_final):
            st.warning(f"In the battery test, the capacity falls below {MIN_SOH:.0f} % at cycle "
                       f"{data_end:,.0f}. The ageing data do not go lower, so the curve stops there "
                       "instead of guessing.")
        if sodium_run:
            st.info(f"**Sodium-ion ageing: {100 * na_fade_run:.4f} % loss per full cycle from "
                    "cycling, plus calendar loss.** Both come from TUM's tests of the physics "
                    "model's cell (Mushang NA18650-1250, 25 °C): four cells cycled fully at 1C "
                    "(median cycling loss; they reached 80 % after 530-1,360 cycles) and 24 cells "
                    "stored at 10-90 % charge for 1.5 years (about 1 % per square root of a year "
                    "at 10-30 % charge, 5-6.6 % at 50-90 %). Shallower cycles lose less per full "
                    f"cycle of charge moved: {100 * SodiumIon.PARTIAL_FACTOR:.1f} % of the rate at 60 % "
                    "depth or less. Other makers' cells faded faster (0.05 % per cycle, Liu et al. "
                    "2026), so change the rate in the sidebar to see how sensitive the results are.")

        # Shaded range: P10-P90 of the life from the ageing model's error (meta["range_basis"]).
        # Where the P10 curve is already below the data (50 %), the band is drawn down to 50 %.
        high = cycles_df["SOH high [%]"]
        low = cycles_df["SOH low [%]"].fillna(MIN_SOH).where(high.notna())
        fig = go.Figure([
            go.Scatter(x=cycles_df["Cycle"], y=cycles_df["SOH [%]"], mode="lines", name="Expected",
                       line_color=DEW_AQUA),
            go.Scatter(x=cycles_df["Cycle"], y=high, mode="lines", line_width=0,
                       showlegend=False, hoverinfo="skip"),
            go.Scatter(x=cycles_df["Cycle"], y=low, mode="lines", line_width=0, fill="tonexty",
                       fillcolor="rgba(43, 184, 230, 0.2)", name="P10–P90",
                       hoverinfo="skip"),
        ])
        fig.update_layout(title=f"Battery test: capacity over {n_run:,} full cycles", xaxis_title="Cycle", yaxis_title="SOH [%]",
                          legend=dict(orientation="h", y=-0.2))
        fig.add_hline(y=80, line_dash="dot", annotation_text="80 % (typical end of life)")
        st.plotly_chart(fig, width="stretch")
        lo80, hi80 = meta["cycles_to_80pct_range"]
        s_lo, s_hi = meta["cycles_to_80pct_sensitivity"]
        st.caption(f"Shaded range: {meta['range_basis']}: 8 in 10 cells used like this should "
                   "reach 80 % within it, judged by how far the ageing model was from the "
                   "measurements it was fitted to. "
                   + (f"Cycles until 80 % capacity: {fmt_number(lo80, missing='–')} (P10) to "
                      f"{cycles_text(hi80)} (P90). " if hi80 == hi80 else "")
                   + (f"Sensitivity to the {meta['sensitivity_basis']}: "
                      f"{fmt_number(s_lo, missing='–')} to {cycles_text(s_hi)} cycles."
                      if s_hi == s_hi else ""))

        # Where the numbers come from, in one place
        st.info(f"**Ageing data:** {CHEMISTRIES[chem]['ageing_source']}. Curves stop at 50 % capacity, where the data end.")
        if meta["ageing_warnings"]:
            st.warning("Outside the conditions of the ageing data, so treat the lifetime as an "
                       "extrapolation: " + "; ".join(meta["ageing_warnings"]) + ".")
        if CHEMISTRIES[chem]["calibration"]:
            st.caption(f"Physics model: {CHEMISTRIES[chem]['calibration']}.")
        if max_temp > 60:
            st.warning("The cell goes above 60 °C, beyond typical test and safety limits.")
        st.caption(f"Cycles 1–{DETAILED_CYCLES} are simulated with the physics model ({model_run}). "
                   f"Their state-of-charge swing and cell temperature (mean "
                   f"{meta['mean_cell_temperature_c']:.1f} °C) drive the empirical ageing model"
                   + (", and the cycle is simulated again with the aged cell every 5 points of "
                      "capacity lost (Advanced setting)." if path_run else "."))

        with st.expander("How accurate is this?"):
            if chem == "NMC":
                st.write(
                    "The NMC physics model was tuned to real measurements: LG M50T cells aged for "
                    "258 days in three test chambers (Kirkaldy et al., 2024). The dots are the "
                    "measured loss of lithium, the solid lines are this model. The 25 °C and 40 °C "
                    "cells were used for tuning; the 10 °C cells were kept aside to test the model "
                    "on data it had not seen. The dotted lines show PyBaMM's default settings, which "
                    "were about ten times too low.")
                if VALIDATION_FIGURE.exists():
                    st.image(str(VALIDATION_FIGURE))
                st.write(
                    f"Average error: **{CALIBRATION['rmse_lli_train_pct']:.1f} percentage points** "
                    f"on the cells used for tuning and **{CALIBRATION['rmse_lli_test_10C_pct']:.1f} "
                    "percentage points** on the unseen 10 °C cells.")
                st.caption("This checks the physics model. The long-term capacity curve comes from a "
                           "separate ageing model (NREL's LG M50 fit, rescaled to published cycling "
                           "data); see the README for how it compares with measurements.")
            elif chem == "Na-ion":
                st.write(
                    "The sodium-ion physics model is a commercial cell (Mushang NA18650-1250, "
                    "1.25 Ah, layered oxide / hard carbon), parameterised by Schneider et al. "
                    "(2025) from a teardown and three-electrode tests, with temperature-dependent "
                    "kinetics and a thermal model. Checked here against their measured discharges "
                    "from C/100 to 5C: voltage error 18–49 mV (RMS), capacity within 2 %, "
                    "temperature rise at 1C 2.9 K (measured 3.2 K). Round-trip efficiency is about "
                    "2 percentage points higher than Rehm et al. (2025) measured on the same cell "
                    "(1C, 25 °C: 93.9 % vs 89–92 %), because the model has no voltage hysteresis.")
                st.caption("The charge side is less certain: the paper validated discharges only, "
                           "and the temperature dependence was measured at 10–40 °C (colder is "
                           "extrapolated; charging below 10 °C can come out unrealistically slow). "
                           "The capacity curve comes from: "
                           f"{CHEMISTRIES[chem]['ageing_source']}.")
            elif chem == "NCA":
                st.write(
                    "The NCA physics model is a commercial cell (Samsung INR21700-50E, 4.9 Ah, NCA / "
                    "graphite-SiOx), parameterised by Schmitt et al. (2023) from a teardown. Checked "
                    "here against their measured discharges at 0.04C, 0.5C and 1C (25 °C): capacity "
                    "within 1 %, voltage error 15–24 mV (RMS). The thermal properties and the "
                    "electrolyte come from other sources (Chen 2020; Landesfeind & Gasteiger 2019), "
                    "and the temperature rise has not been compared with measurements.")
                st.caption("The capacity curve comes from: "
                           f"{CHEMISTRIES[chem]['ageing_source']} (a different commercial NCA cell).")
            elif chem == "LFP":
                st.write(
                    "The LFP physics model is a commercial BEV cell, the BYD Blade (135 Ah, LFP / "
                    "graphite): geometry, electrode sizes, masses and capacity from the teardown of "
                    "Gorsch et al. (2025), electrochemistry from Prada 2013 with five values fitted "
                    "to measured LFP cells, including the Blade's own 1C pulse resistance (about "
                    "1 mΩ at 20 °C). Checks against data not used in the fit: pulse resistance of "
                    "BYD's 4680 LFP cell 10–14 Ω·cm² (measured 6–17; Liu et al. 2025), resistance "
                    "and capacity at 15 and 35 °C within 4 % and 1 % of a 280 Ah LFP cell's trend "
                    "(Gray & Vagg 2026), C/10 discharge voltage within 10 mV (RMS) of that cell, "
                    "and the Blade's C/10 energy (432 Wh).")
                st.caption("No rate test of the Blade itself is published, so its rate behaviour "
                           "comes from BYD's 4680 LFP cell (same cathode coating). The "
                           "capacity curve comes from: "
                           f"{CHEMISTRIES[chem]['ageing_source']}; against 700 measured cycles of the "
                           "280 Ah cell at 1C it is about 3 percentage points pessimistic.")
            else:
                st.write(
                    f"The {chem} physics model uses its published parameter set without further "
                    "tuning, so it has not been checked against measurements in this project. "
                    f"The capacity curve comes from: {CHEMISTRIES[chem]['ageing_source']}.")
                st.caption("The other models have been compared with real measurements here. The "
                           "shaded range on the chart shows how sensitive the result is.")
            if chem == "LFP" and LFP_SHAPE_FIGURE.exists():
                st.write("**Shape of the LFP curve.** Severson et al. (2019) measured 123 A123 LFP "
                         "cells cycle by cycle. Their capacity stays nearly flat and then drops "
                         "sharply (a knee); the model fades almost in a straight line. The model's "
                         "cycle life is close (×1.3 typical error), but in mid-life it shows more "
                         "fade than the real cells, so energy delivered is underestimated.")
                st.image(str(LFP_SHAPE_FIGURE))

        with st.expander("Update with your own measurements"):
            st.write("Upload measured capacities of a cell used like this one. The prediction is "
                     "then adjusted: its capacity loss is multiplied by one factor, which moves "
                     "only as far as the measurements justify (method: README section 8.5).")
            upload = st.file_uploader("CSV: first column cycle number, second column capacity "
                                      "(% of new, or 0–1)", type="csv")
            if upload is not None:
                curve = projection["SOH [%]"].to_numpy() / 100.0      # the battery test
                try:
                    n_meas, soh_meas = read_measurements(read_csv_upload(upload, header=None),
                                                         len(curve))
                except (ValueError, UnicodeDecodeError):     # pandas parser errors are ValueErrors
                    n_meas, soh_meas = [], []
                if len(n_meas) < 3:
                    st.warning("Found fewer than 3 usable rows (cycle, capacity).")
                else:
                    k = update_scale(n_meas, soh_meas, np.nan_to_num(curve, nan=MIN_SOH / 100))
                    updated = updated_curve(curve, k)
                    life_updated = cycles_to_80(updated, soh_run)
                    u1, u2 = st.columns(2)
                    u1.metric("Loss factor from your data", f"×{k:.2f}",
                              help="1 = the prediction as it was; below 1 = your cell fades slower")
                    u2.metric("Cycles until 80 % (updated)", cycles_text(life_updated),
                              delta=None if not (math.isfinite(life_updated) and math.isfinite(life_80))
                              else f"{life_updated - life_80:+,.0f} vs prediction")
                    fig = go.Figure([
                        go.Scatter(x=projection["Cycle"], y=100 * curve, name="Prediction"),
                        go.Scatter(x=projection["Cycle"], y=100 * updated, name="Updated"),
                        go.Scatter(x=n_meas, y=100 * soh_meas, mode="markers", name="Your data")])
                    fig.update_layout(xaxis_title="Cycle", yaxis_title="SOH [%]",
                                      legend=dict(orientation="h", y=-0.2))
                    fig.add_hline(y=80, line_dash="dot")
                    st.plotly_chart(fig, width="stretch")
                    st.caption("The updated curve is shown here only; the economics and the LCA "
                               "still use the prediction.")
                    if chem == "LFP":
                        st.info("On 82 fast-charged Severson LFP test cells the update gave the "
                                "life within ×1.18–1.27 (slightly long on average) after "
                                "100–500 measured cycles. Slowly charged LFP has no knee in the "
                                "model, so data from such cells should fade steadily.")


        windows = result.get("windows")
        if windows is not None and not windows["series"].empty:
            st.caption(f"Voltage and temperature of the first, middle and last {DETAILED_CYCLES} "
                       f"of the {n_run:,} cycles. The first {DETAILED_CYCLES} are the new cell. "
                       "The middle and last are an aged cell simulated with the physics model: "
                       "the new cell shrunk to the capacity the ageing model predicts there, so "
                       "it holds less charge and its resistance is higher. This is an "
                       "approximation; real ageing also changes the electrodes in other ways.")
            win = windows["series"]
            view = st.radio("Show", [f"All {DETAILED_CYCLES} cycles of each window",
                                     "One cycle of each window, on top of each other"],
                            horizontal=True)
            if view.startswith("All"):
                for y, title in [("Voltage [V]", "Cell voltage"),
                                 ("Temperature [°C]", "Cell temperature")]:
                    fig = px.line(win, x="Time [h]", y=y, color="Window", facet_row="Window",
                                  hover_data=["Cycle"], title=title, height=650)
                    fig.for_each_annotation(lambda a: a.update(text=a.text.split("=")[-1]))
                    fig.update_layout(showlegend=False)
                    st.plotly_chart(fig, width="stretch")
            else:
                # last cycle of each window, time measured from the start of that cycle
                last = win[win["Cycle"] == win.groupby("Window")["Cycle"].transform("max")].copy()
                last["Time in cycle [h]"] = last["Time [h]"] - last.groupby("Window")["Time [h]"].transform("min")
                last["Window"] = last["Window"] + " (cycle " + last["Cycle"].astype(str) + ")"
                for y, title in [("Voltage [V]", "Cell voltage"),
                                 ("Temperature [°C]", "Cell temperature")]:
                    st.plotly_chart(px.line(last, x="Time in cycle [h]", y=y, color="Window",
                                            title=title), width="stretch")
            table(windows["summary"])
            if n_run <= 2 * DETAILED_CYCLES:
                st.caption(f"With {n_run} cycles the windows would overlap, so fewer are shown.")
            with st.expander(f"Cycles 1–{DETAILED_CYCLES} one by one"):
                cycle_charts(series_df)
        else:
            st.caption(f"Voltage and temperature of the {DETAILED_CYCLES} fully simulated cycles.")
            cycle_charts(series_df)
        with st.expander("Efficiency per cycle"):
            table(eff_df)

        if windows is not None and not windows["series"].empty:
            with st.expander("SOC and SOH estimation (what a battery management system would see)"):
                st.write("A Kalman filter tracks the state of charge from the measured current and "
                         "voltage (with 5 mV and 1 % sensor noise) and a model with one RC element, "
                         "starting from a wrong guess of "
                         "50 %. After every rest the cell has relaxed, so its SOC is read from the "
                         "open-circuit voltage; the charge moved between two rests divided by the "
                         "SOC change gives the capacity, and so the SOH (the field method of "
                         "Figgener et al. 2024). It only knows the new cell's open-circuit voltage "
                         "curve, capacity and resistance.")
                summ = windows["summary"].set_index("Window")
                done = [w for w in summ.index if np.isfinite(summ.loc[w, "Capacity used [%]"])]
                pick = st.radio("Window", done, horizontal=True)
                pick_label = win["Window"][win["Window"].str.startswith(pick)].iloc[0]
                est, est_sum = estimate(win[win["Window"] == pick_label], windows["new_series"],
                                        summ.loc[pick, "Discharge capacity [Ah]"],
                                        windows["new_capacity_ah"])
                e1, e2, e3 = st.columns(3)
                e1.metric("SOH estimated", f"{est_sum['Estimated SOH [%]']:.1f} %",
                          f"true {est_sum['True SOH [%]']:.1f} %", delta_color="off")
                e2.metric("SOC error, last 3 cycles (RMS)",
                          f"{est_sum['SOC error, last 3 cycles (RMS) [%-points]']:.1f} %-points",
                          help="After the filter has settled from its wrong start. Over the "
                               f"second half: {est_sum['SOC error, second half (RMS) [%-points]']:.1f}.")
                e3.metric("Resistance vs new cell", f"× {est_sum['Estimated resistance / new']:.2f}")
                st.plotly_chart(px.line(est, x="Time [h]", y=["True SOC [%]", "Estimated SOC [%]"],
                                        title="State of charge"), width="stretch")
                st.plotly_chart(px.line(est, x="Time [h]", y="Estimated SOH [%]",
                                        title="State of health (capacity) estimate"),
                                width="stretch")
                if chem == "LFP":
                    st.caption("LFP's voltage is almost flat across most of its SOC, so the voltage "
                               "corrects the SOC weakly: from the wrong start the filter takes "
                               "several cycles to settle in an aged cell.")

        with st.expander("Pack: cells along one coolant channel"):
            st.write("The model simulates one cell in coolant at the inlet temperature. In a pack "
                     "the coolant warms as it passes each cell, so cells further along run hotter "
                     "and age differently. This shows that one effect for a row of cells sharing "
                     "a channel (coolant balance from ThermoWeave; see the README, section 4.7).")
            offsets = [0.0]
            if sodium_run:
                st.info("The sodium-ion ageing model has no temperature effect, so every cell in "
                        "the row ages the same.")
            else:
                p1, p2, p3 = st.columns(3)
                n_row = p1.number_input("Cells along the channel", 2, 100, 12)
                coolant = p2.selectbox("Coolant", list(COOLANTS),
                                       index=0 if cool_run.startswith("Forced air") else 1)
                # default flow for a 5 Ah cell, scaled up for larger cells (the 135 Ah LFP Blade)
                flow_scale = max(1.0, meta["cell_capacity_ah"] / 5.0)
                flow = p3.number_input("Flow per channel [L/min]", 0.1, 5000.0,
                                       round((60.0 if coolant == "Air" else 0.5) * flow_scale, 1))
                heat = mean_heat_w(eff_df.iloc[-1], meta["cycle_duration_h"])
                offsets, lives = pack_lives(chem, result["profile"], n_row, heat, flow, coolant,
                                            cpy_run, t_run, soh_run)
                weakest = int(np.argmin(lives))
                q1, q2, q3 = st.columns(3)
                q1.metric("Heat per cell (mean)", f"{heat:.2f} W")
                q2.metric("Last cell warmer by", f"{offsets[-1]:.1f} K")
                q3.metric("Pack: cycles to 80 % (weakest cell)", cycles_text(lives[weakest]))
                row = pd.DataFrame({"Cell along the channel": np.arange(1, n_row + 1),
                                    "Warmer than the simulated cell [K]": offsets,
                                    "Cycles to 80 %": lives})
                st.plotly_chart(px.line(row, x="Cell along the channel", y="Cycles to 80 %",
                                        markers=True, title="Life of each cell in the row"),
                                width="stretch")
                st.caption(f"The weakest is cell {weakest + 1}. Cells in series can only deliver "
                           "what the weakest cell holds (no capacity balancing). For NMC, warmer "
                           "cells charge with less lithium plating, so cells further along can "
                           "last longer. Not included: heat conduction between cells.")
            use_pack = st.checkbox("Use the weakest cell in the Economics and Environment tabs "
                                   "(storage cycle)")
            spread = 1.0
            if st.checkbox("Add cell-to-cell variation (manufacturing spread)"):
                cell_v = meta["cell_energy_wh"] / meta["cell_capacity_ah"]
                spread = spread_factor(cells_needed, cell_v)
                st.caption(f"48 cells of one production lot, aged identically, varied by "
                           f"±{100 * CELL_LOG_LIFE_SD:.1f} % in life (one standard deviation; "
                           f"Baumhöfer et al. 2014). A {PACK_VOLTAGE:g} V pack of {cells_needed:,} cells: "
                           f"{max(1, round(PACK_VOLTAGE / cell_v))} groups in series, whose weakest "
                           f"loses capacity ×{spread:.2f} as fast as a mean cell (parallel cells "
                           "average out).")
            pack_soh = None
            if use_pack:
                # the storage cycle moves less charge, so its cells warm less (as ageing.storage_cycle)
                pack_soh = cut_at_data_end(from_soh(weakest_cell_curve(
                    chem, t_store, soc_store, temp_store, 3600 * meta["cycle_duration_h"],
                    storage_dod * np.asarray(offsets),
                    tea_horizon(cpy_run) * (1 if soh_run >= 1 else USED_HORIZON), spread),
                    soh_run, tea_horizon(cpy_run)))
                st.caption(f"Storage cycle, weakest cell: 80 % after "
                           f"{cycles_text(cycles_to_80(pack_soh, soh_run))}"
                           f" cycles (single cell: {cycles_text(cycles_to_80(soh_curve, soh_run))}).")

    # the pack's weakest cell, if chosen, replaces the single cell in the economics and the LCA
    if pack_soh is not None:
        soh_curve = pack_soh
        run_info["cycles_to_80"] = cycles_to_80(soh_curve, soh_run)
        run_info["cycles_to_80_p10_p90"] = tuple(cycles_to_80(c, soh_run)
                                                 for c in life_quantiles(soh_curve, chem))
    return {k: v for k, v in locals().items() if k in ("pack_soh", "soh_curve")}
