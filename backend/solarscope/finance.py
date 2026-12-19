"""25-year cash-flow model for a rooftop PV system. Every assumption is an explicit input."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

SubsidyScheme = Literal["none", "pm_surya_ghar", "pm_surya_ghar_special", "custom"]


@dataclass
class FinanceInputs:
    currency: str = "INR"
    capex_per_kwp: float = 55000.0
    subsidy_scheme: SubsidyScheme = "pm_surya_ghar"
    subsidy_custom: float = 0.0  # absolute amount, used when scheme == custom
    state_subsidy_per_kwp: float = 0.0
    state_subsidy_cap: float = 0.0
    import_tariff: float = 7.5  # per kWh bought from the grid
    export_tariff: float = 3.0  # per kWh exported (net-billing / surplus)
    metering: Literal["net_metering", "net_billing", "gross"] = "net_metering"
    annual_consumption_kwh: float = 4800.0
    self_consumption_share: float = 0.6  # share of generation used on-site (net_billing)
    tariff_escalation: float = 0.03
    om_pct_of_capex: float = 0.01
    om_escalation: float = 0.05
    degradation_first_year: float = 0.0  # LID is already part of the system losses
    degradation_annual: float = 0.005
    inverter_replacement_year: int = 12
    inverter_cost_per_kwp: float = 6000.0
    discount_rate: float = 0.08
    lifetime_years: int = 25
    grid_emission_factor_kg_per_kwh: float = 0.71

    @classmethod
    def from_dict(cls, d: dict | None) -> FinanceInputs:
        d = d or {}
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)


def subsidy_amount(kwp: float, f: FinanceInputs) -> float:
    """Central subsidy. PM Surya Ghar (residential): 30k/kW up to 2 kW, 18k for the 3rd kW, cap 78k.
    Special-category states/UTs: 33k/kW up to 2 kW, 19.8k for the 3rd kW, cap 85.8k.
    Source notes in docs/ASSUMPTIONS.md; verify current figures on pmsuryaghar.gov.in."""
    if f.subsidy_scheme == "none":
        central = 0.0
    elif f.subsidy_scheme == "custom":
        central = max(0.0, f.subsidy_custom)
    else:
        a, b = (30000.0, 18000.0) if f.subsidy_scheme == "pm_surya_ghar" else (33000.0, 19800.0)
        central = a * min(kwp, 2.0) + b * min(max(kwp - 2.0, 0.0), 1.0)
    state = f.state_subsidy_per_kwp * kwp
    if f.state_subsidy_cap > 0:
        state = min(state, f.state_subsidy_cap)
    return central + state


def _year_value(gen: float, f: FinanceInputs, tariff_imp: float, tariff_exp: float) -> tuple[float, float, float]:
    """Return (bill savings + export income, self-consumed kWh, exported kWh) for one year.
    Consumption is taken literally: 0 kWh means every kWh is exported."""
    cons = max(f.annual_consumption_kwh, 0.0)
    if f.metering == "gross":
        return gen * tariff_exp, 0.0, gen
    if f.metering == "net_metering":
        offset = min(gen, cons)
        surplus = max(gen - offset, 0.0)
        return offset * tariff_imp + surplus * tariff_exp, offset, surplus
    # net billing: only instantaneous self-consumption avoids the import tariff
    self_used = min(gen * f.self_consumption_share, cons)
    exported = gen - self_used
    return self_used * tariff_imp + exported * tariff_exp, self_used, exported


def _irr(cash: list[float]) -> float | None:
    def npv(r):
        return sum(c / (1 + r) ** t for t, c in enumerate(cash))

    lo, hi = -0.99, 10.0
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        f_mid = npv(mid)
        if abs(f_mid) < 1e-6:
            break
        if f_lo * f_mid < 0:
            hi, f_hi = mid, f_mid
        else:
            lo, f_lo = mid, f_mid
    return (lo + hi) / 2


def evaluate(kwp: float, annual_kwh_y1: float, f: FinanceInputs) -> dict:
    gross_capex = kwp * f.capex_per_kwp
    subsidy = min(subsidy_amount(kwp, f), gross_capex)
    net_capex = gross_capex - subsidy
    years = []
    cash = [-net_capex]
    cumulative = -net_capex
    disc_cum = -net_capex
    payback = 0.0 if net_capex <= 0 else None
    disc_payback = 0.0 if net_capex <= 0 else None
    gen_total = disc_gen = disc_cost = 0.0
    disc_cost += net_capex
    for y in range(1, f.lifetime_years + 1):
        deg = (1 - f.degradation_first_year) * (1 - f.degradation_annual) ** (y - 1)
        gen = annual_kwh_y1 * deg
        t_imp = f.import_tariff * (1 + f.tariff_escalation) ** (y - 1)
        t_exp = f.export_tariff * (1 + f.tariff_escalation) ** (y - 1) if f.metering != "gross" else f.export_tariff
        value, self_used, exported = _year_value(gen, f, t_imp, t_exp)
        om = gross_capex * f.om_pct_of_capex * (1 + f.om_escalation) ** (y - 1)
        inv = kwp * f.inverter_cost_per_kwp if y == f.inverter_replacement_year else 0.0
        net = value - om - inv
        prev = cumulative
        cumulative += net
        dfac = (1 + f.discount_rate) ** y
        prev_d = disc_cum
        disc_cum += net / dfac
        # payback = the LAST time cumulative cash turns non-negative (a later dip, e.g. an inverter
        # replacement, resets it); None if it ends negative
        if prev < 0 <= cumulative:
            payback = (y - 1) + (-prev / net)
        elif cumulative < 0:
            payback = None
        if prev_d < 0 <= disc_cum:
            disc_payback = (y - 1) + (-prev_d / (net / dfac))
        elif disc_cum < 0:
            disc_payback = None
        gen_total += gen
        disc_gen += gen / dfac
        disc_cost += (om + inv) / dfac
        cash.append(net)
        years.append({"year": y, "generation_kwh": gen, "self_consumed_kwh": self_used, "exported_kwh": exported,
                      "savings": value, "om_cost": om, "inverter_cost": inv, "net_cash_flow": net,
                      "cumulative": cumulative})
    npv = sum(c / (1 + f.discount_rate) ** t for t, c in enumerate(cash))
    irr = _irr(cash)
    lcoe = disc_cost / disc_gen if disc_gen > 0 else None
    return {
        "inputs": asdict(f),
        "gross_capex": gross_capex,
        "subsidy": subsidy,
        "net_capex": net_capex,
        "first_year_savings": years[0]["savings"] if years else 0.0,
        "simple_payback_years": payback,
        "discounted_payback_years": disc_payback,
        "npv": npv,
        "irr": irr,
        "lcoe_per_kwh": lcoe,
        "lifetime_generation_kwh": gen_total,
        "lifetime_net_savings": cumulative + net_capex,
        "co2_avoided_t_lifetime": gen_total * f.grid_emission_factor_kg_per_kwh / 1000.0,
        "years": years,
    }


@dataclass
class Sensitivity:
    rows: list[dict] = field(default_factory=list)


def sensitivity(kwp: float, annual_kwh: float, f: FinanceInputs) -> list[dict]:
    """One-at-a-time ±20 % (yield ±10 %) tornado on payback and NPV."""
    base = evaluate(kwp, annual_kwh, f)
    out = []
    cases = [
        ("Energy yield", "yield", 0.10),
        ("Import tariff", "import_tariff", 0.20),
        ("System cost", "capex_per_kwp", 0.20),
        ("Export tariff", "export_tariff", 0.20),
        ("Discount rate", "discount_rate", 0.20),
    ]
    for label, key, rel in cases:
        res = []
        for sgn in (-1, 1):
            if key == "yield":
                r = evaluate(kwp, annual_kwh * (1 + sgn * rel), f)
            else:
                d = asdict(f)
                d[key] = d[key] * (1 + sgn * rel)
                r = evaluate(kwp, annual_kwh, FinanceInputs(**d))
            res.append(r)
        out.append({"parameter": label, "change": rel,
                    "npv_low": res[0]["npv"], "npv_high": res[1]["npv"],
                    "payback_low": res[0]["simple_payback_years"], "payback_high": res[1]["simple_payback_years"],
                    "npv_base": base["npv"]})
    return out
