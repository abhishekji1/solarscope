"""Orchestration: GeoJSON site records -> local geometry -> layout / energy / finance results."""
from __future__ import annotations

import math
import secrets
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import shapely
from shapely.geometry import mapping

from . import energy, finance, layout, shading
from .geo import GeometryError, LocalFrame, polygon_from_geojson
from .schemas import EstimateRequest, LayoutRequest

PANEL_PRESETS = [
    {"id": "generic_550", "label": "550 W mono (2278 × 1134 mm)", "width_m": 1.134, "length_m": 2.278, "power_w": 550},
    {"id": "generic_440", "label": "440 W mono (1762 × 1134 mm)", "width_m": 1.134, "length_m": 1.762, "power_w": 440},
    {"id": "generic_400", "label": "400 W mono (1722 × 1134 mm)", "width_m": 1.134, "length_m": 1.722, "power_w": 400},
    {"id": "generic_600", "label": "600 W TOPCon (2382 × 1134 mm)", "width_m": 1.134, "length_m": 2.382, "power_w": 600},
    {"id": "compact_335", "label": "335 W compact (1690 × 996 mm)", "width_m": 0.996, "length_m": 1.690, "power_w": 335},
]

CURRENCY_DEFAULTS = {
    "INR": {"symbol": "₹", "capex_per_kwp": 55000, "import_tariff": 7.5, "export_tariff": 3.0,
            "inverter_cost_per_kwp": 6000, "subsidy_scheme": "pm_surya_ghar", "grid_emission_factor_kg_per_kwh": 0.71,
            "annual_consumption_kwh": 4800, "note": "Indicative Indian residential figures (2026); edit to match your quote and tariff."},
    "USD": {"symbol": "$", "capex_per_kwp": 2800, "import_tariff": 0.17, "export_tariff": 0.05,
            "inverter_cost_per_kwp": 250, "subsidy_scheme": "none", "grid_emission_factor_kg_per_kwh": 0.37,
            "annual_consumption_kwh": 10500, "note": "Indicative US residential figures; incentives vary by state."},
    "EUR": {"symbol": "€", "capex_per_kwp": 1400, "import_tariff": 0.30, "export_tariff": 0.08,
            "inverter_cost_per_kwp": 150, "subsidy_scheme": "none", "grid_emission_factor_kg_per_kwh": 0.25,
            "annual_consumption_kwh": 3500, "note": "Indicative EU residential figures; check national schemes."},
}


MAX_OBSTACLE_VERTICES = 256  # per obstacle on input
OBSTACLE_SIMPLIFY_TO = 64  # vertices after simplification (shadow cost scales with edges)


def _simplify_to(poly, max_vertices: int, start_tol: float):
    """Douglas-Peucker with a growing tolerance until the ring has at most `max_vertices` vertices."""
    tol, out = start_tol, poly
    while len(out.exterior.coords) - 1 > max_vertices and tol < 1.0:
        out = poly.simplify(tol, preserve_topology=True)
        tol *= 2
    return out if out.is_valid and not out.is_empty else poly.convex_hull


def _obstacles_local(frame: LocalFrame, obstacles: list[dict]):
    shading_obs, keepouts = [], []
    for o in obstacles:
        poly = frame.to_local(polygon_from_geojson(o["geometry"], MAX_OBSTACLE_VERTICES))
        poly = _simplify_to(poly, OBSTACLE_SIMPLIFY_TO, 0.02)
        h = float(o.get("height_m") or 0.0)
        if h > 0 and o.get("kind") != "keepout":
            shading_obs.append((poly, h))
        else:
            keepouts.append(poly)
    return shading_obs, keepouts


def _fc(features):
    return {"type": "FeatureCollection", "features": features}


def _clean_geojson(poly) -> dict:
    """Store only validated, rounded coordinates (never the raw client dict)."""
    return mapping(shapely.set_precision(poly, 1e-8))


def sanitize_site(roof: dict, obstacles: list[dict]) -> tuple[dict, list[dict], dict]:
    """Validate roof + obstacles, returning cleaned copies and a geometry summary."""
    poly = polygon_from_geojson(roof["geometry"])
    c = poly.centroid
    frame = LocalFrame(lat0=c.y, lon0=c.x)
    local = frame.to_local(poly)
    if local.area > layout.MAX_ROOF_AREA_M2:
        raise GeometryError(f"roof area {local.area:.0f} m² exceeds the {layout.MAX_ROOF_AREA_M2:.0f} m² limit")
    if local.area < 4:
        raise GeometryError("roof is smaller than 4 m²")
    clean_obs = []
    for i, o in enumerate(obstacles):
        op = polygon_from_geojson(o["geometry"], MAX_OBSTACLE_VERTICES)
        if not op.intersects(poly):
            raise GeometryError(f"obstacle {i + 1} does not touch the roof")
        clean_obs.append({**o, "geometry": _clean_geojson(op)})
    clean_roof = {**roof, "geometry": _clean_geojson(poly)}
    summary = {"lat": c.y, "lon": c.x, "roof_area_m2": local.area, "perimeter_m": local.length}
    return clean_roof, clean_obs, summary


