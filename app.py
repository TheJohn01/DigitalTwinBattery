"""Battery Digital Twin dashboard. Start it with:  python -m streamlit run app.py"""
import math
import sys
from pathlib import Path

import streamlit as st

from battery_twin.ageing import (cut_at_data_end, cycles_to_80, DC_FAST_C, ev_first_life,
                                 life_quantiles, MIN_SOH, predict_from, SodiumIon, storage_cycle)
from battery_twin.chemistry import (CHEMISTRIES, choose_model, cooling_conditions, COOLING_OPTIONS,
                                    DEFAULT_AMBIENT_C, DEFAULT_C_CHARGE, DEFAULT_C_DISCHARGE,
                                    DETAILED_CYCLES, DFN_ABOVE_C_CHARGE, is_sodium,
                                    PROJECTION_CYCLES)
from battery_twin.environment import KWH_PER_KM

from dashboard import compare, downloads, economics, environment, physics, sources, summary
from dashboard.common import (CYCLES_PER_YEAR, cycles_text, earlier_car_kwh, simulate, tea_horizon)

# Started with "python app.py" or the editor's Run button: explain and stop.
if not st.runtime.exists():
    sys.exit("This is a Streamlit dashboard. Start it from the project folder with:\n"
             "    python -m streamlit run app.py")

st.set_page_config(page_title="Battery Digital Twin", page_icon="🔋", layout="wide")
# Dewpoint look: Daylight and Dusk themes (colours in .streamlit/config.toml)
ASSETS = Path(__file__).parent / "assets"
st.html(f"<style>{(ASSETS / 'dewpoint.css').read_text(encoding='utf-8')}</style>"
        f"<script>{(ASSETS / 'dewpoint_theme.js').read_text(encoding='utf-8')}</script>",
        unsafe_allow_javascript=True)
st.logo(str(ASSETS / "logo.svg"), size="large")

# A few settings (e.g. NCA at 4C charge, 5 °C) make the solver grow without bound; past the
# machine's RAM, or a container's limit (Streamlit Community Cloud: about 2.7 GB, far below
# the host's RAM that sysconf reports), the app is killed for every user. Under this cap the
# solver fails instead, and run_simulation reports it.
# In a container the cap is its limit + 0.5 GB of virtual memory: a dashboard run peaks at
# 2.1 GB virtual (0.5 GB resident), and that NCA case under a 2.7 GB limit stops at 2.5 GB
# resident (with +1 GB it reached 2.96 GB, past the limit).
# shortcut: a fixed cap for the whole process (Linux only); upgrade to a solver subprocess with
# its own limit if several heavy runs must share a server.
if sys.platform.startswith("linux"):
    import os
    import resource
    _ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    _cap = max(int(0.8 * _ram), 4 * 2**30)
    for _f in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:                                   # cgroup v2, v1; "max" or a huge number: no limit
            _limit = int(Path(_f).read_text())
        except (OSError, ValueError):
            continue
        if _limit < _ram:
            _cap = _limit + 2**29
        break
    _soft, _hard = resource.getrlimit(resource.RLIMIT_AS)
    if _hard != resource.RLIM_INFINITY:
        _cap = min(_cap, _hard)
    if _soft == resource.RLIM_INFINITY or _soft > _cap:
        resource.setrlimit(resource.RLIMIT_AS, (_cap, _hard))


# ---------------------------------------------------------------------------
# Sidebar: only the battery test
# ---------------------------------------------------------------------------
st.sidebar.title("🔋 Battery test")
chemistry = st.sidebar.selectbox("Chemistry", list(CHEMISTRIES),
                                 format_func=lambda k: CHEMISTRIES[k]["label"])
c_charge = st.sidebar.select_slider("Charge rate (C)", [0.3, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0],
                                    value=DEFAULT_C_CHARGE,
                                    help="1C = full charge in about one hour.")
c_discharge = st.sidebar.select_slider("Discharge rate (C)", [0.3, 0.5, 1.0, 1.5, 2.0, 3.0],
                                       value=DEFAULT_C_DISCHARGE)
