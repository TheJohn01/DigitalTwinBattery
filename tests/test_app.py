"""Smoke test: the dashboard runs end to end for every chemistry."""
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402


APP = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.mark.parametrize("chemistry", ["NMC", "LFP", "NCA", "Na-ion"])
def test_app_runs(chemistry):
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    at.selectbox[0].set_value(chemistry).run()
    at.button[0].click().run()
    assert not at.exception
    assert len(at.metric) >= 4
    # Summary and the Economics second life show the same capacity leaving the car
    left = [m.value for m in at.metric if m.label == "Capacity leaving the car"]
    # sodium-ion shows a range on the Summary (fastest-fading to median cell); its upper end
    # is the value the Economics tab uses
    assert len(left) == 2 and left[0].split("–")[-1] == left[1]
    assert 50 < float(left[1].rstrip(" %")) < 100
    # Compare chemistries shows the same car for this chemistry
    table = [d.value for d in at.dataframe if "Capacity leaving the car" in d.value.columns][0]
    assert table.set_index("Chemistry").loc[chemistry, "Capacity leaving the car"] == left[1]


def test_compare_tab_can_put_every_car_on_its_laboratory_model():
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    at.button[0].click().run()

    def left():
        table = [d.value for d in at.dataframe if "Capacity leaving the car" in d.value.columns][0]
        return table.set_index("Chemistry")["Capacity leaving the car"]

    before = left()
    [c for c in at.checkbox if c.label.startswith("Laboratory ageing models")][0].check().run()
    after = left()
    assert not at.exception
    assert float(after["NMC"].rstrip(" %")) < float(before["NMC"].rstrip(" %"))
    assert after["LFP"] == before["LFP"]


def test_cooling_options_and_sources_tab():
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    cooling = [s for s in at.selectbox if s.label == "Battery cooling"][0]
    cooling.set_value("Immersion cooling").run()
    assert any("Pre-conditioning" in w.value for w in at.sidebar.warning)
    at.button[0].click().run()
    assert not at.exception
    assert any(t.label == "Sources" for t in at.tabs)


def test_storage_depth_of_discharge():
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    at.button[0].click().run()
    npv = lambda: [m.value for m in at.metric if m.label == "Second-life NPV"][0]
    before = npv()
    [s for s in at.slider if s.label.startswith("Storage depth")][0].set_value(50).run()
    assert not at.exception
    assert npv() != before


def test_battery_test_runs_one_cycle_a_day_and_the_car_shows_its_own_cycles():
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    assert not [n for n in at.number_input if n.label == "Cycles per year"]
    # 50 km/day x 0.16 kWh/km = 8 kWh a day from 60 kWh: 365 x 8 / 60 = 49 cycles a year
    assert any("≈ **49 equivalent full cycles a year**" in c.value for c in at.caption)
    at.button[0].click().run()
    assert not at.exception
    assert at.session_state["inputs"][4] == 365 * 8          # cycles a year x years in the car
    assert any("field factors" in c.value for c in at.caption)


def test_weakest_cell_and_price_year_change_the_npv():
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    at.button[0].click().run()
    npv = lambda: [m.value for m in at.metric if m.label == "Net present value"][0]
    base = npv()
    [s for s in at.selectbox if s.label == "Price year (OMIE)"][0].select_index(0).run()
    assert not at.exception and npv() != base
    [s for s in at.selectbox if s.label == "Price year (OMIE)"][0].select_index(-1).run()
    assert npv() == base
    [c for c in at.checkbox if c.label.startswith("Use the weakest cell")][0].check().run()
    [c for c in at.checkbox if c.label.startswith("Add cell-to-cell")][0].check().run()
    assert not at.exception and npv() != base
    assert any("weakest cell" in i.value for i in at.info)


def test_summary_answers_the_three_questions():
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    at.button[0].click().run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    for question in ("Does it last?", "Does it pay?", "Second life?", "Carbon:"):
        assert question in text
    assert {"Second life", "NPV as storage", "Carbon (g CO2eq/kWh)"} <= {m.label for m in at.metric}


def test_used_vehicle_starts_every_curve_at_its_soh():
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    [r for r in at.radio if r.label == "Vehicle"][0].set_value("Used vehicle").run()
    [n for n in at.number_input if n.label == "Battery SOH (%)"][0].set_value(85.0).run()
    at.button[0].click().run()
    assert not at.exception and "error" not in at.session_state
    soh = at.session_state["result"]["projection"]["SOH [%]"]
    assert 84.9 <= soh.iloc[0] <= 85.0 and soh.iloc[1] < soh.iloc[0]
    assert any("bought used at 85 %" in m.value for m in at.markdown)
    # priced like a second-life battery, not a new system
    from battery_twin.economics import system_capex_eur_kwh
    capex = [n for n in at.number_input if n.label.startswith("System cost, CAPEX")][0].value
    assert capex < system_capex_eur_kwh("NMC")