def run_layout(site: dict, req: LayoutRequest) -> tuple[dict, dict]:
    roof = req.roof.model_dump() if req.roof else site["roof"]
    obstacles = [o.model_dump() for o in req.obstacles] if req.obstacles is not None else site.get("obstacles", [])
    roof, obstacles, summary = sanitize_site(roof, obstacles)
    lat, lon = summary["lat"], summary["lon"]
    frame = LocalFrame(lat0=lat, lon0=lon)
    roof_local = frame.to_local(polygon_from_geojson(roof["geometry"]))
    shade_obs, keepouts = _obstacles_local(frame, obstacles)
    parapet = layout.parapet_obstacles(_simplify_to(roof_local, 128, 0.02), roof.get("parapet_height_m", 0.0))
    all_shading = shade_obs + parapet
    usable, exclusions = layout.usable_area(roof_local, shade_obs, keepouts, req.setback_m, req.obstacle_clearance_m)

    p = req.panel
    spec = layout.PanelSpec(width_m=min(p.width_m, p.length_m), length_m=max(p.width_m, p.length_m),
                            power_w=p.power_w, gap_m=p.gap_m, orientation=p.orientation)
    if roof.get("roof_type") == "pitched":
        mount = layout.Mounting(kind="flush", tilt_deg=roof.get("pitch_deg", 20.0),
                                azimuth_deg=roof.get("face_azimuth_deg", 180.0), azimuth_mode="manual",
                                row_gap_m=req.mounting.row_gap_m, extra_row_gap_m=req.mounting.extra_row_gap_m)
    else:
        m = req.mounting
        mount = layout.Mounting(kind="rack" if m.tilt_deg > 0.5 else "flush", tilt_deg=m.tilt_deg,
                                azimuth_deg=m.azimuth_deg, azimuth_mode=m.azimuth_mode,
                                row_gap_m=m.row_gap_m, extra_row_gap_m=m.extra_row_gap_m)
    max_panels = req.max_panels
    if req.target_kwp:
        cap = max(1, int(math.floor(req.target_kwp * 1000 / spec.power_w + 1e-9)))
        max_panels = min(max_panels, cap) if max_panels else cap

    res = layout.optimise_layout(usable, roof_local, lat, lon, spec, mount, all_shading, req.algorithm,
                                 max_shade=req.max_shade, max_panels=max_panels)
    n = len(res.panels)
    kwp = n * spec.power_w / 1000.0
    panel_area = n * spec.width_m * spec.length_m
    footprint = sum(b.area for b in res.panels)
    samples = shading.sun_samples(round(lat, 3), round(lon, 3), round(res.tilt_deg, 1), round(res.azimuth_deg, 1), 60)
    shadows = res.shadows if res.panels else shading.shadow_set(all_shading, samples)
    shade_cells = shading.shade_grid(roof_local, shadows, cell=0.5) if shadows else []

    panels_fc = _fc([
        {"type": "Feature", "geometry": mapping(frame.to_lonlat(b)),
         "properties": {"id": i + 1, "shade_loss": round(float(f), 4)}}
        for i, (b, f) in enumerate(zip(res.panels, res.shade))
    ])
    shade_fc = _fc([
        {"type": "Feature", "geometry": mapping(frame.to_lonlat(c)), "properties": {"shade": round(f, 3)}}
        for c, f in shade_cells
    ])
    mean_shade = float(np.mean(res.shade)) if n else 0.0
    metrics = {
        "roof_area_m2": roof_local.area,
        "usable_area_m2": usable.area,
        "excluded_area_m2": roof_local.area - usable.area,
        "panel_count": n,
        "kwp": kwp,
        "module_area_m2": panel_area,
        "utilization_pct": 100.0 * footprint / usable.area if usable.area > 0 else 0.0,
        "ground_coverage_ratio": footprint / roof_local.area if roof_local.area > 0 else 0.0,
        "area_factor_estimate_panels": layout.area_factor_estimate(usable.area, spec),
        "row_pitch_m": res.row_pitch_m,
        "row_gap_m": res.row_gap_m,
        "azimuth_deg": res.azimuth_deg,
        "tilt_deg": res.tilt_deg,
        "orientation": res.orientation,
        "mounting": mount.kind,
        "algorithm": res.algorithm,
        "mean_shade_loss_pct": 100.0 * mean_shade,
        "beam_share_clear_sky": samples.beam_share,
        "runtime_ms": res.runtime_ms,
    }
    layout_record = {
        "request": req.model_dump(exclude={"roof", "obstacles"}),
        "metrics": metrics,
        "alternatives": res.alternatives,
        "panels": panels_fc,
        "usable": mapping(frame.to_lonlat(usable)) if not usable.is_empty else None,
        "exclusions": mapping(frame.to_lonlat(exclusions)) if not exclusions.is_empty else None,
        "shade_map": shade_fc,
        "id": secrets.token_hex(6),
        "computed_at": time.time(),
    }
    patch = {"roof": roof, "obstacles": obstacles, "layout": layout_record, "estimate": None, "summary": summary,
             "location": {**site.get("location", {}), "lat": lat, "lon": lon}}
    return patch, layout_record