ambient_c = st.sidebar.slider("Ambient temperature (°C)", 5, 45, int(DEFAULT_AMBIENT_C), 5,
                              help=f"The default settings ({DEFAULT_AMBIENT_C:g} °C, "
                                   f"{DEFAULT_C_CHARGE:g}C charge, {DEFAULT_C_DISCHARGE:g}C "
                                   "discharge) stay inside the measured ageing data for NMC, LFP "
                                   "and NCA.")
vehicle = st.sidebar.radio("Vehicle", ["New vehicle", "Used vehicle"], horizontal=True,
                           help="A used vehicle's battery starts at the capacity it had when "
                                "the vehicle was bought; every curve and result starts there.")
start_soh = 1.0
if vehicle == "Used vehicle":
    start_soh = st.sidebar.number_input(
        "Battery SOH (%)", min_value=60.0, max_value=99.9, value=85.0, step=1.0,
        help="Capacity left when the vehicle was bought, in % of a new battery (the state of "
             "health a dealer's battery report gives).") / 100

with st.sidebar.expander("Vehicle (first life)"):
    cooling = st.selectbox(
        "Battery cooling", list(COOLING_OPTIONS),
        help="Sets the heat transfer coefficient h between the cells and their surroundings. "
             f"When fast charging ({DC_FAST_C:g}C or faster) the liquid options also "
             "pre-condition the cells (held at 25 °C while cycling).")
    h_option, cycling_c_option = cooling_conditions(cooling, ambient_c, c_charge)
    st.caption(f"Average h = **{h_option:.0f} W/m²K**; cells cycle at "
               f"**{cycling_c_option:.0f} °C**.")
    with st.popover("About this cooling option"):     # expanders cannot be nested
        st.warning(COOLING_OPTIONS[cooling]["warning"], icon="⚠️")
    pack_kwh = st.number_input("Pack size (kWh)", min_value=0.1, value=60.0, step=5.0,
                               help="Used for the cell count, economics and environment.")
    km_day = st.number_input("Distance per day (km)", min_value=1.0, value=50.0, step=5.0,
                             help="50 km/day for 8 years is Euro 7's 160,000 km.")
    ev_years = st.number_input("Years in the car", min_value=1, max_value=20, value=8,
                               help="One charge a day in the car. Then the battery goes to its "
                                    "second life as storage, with the capacity it has left. The "
                                    "battery test runs for the same years at one full cycle a day "
                                    f"(the first {DETAILED_CYCLES} cycles with the physics model).")
    kwh_per_km = st.number_input("Consumption (kWh/km)", min_value=0.05, value=KWH_PER_KM,
                                 step=0.01)
    st.caption(f"The car moves about **{km_day * kwh_per_km:.0f} kWh a day**: "
               f"≈ **{365 * km_day * kwh_per_km / pack_kwh:.0f} equivalent full cycles a year** "
               "(365 × km/day × kWh/km ÷ pack). The battery test and grid storage run "
               f"{CYCLES_PER_YEAR} full cycles a year, one a day.")
    fast_pct = st.slider("DC fast charges (% of charges)", 0, 100, 0, 5,
                         help=f"Charged at {DC_FAST_C:g}C (20-80 % in about 30 minutes, VW ID.3 "
                              "at 100-120 kW, Schreiber et al. 2025); the other charges at the "
                              "charge rate above.")
    st.caption(f"Vehicle lifetime: **{km_day * 365 * ev_years:,.0f} km**, charged at the "
               "charge rate above (Environment tab, Economics second life and both reports).")
storage_dod = st.sidebar.slider(
    "Storage depth of discharge (%)", 20, 100, 80, 5,
    help="How much of its capacity the storage battery cycles each time, centred on 50 % "
         "(80 % = 10-90 %), in the Economics, Environment and Compare chemistries tabs and the "
         "second life. The Physics tab's battery test always cycles fully.") / 100
# the battery test over the years in the car (at most 20 x 365, inside the ageing curve)
cycles_per_year = CYCLES_PER_YEAR
n_cycles = min(int(cycles_per_year * ev_years), PROJECTION_CYCLES)

