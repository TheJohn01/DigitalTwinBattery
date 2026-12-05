"""Home and business batteries: the site model (site.py) and its link to the TEA."""
import numpy as np
import pandas as pd
import pytest

from battery_twin.economics import (calculate_tea, price_index_from_base, pv_project,
                                    reserve_income_eur_yr, START_YEAR)
from battery_twin.site import (TARIFFS, bill, period_shares, pv_saving, read_load_csv,
                               simulate_site, site_tea_inputs, year_frame)


@pytest.fixture(scope="module")
def home():
    return year_frame("btn_b", 10612, 5.0, "Lisboa")


def test_year_frame_lines_up_load_pv_and_prices(home):
    assert len(home) == 8760 and abs(home["load"].sum() - 10612) < 1e-6
    assert 7000 < home["pv"].sum() < 9000                     # 5 kWp in Lisbon, about 1,600 kWh/kWp
    assert home.loc[home.hour.isin([0, 1, 2, 3]), "pv"].sum() == 0    # no sun at night
    assert 200 < home["summer"].sum() / 24 < 220               # legal summer time, end of March to October


def test_time_periods_follow_the_erse_daily_cycle():
    hours = np.arange(24)
    winter = period_shares(hours, [False] * 24, "tetra")
    summer = period_shares(hours, [True] * 24, "tri")
    assert winter["ponta"][18] == 1 and winter["ponta"][9] == 1 and winter["ponta"][10] == 0.5
    assert winter["super_vazio"][3] == 1 and winter["vazio_normal"][23] == 1
    assert summer["ponta"][11] == 1 and summer["ponta"][10] == 0.5 and summer["vazio"][7] == 1
    for shares in (winter, summer, period_shares(hours, [False] * 24, "bi")):
        assert np.allclose(sum(shares.values()), 1.0)


@pytest.mark.parametrize("mode, tariff", [("self", "BTN simple"), ("tou", "BTE")])
def test_energy_balance_and_window(home, mode, tariff):
    shares = period_shares(home.hour, home.summer, TARIFFS[tariff]["periods"])
    f = simulate_site(home, 10.0, 5.0, dod=0.8, rte=0.9, mode=mode, shares=shares)
    used_pv = home["pv"] - f["export"] - f["charge_pv"]
    # every hour: load = PV used directly + battery + grid (less what the grid charges)
    assert np.allclose(home["load"], used_pv + f["discharge"] + f["import"] - f["charge_grid"])
    assert (f >= -1e-9).all().all()
    stored = np.cumsum((f["charge_pv"] + f["charge_grid"]) * np.sqrt(0.9)
                       - f["discharge"] / np.sqrt(0.9)) + 10 * 0.1
    assert stored.min() >= 10 * 0.1 - 1e-6 and stored.max() <= 10 * 0.9 + 1e-6


def test_no_pv_no_export_and_self_consumption_does_nothing(home):
    dark = home.assign(pv=0.0)
    f = simulate_site(dark, 10.0, 5.0, mode="self")
    assert f["export"].sum() == 0 and f["discharge"].sum() == 0


def test_time_of_use_lowers_the_peak_hour_power_charge():
    shop = year_frame("btn_a", 60000, 0.0)
    shares = period_shares(shop.hour, shop.summer, "tetra")
    f = simulate_site(shop, 60.0, 30.0, mode="tou", shares=shares)
    none = {"import": shop["load"], "export": np.zeros(len(shop))}
    assert bill(shop, f, "BTE")[1] < 0.5 * bill(shop, none, "BTE")[1]
    inputs, saving = site_tea_inputs(shop, f, "BTE", 60.0, 0.9)
    assert inputs["fixed_savings_eur_yr"] > 0 and saving > inputs["fixed_savings_eur_yr"]


def test_tea_gets_the_same_saving_as_the_bill(home):
    f = simulate_site(home, 10.0, 5.0, mode="self")
    inputs, saving = site_tea_inputs(home, f, "BTN simple", 10.0, 0.9)
    tea = calculate_tea(np.ones(20000), capex_eur_kwh=0.0, capacity_kwh=10.0, years=1,
                        income_tax=False, start_year=2026, om_eur_kwh_yr=0.0, warranty_pct=0.0,
                        **inputs)
    year1 = tea["Table"].iloc[0]
    # the first year's net income is the bill saving (in 2026 prices), within the energy left
    # in the battery at the end of the year
    assert abs(year1["EBITDA [€]"] / 1.031 - saving) / saving < 0.02


def test_fixed_savings_count_only_while_the_battery_works():
    curve = np.r_[np.ones(365 * 3), np.full(365 * 12, 0.6)]          # below 70 % from year 4
    base = dict(capex_eur_kwh=0.0, capacity_kwh=10.0, years=6, spread=0.0, income_tax=False)
    a = calculate_tea(curve, **base)["Table"]["Revenue [€]"]
    b = calculate_tea(curve, fixed_savings_eur_yr=100.0, **base)["Table"]["Revenue [€]"]
    extra = (b - a).to_numpy()
    assert (extra[:3] > 99).all() and (extra[3:] == 0).all()     # year 4 starts below 70 %


def test_read_load_csv_checks_its_input():
    t = pd.date_range("2025-01-01", periods=365 * 96, freq="15min")
    df = pd.DataFrame({"t": t, "kwh": 0.1})
    out = read_load_csv(df)
    assert len(out) == 8760 and abs(out.sum() - 0.1 * 96 * 365) / (0.1 * 96 * 365) < 0.01
    with pytest.raises(ValueError):
        read_load_csv(df.head(1000))                               # less than a year
    with pytest.raises(ValueError):
        read_load_csv(df.assign(kwh=-1.0))


