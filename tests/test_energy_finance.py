import pytest

from solarscope import energy, finance


def test_offline_weather_fallback_is_flagged_low_confidence():
    w = energy.get_weather(11.0, 77.0)
    assert w.confidence == "low"
    assert len(w.data) == 8760


def test_simulation_plausible_ranges():
    w = energy.get_weather(11.0, 77.0)
    r = energy.simulate(11.0, 77.0, energy.SystemSpec(kwp=5, tilt_deg=12, azimuth_deg=180), w)
    assert 900 < r["specific_yield_kwh_per_kwp"] < 2200
    assert 0.6 < r["performance_ratio"] < 0.95
    assert len(r["monthly_kwh"]) == 12
    assert sum(r["monthly_kwh"]) == pytest.approx(r["annual_kwh"], rel=1e-6)
    assert r["peak_ac_kw"] <= 5 / 1.15 + 1e-6  # AC output never exceeds the AC nameplate (kWp / DC-AC ratio)
    assert len(r["hourly_profile_kw"]) == 24


def test_shading_reduces_energy_and_losses_scale():
    w = energy.get_weather(11.0, 77.0)
    base = energy.simulate(11.0, 77.0, energy.SystemSpec(kwp=5, tilt_deg=12, azimuth_deg=180), w)["annual_kwh"]
    shaded = energy.simulate(11.0, 77.0, energy.SystemSpec(kwp=5, tilt_deg=12, azimuth_deg=180,
                                                           shade_beam_loss=0.2), w)["annual_kwh"]
    lossy = energy.simulate(11.0, 77.0, energy.SystemSpec(kwp=5, tilt_deg=12, azimuth_deg=180, losses_pct=24), w)
    assert shaded < base * 0.9
    assert lossy["annual_kwh"] < base


def test_south_hemisphere_prefers_north_facing():
    w = energy.get_weather(-33.9, 151.2)
    north = energy.simulate(-33.9, 151.2, energy.SystemSpec(kwp=5, tilt_deg=30, azimuth_deg=0), w)["annual_kwh"]
    south = energy.simulate(-33.9, 151.2, energy.SystemSpec(kwp=5, tilt_deg=30, azimuth_deg=180), w)["annual_kwh"]
    assert north > south * 1.2


def test_uncertainty_ordering():
    u = energy.uncertainty(10000, "high", "osm", True)
    assert u["p90_kwh"] < u["p75_kwh"] < u["p50_kwh"] == 10000
    assert 0.05 < u["sigma_rel"] < 0.15
    low = energy.uncertainty(10000, "low", "osm", True)
    assert low["sigma_rel"] > u["sigma_rel"]


@pytest.mark.parametrize("kwp,expected", [(1, 30000), (2, 60000), (2.5, 69000), (3, 78000), (10, 78000)])
def test_pm_surya_ghar_subsidy(kwp, expected):
    assert finance.subsidy_amount(kwp, finance.FinanceInputs()) == pytest.approx(expected)


def test_special_category_and_state_topup():
    f = finance.FinanceInputs(subsidy_scheme="pm_surya_ghar_special", state_subsidy_per_kwp=10000, state_subsidy_cap=30000)
    assert finance.subsidy_amount(5, f) == pytest.approx(85800 + 30000)


def test_finance_core_metrics():
    f = finance.FinanceInputs(tariff_escalation=0, om_pct_of_capex=0, om_escalation=0, degradation_first_year=0,
                              degradation_annual=0, inverter_cost_per_kwp=0, subsidy_scheme="none",
                              annual_consumption_kwh=1e9, capex_per_kwp=50000, import_tariff=8)
    r = finance.evaluate(5, 7000, f)
    # constant 56,000/yr against 250,000 capex -> payback 4.46 years
    assert r["simple_payback_years"] == pytest.approx(250000 / 56000, rel=1e-6)
    assert r["irr"] == pytest.approx(0.2219, abs=2e-3)
    assert r["lcoe_per_kwh"] > 0
    assert len(r["years"]) == 25


def test_net_metering_surplus_paid_at_export_tariff():
    f = finance.FinanceInputs(annual_consumption_kwh=3000, import_tariff=8, export_tariff=2)
    value, used, exported = finance._year_value(5000, f, 8, 2)
    assert (used, exported) == (3000, 2000)
    assert value == 3000 * 8 + 2000 * 2