with st.sidebar.expander("Advanced"):
    detailed = st.checkbox("Detailed physics (DFN, slower)",
                           help=f"Charging above {DFN_ABOVE_C_CHARGE:g}C always uses the "
                                "detailed model.")
    path = st.checkbox("Re-simulate the aged cell every 5 points (slower)",
                       help="The ageing projection normally repeats the new cell's cycle. With "
                            "this, the cycle is simulated again with the aged cell (higher "
                            "resistance, warmer) every 5 points of capacity lost. At the "
                            "defaults it shortens NMC life by about 5 % and the others by 0.3 % "
                            "or less (README 6.10).")

sodium = is_sodium(chemistry)
na_fade = SodiumIon.FADE_PER_EFC
if sodium:
    na_fade_pct = st.sidebar.number_input(
        "Sodium-ion capacity loss from cycling (% per full cycle)", min_value=0.0,
        max_value=1.0, value=100 * SodiumIon.FADE_PER_EFC, step=0.005, format="%.4f",
        help=f"{100 * SodiumIon.FADE_PER_EFC:.4f} % is the median of four of the physics "
             "model's cells (Mushang) cycled fully at 1C (TUM, 80 % after 530-1,360 cycles; "
             f"fastest {100 * SodiumIon.FADE_PER_EFC_WORST:.3f} %). Other makers' cells lost "
             "0.05 % (Liu et al. 2026), the best commercial cells under 0.01 %. Shallower "
             f"cycles lose less: {100 * SodiumIon.PARTIAL_FACTOR:.1f} % of this at 60 % depth "
             "or less. The calendar loss (by state of charge, from TUM's storage tests) is "
             "added on top.")
    na_fade = na_fade_pct / 100
model_type = choose_model(chemistry, c_charge, detailed)
if c_charge > DFN_ABOVE_C_CHARGE and not detailed and not sodium:
    st.sidebar.caption(f"Charging above {DFN_ABOVE_C_CHARGE:g}C: the detailed model is used "
                       "automatically.")

inputs = (chemistry, model_type, c_charge, c_discharge, n_cycles, ambient_c, cooling, na_fade,
          start_soh, int(cycles_per_year), path)
if st.sidebar.button("▶ Run", type="primary", width="stretch"):
    with st.spinner("Simulating..."):
        try:
            st.session_state["result"] = simulate(*inputs)
            st.session_state["inputs"] = inputs
            st.session_state.pop("error", None)
        except Exception as err:
            st.session_state.pop("result", None)
            st.session_state["error"] = str(err)

# ---------------------------------------------------------------------------
# Nothing to show yet
# ---------------------------------------------------------------------------
if "result" not in st.session_state:      # the banner greets; after a run, results come first
    for _key, _file in (("hero_light", "hero.svg"), ("hero_dark", "hero-dark.svg")):
        st.container(key=_key).image(str(ASSETS / _file), width="stretch")
st.title("Battery Digital Twin")
if "error" in st.session_state:
    st.error("The simulation did not converge. Try a lower charge or discharge rate.\n\n"
             f"Details: {st.session_state['error'][:400]}")
if "result" not in st.session_state:
    st.info("Choose the battery test in the sidebar and press **▶ Run**.")
    st.stop()

result = st.session_state["result"]
(chem, model_run, cc_run, cd_run, n_run, t_run, cool_run, na_fade_run, soh_run, _cpy,
 path_run) = st.session_state["inputs"]
cycles_df, series_df, eff_df, meta = result["cycles"], result["series"], result["efficiency"], result["meta"]
h_run, cycling_c_run = meta["h_cooling"], meta["cycling_c"]
if st.session_state["inputs"] != inputs:
    st.warning("The settings have changed. Press **▶ Run** to update the results.")