def test_used_battery_below_80_percent_and_a_chemistry_that_never_gets_there():
    # LFP's model never fades to 62 % in this car: its Compare row says so, the rest stays
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    [r for r in at.radio if r.label == "Vehicle"][0].set_value("Used vehicle").run()
    [n for n in at.number_input if n.label == "Battery SOH (%)"][0].set_value(62.0).run()
    at.button[0].click().run()
    assert not at.exception and "error" not in at.session_state
    assert any("In short" in m.value for m in at.markdown)
    assert any(b.label.startswith("📄 Download TEA report") for b in at.get("download_button"))
    table = [d.value for d in at.dataframe if "Capacity leaving the car" in d.value.columns][0]
    assert table.set_index("Chemistry").loc["LFP", "Capacity leaving the car"] == "never falls to 62 %"
    assert [m.value for m in at.metric if m.label == "Cycles until 80 %"] == ["already below when bought"]


def test_path_option_resimulates_the_aged_cell():
    at = AppTest.from_file(APP, default_timeout=600)
    at.run()
    at.button[0].click().run()
    single = at.session_state["result"]["meta"]["cycles_to_80pct"]
    [c for c in at.checkbox if c.label.startswith("Re-simulate the aged cell")][0].check().run()
    at.button[0].click().run()
    assert not at.exception
    assert at.session_state["inputs"][-1] is True
    path = at.session_state["result"]["meta"]["cycles_to_80pct"]
    assert 0.9 * single < path < single                # NMC: about 5 % shorter (398 -> 379)


@pytest.mark.parametrize("case", ["Home: PV self-consumption", "Business: time-of-use and PV"])
def test_home_and_business_use_cases(case):
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    at.button[0].click().run()
    npv_grid = [m.value for m in at.metric if m.label == "Net present value"][0]
    [r for r in at.radio if r.label == "Use case"][0].set_value(case).run()
    assert not at.exception
    npv_site = [m.value for m in at.metric if m.label == "Net present value"][0]
    assert npv_site != npv_grid
    assert any("Bill saving in the first year" in c.value for c in at.caption)
    if case.startswith("Business"):
        assert any("peak-hour power charge" in c.value for c in at.caption)
    # with the PV in the project: the project's NPV is the PV's plus the battery's
    [c for c in at.checkbox if c.label.startswith("Include the PV panels")][0].check().run()
    assert not at.exception
    npv = {m.label: float(m.value.replace("€", "").replace(",", "")) for m in at.metric
           if m.label.startswith("NPV: ")}
    assert npv["NPV: battery (with the PV)"] == float(npv_site.replace("€", "").replace(",", ""))
    assert abs(npv["NPV: PV + battery"] - npv["NPV: PV alone"]
               - npv["NPV: battery (with the PV)"]) <= 1          # each rounded to the euro


def test_grid_battery_with_secondary_reserve_income():
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    at.button[0].click().run()
    npv = lambda: float([m.value for m in at.metric if m.label == "Net present value"][0]
                        .replace("€", "").replace(",", ""))
    before = npv()
    [c for c in at.checkbox if c.label.startswith("Add secondary reserve")][0].check().run()
    assert not at.exception
    assert npv() > before
    assert any(c.value.startswith("Reserve income") for c in at.caption)


def test_choosing_the_number_of_days_never_lowers_the_npv():
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    at.button[0].click().run()
    npv = lambda: float([m.value for m in at.metric if m.label == "Net present value"][0]
                        .replace("€", "").replace(",", ""))
    before = npv()
    [c for c in at.checkbox if c.label.startswith("Choose how many days")][0].check().run()
    assert not at.exception
    assert npv() >= before - 1
    assert any("highest NPV" in c.value for c in at.caption)


def test_both_lives_and_the_charging_price_option():
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    at.button[0].click().run()
    npv = [m.value for m in at.metric if m.label == "Both lives: NPV"]
    cost = [m.value for m in at.metric if m.label == "Car: charging cost"][0]
    assert npv and not at.exception
    [r for r in at.radio if r.label == "Car charging price"][0].set_value("One price").run()
    [n for n in at.number_input if n.label.startswith("Charging price")][0].set_value(0.30).run()
    assert not at.exception
    assert [m.value for m in at.metric if m.label == "Car: charging cost"][0] != cost


def test_summary_carbon_follows_the_battery_of_the_tea():
    # a home battery on its own (shallower) cycle: the carbon per kWh is that battery's, not the
    # storage cycle's of the Environment tab
    at = AppTest.from_file(APP, default_timeout=300)
    at.run()
    at.button[0].click().run()
    carbon = lambda: [m.value for m in at.metric if m.label == "Carbon (g CO2eq/kWh)"][0]
    grid = carbon()
    [r for r in at.radio if r.label == "Use case"][0].set_value("Home: PV self-consumption").run()
    assert not at.exception and carbon() != grid