def test_a_gap_in_meter_data_is_not_zero_use():
    t = pd.date_range("2025-01-01", periods=365 * 96, freq="15min")
    full = pd.DataFrame({"t": t, "kwh": 0.1})
    gap = full[(full.t < "2025-06-01") | (full.t >= "2025-06-15")]       # two weeks missing
    a, b = read_load_csv(full), read_load_csv(gap)
    assert abs(b.sum() - a.sum()) / a.sum() < 0.01
    assert b.min() > 0                                                    # no zero-filled hours
    with pytest.raises(ValueError):
        read_load_csv(full[(full.t < "2025-03-01") | (full.t >= "2025-05-01")])   # 16 % missing


def test_year_frame_uses_the_chosen_price_year():
    from battery_twin.economics import load_prices, price_files
    first = price_files()[0]
    y = year_frame("btn_c", 3000, 0.0, price_file=first)
    p = load_prices(first)
    jan1 = p[(p.date == p.date.min()) & (p.hour == 1)].price_eur_mwh.iloc[0] / 1000
    assert np.isclose(y.loc[(y.date == "2026-01-01") & (y.hour == 0), "omie"].iloc[0], jan1)


def test_meter_csv_with_semicolons_and_decimal_commas():
    import io
    t = pd.date_range("2025-01-01", periods=366 * 24, freq="h")
    kwh = 0.2 + 0.1 * np.sin(np.arange(len(t)))
    dot = pd.DataFrame({"t": t.strftime("%Y-%m-%d %H:%M"), "kwh": kwh})
    comma = dot.to_csv(sep=";", index=False, decimal=",", float_format="%.6f")
    read = pd.read_csv(io.StringIO(comma), sep=None, engine="python")
    assert np.allclose(read_load_csv(read), read_load_csv(dot), rtol=1e-5)


def test_pv_project_pays_its_cost_from_its_saving(home):
    saving = pv_saving(home, "BTN simple")
    assert 0 < saving < 0.25 * home["pv"].sum()          # below the dearest kWh for every kWh made
    # nothing saved and no O&M: the NPV is minus the investment
    nothing = pv_project(5.0, 1000.0, 0.0, 0.07, om_share=0.0)
    assert nothing["NPV [€]"] == pytest.approx(-nothing["CAPEX [€]"])
    npv = [pv_project(5.0, 1000.0, s, 0.07)["NPV [€]"] for s in (0.0, saving, 2 * saving)]
    assert npv[0] < npv[1] < npv[2]
    # the saving falls with the panels' degradation (0.7 %/year), after inflation
    rev = pv_project(5.0, 1000.0, saving, 0.07)["Table"]["Revenue [€]"].to_numpy()
    index = np.array([price_index_from_base(START_YEAR + y) for y in range(2)])
    assert rev[1] / index[1] / (rev[0] / index[0]) == pytest.approx(0.993)


def test_reserve_income_adds_its_discounted_value_while_the_battery_works():
    assert reserve_income_eur_yr(60, 0.8, 12) == pytest.approx(34.6 / 1000 * 24 * 12 * 365)
    curve = np.r_[np.ones(365 * 2), np.full(365 * 3, 0.6)]          # retired in year 3
    base = dict(capex_eur_kwh=100.0, capacity_kwh=10.0, years=4, wacc=0.07, income_tax=False)
    gain = (calculate_tea(curve, reserve_income_eur_yr=1000.0, **base)["NPV [€]"]
            - calculate_tea(curve, **base)["NPV [€]"])
    by_hand = sum(1000.0 * price_index_from_base(START_YEAR + y - 1) / 1.07 ** y for y in (1, 2))
    assert gain == pytest.approx(by_hand)


def test_meter_csv_with_day_first_dates():
    import io
    t = pd.date_range("2025-01-01", periods=365 * 96, freq="15min")   # starts on 01/01: ambiguous
    rows = [f"{x:%d/%m/%Y %H:%M};0,1" for x in t]
    day_first = pd.read_csv(io.StringIO("data;kwh\n" + "\n".join(rows)), sep=";")
    iso = pd.DataFrame({"t": t.strftime("%Y-%m-%d %H:%M"), "kwh": 0.1})
    assert np.allclose(read_load_csv(day_first), read_load_csv(iso))


def test_eredes_export_is_read_as_kwh_per_interval_start():
    import io
    from battery_twin.site import read_eredes_xlsx
    start = pd.date_range("2025-01-01", periods=365 * 96, freq="15min")
    kw = 1.0 + start.hour.to_numpy()            # differs by hour: a 15-minute shift shows
    end = start + pd.Timedelta(minutes=15)      # the export stamps each interval at its end
    meta = [["Dados Globais", None, None], ["CPE", None, None], ["Intervalo:", "15 min", None],
            ["Data", "Hora", "Consumo medido na IC, Ativa (kW)"]]
    rows = [[f"{t:%Y/%m/%d}", f"{t:%H:%M}", f"{p:g}".replace(".", ",")] for t, p in zip(end, kw)]
    buf = io.BytesIO()
    pd.DataFrame(meta + rows).to_excel(buf, header=False, index=False)
    got = read_load_csv(read_eredes_xlsx(buf))
    want = read_load_csv(pd.DataFrame({"t": start, "kwh": kw * 0.25}))
    assert np.allclose(got, want) and abs(got.sum() - (kw * 0.25).sum()) / got.sum() < 0.01
    buf = io.BytesIO()
    pd.DataFrame({"t": start[:10], "kwh": 0.1}).to_excel(buf, index=False)
    with pytest.raises(ValueError):
        read_eredes_xlsx(buf)