# Values shared by all tabs
label = CHEMISTRIES[chem]["label"]
cpy_run = meta["cycles_per_year"]          # cycles per year actually used by the ageing
sodium_run = is_sodium(chem)
soh_final = float(cycles_df["SOH [%]"].iloc[-1])
projection = result["projection"]
rte_cell = float(eff_df["Energy efficiency [%]"].mean() / 100)   # simulated cell efficiency
data_end = meta["cycles_to_data_end"]
soh_text = f"{soh_final:.1f} %" if math.isfinite(soh_final) else f"below {MIN_SOH:.0f} %"
life_80 = meta["cycles_to_80pct"]
life_text = cycles_text(life_80)
max_temp = float(cycles_df["Max temperature [°C]"].max())
cells_needed = math.ceil(pack_kwh * 1000 / meta["cell_energy_wh"])
# First life in the car (one drive and one charge a day): Summary timeline and second life
# The storage cycle (Summary storage, Economics, Environment, second life): the simulated
# test cycle squeezed to the storage depth around 50 % SOC.
# shortcut: keeps the test cycle's cell efficiency (see ageing.storage_cycle for the rest).
t_store, soc_store, temp_store = storage_cycle(*result["ageing_cycle"], storage_dod, cycling_c_run)
try:
    q_ev, euro7, car_loss = ev_first_life(chem, ev_years, km_day, pack_kwh, kwh_per_km, cc_run,
                                          t_run, fast_pct / 100, na_fade_run, start_soh=soh_run)
    soh_curve = cut_at_data_end(predict_from(chem, t_store, soc_store, temp_store,
                                             tea_horizon(cpy_run), soh_run,
                                             na_fade_per_efc=na_fade_run))
except ValueError as err:          # a used battery the model never ages that far
    st.error(f"{err} Choose a higher battery SOH, more km a day or a deeper storage cycle.")
    st.stop()
car = (ev_years, km_day, pack_kwh, kwh_per_km, cc_run, t_run, fast_pct / 100)
earlier_kwh = earlier_car_kwh(chem, car, na_fade_run, soh_run)    # 0 for a new vehicle
# sodium-ion: the same car with the fastest-fading of Rehm et al.'s four partial-depth cells
q_ev_worst = (ev_first_life(chem, ev_years, km_day, pack_kwh, kwh_per_km, cc_run, t_run,
                            fast_pct / 100, na_fade_run,
                            na_partial=SodiumIon.PARTIAL_FACTOR_WORST, start_soh=soh_run)[0]
              if sodium_run else None)
# Settings and simulated values used by the LCA and TEA reports
run_info = {"c_charge": cc_run, "c_discharge": cd_run, "ambient_c": t_run,
            "cycling_c": cycling_c_run, "cooling": cool_run, "h": h_run,
            "mean_cell_temp": meta["mean_cell_temperature_c"],
            "cell_capacity_ah": meta["cell_capacity_ah"],
            "cell_energy_wh": meta["cell_energy_wh"], "cycles_per_year": cpy_run,
            "model": model_run, "n_cycles": n_run, "cycles_to_80": cycles_to_80(soh_curve, soh_run),
            "cycles_to_80_p10_p90": tuple(cycles_to_80(c, soh_run)
                                          for c in life_quantiles(soh_curve, chem)),
            "storage_dod": storage_dod, "start_soh": soh_run,
            "na_fade": na_fade_run if sodium_run else None, "path": path_run}

(summary_tab, physics_tab, economics_tab, environment_tab, compare_tab, download_tab,
 sources_tab) = st.tabs(["Summary", "Physics", "Economics", "Environment", "Compare chemistries",
                         "Download", "Sources"])

# Each tab gets the sidebar settings and this run's shared values by name, and returns what later
# code needs. The order matters: the TEA report needs the Environment tab's LCA settings, and the
# Summary's "In short" box, filled last, needs the TEA and its LCA.
ctx = {k: v for k, v in globals().items() if not k.startswith("_")}
ctx.update(summary.render(**ctx))           # creates the "In short" and timeline containers
ctx.update(physics.render(**ctx))           # the pack's weakest cell may replace soh_curve
ctx.update(economics.render(**ctx))         # fills the timeline; creates the TEA report slot
ctx.update(environment.render(**ctx))
compare.render(**ctx)
downloads.render(**ctx)
ctx.update(economics.render_tea_report(**ctx))
summary.render_overview(**ctx)
sources.render(**ctx)