def test_higher_tariff_shorter_payback_and_zero_yield_never_pays_back():
    base = finance.evaluate(4, 6000, finance.FinanceInputs())
    high = finance.evaluate(4, 6000, finance.FinanceInputs(import_tariff=10))
    assert high["simple_payback_years"] < base["simple_payback_years"]
    none = finance.evaluate(4, 0, finance.FinanceInputs())
    assert none["simple_payback_years"] is None


def test_sensitivity_shape():
    rows = finance.sensitivity(4, 6000, finance.FinanceInputs())
    assert {r["parameter"] for r in rows} >= {"Energy yield", "Import tariff", "System cost"}
    yield_row = next(r for r in rows if r["parameter"] == "Energy yield")
    assert yield_row["npv_low"] < yield_row["npv_base"] < yield_row["npv_high"]


def test_pvgis_aspect_convention():
    # PVGIS aspect: 0 = south, 90 = west, -90 = east
    for az, aspect in [(180, 0), (270, 90), (90, -90), (0, -180)]:
        assert ((az - 180 + 180) % 360) - 180 == aspect


@pytest.mark.live
def test_live_pvgis_matches_model_within_5pct():
    energy._WEATHER_CACHE.clear()
    w = energy.get_weather(28.6139, 77.209)
    assert w.source.startswith("PVGIS")
    ours = energy.simulate(28.6139, 77.209, energy.SystemSpec(kwp=5, tilt_deg=25, azimuth_deg=180), w)["annual_kwh"]
    ref = energy.pvgis_crosscheck(28.6139, 77.209, 5, 25, 180, 14)
    assert ref is not None
    assert abs(ours / ref["annual_kwh"] - 1) < 0.05


def test_payback_resets_after_late_dip_and_none_if_never_recovered():
    f = finance.FinanceInputs(import_tariff=4, annual_consumption_kwh=10000, subsidy_scheme="none",
                              inverter_cost_per_kwp=30000, inverter_replacement_year=12)
    r = finance.evaluate(3, 2250, f)
    cum = [y["cumulative"] for y in r["years"]]
    if r["simple_payback_years"] is not None:
        # after the reported payback year, cumulative cash never goes negative again
        assert all(c >= -1e-6 for c in cum[int(r["simple_payback_years"]):])
    else:
        assert cum[-1] < 0
    never = finance.evaluate(3, 100, finance.FinanceInputs(subsidy_scheme="none"))
    assert never["simple_payback_years"] is None and never["years"][-1]["cumulative"] < 0


def test_zero_consumption_means_all_exported():
    f = finance.FinanceInputs(annual_consumption_kwh=0, import_tariff=8, export_tariff=2)
    assert finance._year_value(5000, f, 8, 2) == (10000, 0.0, 5000)
    nb = finance.FinanceInputs(annual_consumption_kwh=0, metering="net_billing")
    assert finance._year_value(5000, nb, 8, 2)[1] == 0.0


def test_usd_request_does_not_inherit_inr_defaults():
    from solarscope.schemas import FinanceIn

    d = FinanceIn(currency="USD", capex_per_kwp=2800, import_tariff=0.17, export_tariff=0.05).resolved()
    assert d["subsidy_scheme"] == "none" and d["inverter_cost_per_kwp"] == 250
    r = finance.evaluate(5, 7000, finance.FinanceInputs.from_dict(d))
    assert r["subsidy"] == 0 and r["net_capex"] == 14000
    # explicitly sent values win over presets
    d2 = FinanceIn(currency="USD", subsidy_scheme="custom", subsidy_custom=1000).resolved()
    assert d2["subsidy_scheme"] == "custom"


def test_low_confidence_weather_not_cached_forever(monkeypatch):
    w1 = energy.get_weather(12.97, 77.59, allow_network=False)
    assert w1.confidence == "low"
    monkeypatch.setattr(energy, "LOW_CONFIDENCE_TTL_S", 0)
    calls = []
    monkeypatch.setattr(energy, "_fetch_pvgis", lambda lat, lon: calls.append(1) or w1.data)
    w2 = energy.get_weather(12.97, 77.59, allow_network=True)
    assert calls and w2.confidence == "high"


def test_client_errors_are_not_retried():
    class Resp:
        status_code = 400

    class Err(Exception):
        response = Resp()

    n = []

    def boom():
        n.append(1)
        raise Err()

    with pytest.raises(Err):
        energy._retry(boom)
    assert len(n) == 1