def _layout_metrics(site: dict) -> dict:
    lay = site.get("layout")
    if not lay or not lay["metrics"]["panel_count"]:
        raise ValueError("compute a layout with at least one panel first")
    return lay["metrics"]


def prefetch(site: dict, req: EstimateRequest, allow_network: bool = True):
    """Network part of an estimate (weather + PVGIS cross-check, concurrently). No CPU-heavy work."""
    m = _layout_metrics(site)
    lat, lon = site["location"]["lat"], site["location"]["lon"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_cross = (pool.submit(energy.pvgis_crosscheck, lat, lon, m["kwp"], m["tilt_deg"], m["azimuth_deg"],
                                 req.losses_pct, req.inverter_eff) if req.crosscheck and allow_network else None)
        w = energy.get_weather(lat, lon, allow_network=allow_network)
        cross = fut_cross.result() if fut_cross else None
    return w, cross


def run_estimate(site: dict, req: EstimateRequest, weather=None, cross=None) -> tuple[dict, dict]:
    m = _layout_metrics(site)
    lat, lon = site["location"]["lat"], site["location"]["lon"]
    kwp = m["kwp"]
    spec = energy.SystemSpec(kwp=kwp, tilt_deg=m["tilt_deg"], azimuth_deg=m["azimuth_deg"],
                             losses_pct=req.losses_pct, gamma_pdc=req.gamma_pdc, inverter_eff=req.inverter_eff,
                             dc_ac_ratio=req.dc_ac_ratio, albedo=req.albedo,
                             mounting="rack" if m["mounting"] == "rack" else "flush",
                             shade_beam_loss=m["mean_shade_loss_pct"] / 100.0, dc_model=req.dc_model)
    w = weather if weather is not None else energy.get_weather(lat, lon, allow_network=False)
    e = energy.simulate(lat, lon, spec, w)
    cross = dict(cross) if cross else None
    has_obs = bool(site.get("obstacles")) or site["roof"].get("parapet_height_m", 0) > 0
    unc = energy.uncertainty(e["annual_kwh"], w.confidence, site["roof"].get("source", "drawn"), has_obs)
    if cross:
        cross["note"] = "PVGIS models an unshaded free-standing array; SolarScope adds obstacle shading."
        cross["difference_pct"] = 100.0 * (e["annual_kwh"] / cross["annual_kwh"] - 1) if cross["annual_kwh"] else None
    f_in = finance.FinanceInputs.from_dict(req.finance.resolved())
    fin = finance.evaluate(kwp, e["annual_kwh"], f_in)
    sens = finance.sensitivity(kwp, e["annual_kwh"], f_in)
    fin_p90 = finance.evaluate(kwp, unc["p90_kwh"], f_in)
    est = {
        "system": {"kwp": kwp, "panel_count": m["panel_count"], "tilt_deg": m["tilt_deg"],
                   "azimuth_deg": m["azimuth_deg"], "mounting": m["mounting"]},
        "energy": e,
        "uncertainty": unc,
        "crosscheck": cross,
        "finance": fin,
        "finance_p90": {k: fin_p90[k] for k in ("simple_payback_years", "npv", "irr", "lcoe_per_kwh")},
        "sensitivity": sens,
        "assumptions": {"model": req.model_dump(exclude={"finance"}), "finance": fin["inputs"]},
        "layout_id": site["layout"].get("id"),
        "computed_at": time.time(),
    }
    return {"estimate": est}, est


def stateless_finance(kwp: float, annual_kwh: float, f: dict) -> dict:
    fi = finance.FinanceInputs.from_dict(f)
    out = finance.evaluate(kwp, annual_kwh, fi)
    out["sensitivity"] = finance.sensitivity(kwp, annual_kwh, fi)
    return out
