"""Request models (validated, bounded) for the public API."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

GeoJSON = dict[str, Any]


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Obstacle(_M):
    geometry: GeoJSON
    height_m: float = Field(1.0, ge=0, le=40, description="height above the roof surface; 0 = keep-out only")
    kind: Literal["tank", "stair_room", "ac_unit", "chimney", "skylight", "tree", "existing_panels",
                  "keepout", "other"] = "other"
    label: str | None = Field(None, max_length=60)


class RoofIn(_M):
    geometry: GeoJSON
    source: Literal["osm", "drawn", "manual_dims", "surveyed"] = "drawn"
    roof_type: Literal["flat", "pitched"] = "flat"
    pitch_deg: float = Field(0.0, ge=0, le=60)
    face_azimuth_deg: float = Field(180.0, ge=0, le=360, description="direction the pitched roof face looks to")
    parapet_height_m: float = Field(0.0, ge=0, le=3)


class SiteCreate(_M):
    name: str | None = Field(None, max_length=120)
    address: str | None = Field(None, max_length=300)
    roof: RoofIn
    obstacles: list[Obstacle] = Field(default_factory=list, max_length=60)


class PanelIn(_M):
    preset: str | None = None
    width_m: float = Field(1.134, ge=0.4, le=2.5)
    length_m: float = Field(2.278, ge=0.6, le=3.0)
    power_w: float = Field(550, ge=50, le=900)
    gap_m: float = Field(0.02, ge=0, le=0.5)
    orientation: Literal["portrait", "landscape", "auto"] = "auto"


class MountIn(_M):
    tilt_deg: float = Field(12.0, ge=0, le=60, description="rack tilt for flat roofs (pitched roofs use the pitch)")
    azimuth_mode: Literal["auto", "equator", "roof_aligned", "manual"] = "auto"
    azimuth_deg: float = Field(180.0, ge=0, le=360)
    row_gap_m: float | None = Field(None, ge=0, le=10)
    extra_row_gap_m: float = Field(0.0, ge=0, le=3)


class LayoutRequest(_M):
    roof: RoofIn | None = None
    obstacles: list[Obstacle] | None = Field(None, max_length=60)
    panel: PanelIn = Field(default_factory=PanelIn)
    mounting: MountIn = Field(default_factory=MountIn)
    setback_m: float = Field(0.6, ge=0, le=5)
    obstacle_clearance_m: float = Field(0.3, ge=0, le=3)
    algorithm: Literal["auto", "grid", "offset", "row_shift", "cpsat"] = "auto"
    max_shade: float = Field(0.35, ge=0, le=1, description="drop module positions losing more beam light than this")
    max_panels: int | None = Field(None, ge=1, le=3000)
    target_kwp: float | None = Field(None, gt=0, le=1000)


class FinanceIn(_M):
    currency: str = Field("INR", max_length=6)
    capex_per_kwp: float = Field(55000, ge=0, le=1e7)
    subsidy_scheme: Literal["none", "pm_surya_ghar", "pm_surya_ghar_special", "custom"] = "pm_surya_ghar"
    subsidy_custom: float = Field(0, ge=0, le=1e9)
    state_subsidy_per_kwp: float = Field(0, ge=0, le=1e7)
    state_subsidy_cap: float = Field(0, ge=0, le=1e9)
    import_tariff: float = Field(7.5, ge=0, le=1e4)
    export_tariff: float = Field(3.0, ge=0, le=1e4)
    metering: Literal["net_metering", "net_billing", "gross"] = "net_metering"
    annual_consumption_kwh: float = Field(4800, ge=0, le=1e8)
    self_consumption_share: float = Field(0.6, ge=0, le=1)
    tariff_escalation: float = Field(0.03, ge=-0.2, le=0.3)
    om_pct_of_capex: float = Field(0.01, ge=0, le=0.2)
    om_escalation: float = Field(0.05, ge=-0.2, le=0.3)
    degradation_first_year: float = Field(0.0, ge=0, le=0.1, description="extra first-year loss; LID is already in system losses")
    degradation_annual: float = Field(0.005, ge=0, le=0.05)
    inverter_replacement_year: int = Field(12, ge=0, le=40)
    inverter_cost_per_kwp: float = Field(6000, ge=0, le=1e6)
    discount_rate: float = Field(0.08, ge=0, le=0.5)
    lifetime_years: int = Field(25, ge=1, le=40)
    grid_emission_factor_kg_per_kwh: float = Field(0.71, ge=0, le=2)

    def resolved(self) -> dict:
        """Field values with currency-specific defaults for every field the client did not send
        (the class defaults are the INR preset; e.g. a USD request must not inherit ₹ subsidies)."""
        from .service import CURRENCY_DEFAULTS

        d = self.model_dump()
        preset = CURRENCY_DEFAULTS.get(self.currency.upper())
        if preset:
            for k, v in preset.items():
                if k in d and k not in self.model_fields_set:
                    d[k] = v
        return d


class EstimateRequest(_M):
    losses_pct: float = Field(14.0, ge=0, le=50)
    gamma_pdc: float = Field(-0.0034, ge=-0.01, le=0)
    inverter_eff: float = Field(0.965, ge=0.8, le=1.0)
    dc_ac_ratio: float = Field(1.15, ge=0.8, le=2.0)
    albedo: float = Field(0.2, ge=0, le=1)
    dc_model: Literal["huld", "pvwatts"] = "huld"
    crosscheck: bool = True
    finance: FinanceIn = Field(default_factory=FinanceIn)


class FinanceRequest(_M):
    kwp: float = Field(..., gt=0, le=1000)
    annual_kwh: float = Field(..., ge=0, le=1e8)
    finance: FinanceIn = Field(default_factory=FinanceIn)


class QuickEstimateRequest(_M):
    lat: float = Field(..., ge=-85, le=85)
    lon: float = Field(..., ge=-180, le=180)
    kwp: float = Field(..., gt=0, le=1000)
    tilt_deg: float = Field(12.0, ge=0, le=60)
    azimuth_deg: float = Field(180.0, ge=0, le=360)
    losses_pct: float = Field(14.0, ge=0, le=50)
