"""Printable, self-contained HTML site report (inline SVG, no external assets)."""
from __future__ import annotations

import datetime as dt
import html

from shapely.geometry import shape

from .geo import LocalFrame

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _e(x) -> str:
    return html.escape(str(x), quote=True)


def _n(x, d=0):
    if x is None:
        return "—"
    return f"{x:,.{d}f}"


def _layout_svg(site: dict, w: int = 520, h: int = 360) -> str:
    lat, lon = site["location"]["lat"], site["location"]["lon"]
    fr = LocalFrame(lat0=lat, lon0=lon)
    roof = fr.to_local(shape(site["roof"]["geometry"]))
    minx, miny, maxx, maxy = roof.bounds
    pad = 1.0
    sx = (w - 20) / max(maxx - minx + 2 * pad, 1e-6)
    sy = (h - 20) / max(maxy - miny + 2 * pad, 1e-6)
    s = min(sx, sy)

    def path(geom):
        polys = [geom] if geom.geom_type == "Polygon" else list(getattr(geom, "geoms", []))
        d = []
        for p in polys:
            for ring in [p.exterior, *p.interiors]:
                pts = [f"{10 + (x - minx + pad) * s:.1f},{h - 10 - (y - miny + pad) * s:.1f}" for x, y in ring.coords]
                d.append("M" + " L".join(pts) + " Z")
        return " ".join(d)

    parts = [f'<path d="{path(roof)}" fill="#eef2f7" stroke="#334155" stroke-width="1.5"/>']
    lay = site.get("layout") or {}
    if lay.get("exclusions"):
        ex = fr.to_local(shape(lay["exclusions"]))
        parts.append(f'<path d="{path(ex)}" fill="#fecaca" fill-opacity="0.55" stroke="none" fill-rule="evenodd"/>')
    for o in site.get("obstacles", []):
        g = fr.to_local(shape(o["geometry"]))
        parts.append(f'<path d="{path(g)}" fill="#64748b" stroke="#1e293b" stroke-width="1"/>')
    for f in (lay.get("panels") or {}).get("features", []):
        g = fr.to_local(shape(f["geometry"]))
        loss = f["properties"].get("shade_loss", 0)
        col = "#1d4ed8" if loss < 0.05 else "#7c3aed" if loss < 0.15 else "#c026d3"
        parts.append(f'<path d="{path(g)}" fill="{col}" stroke="#e0e7ff" stroke-width="0.6"/>')
    # north arrow + scale bar (5 m)
    bar = 5 * s
    parts.append(f'<g font-size="11" fill="#334155"><path d="M{w-25},40 l6,-18 l6,18 l-6,-5 z" fill="#334155"/>'
                 f'<text x="{w-23}" y="54">N</text>'
                 f'<rect x="12" y="{h-18}" width="{bar:.1f}" height="4" fill="#334155"/>'
                 f'<text x="12" y="{h-22}">5 m</text></g>')
    return f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="Roof layout plan">{"".join(parts)}</svg>'


def _monthly_svg(monthly: list[float], cross: list[float] | None, w: int = 520, h: int = 200) -> str:
    top = max(monthly + (cross or [])) or 1
    bw = (w - 40) / 12
    out = []
    for i, v in enumerate(monthly):
        bh = (h - 40) * v / top
        x = 30 + i * bw
        out.append(f'<rect x="{x + 4:.1f}" y="{h - 20 - bh:.1f}" width="{bw - 8:.1f}" height="{bh:.1f}" fill="#f59e0b" rx="2"/>')
        out.append(f'<text x="{x + bw / 2:.1f}" y="{h - 6}" font-size="10" text-anchor="middle" fill="#475569">{MONTHS[i]}</text>')
        if cross:
            cy = h - 20 - (h - 40) * cross[i] / top
            out.append(f'<circle cx="{x + bw / 2:.1f}" cy="{cy:.1f}" r="3" fill="#0f172a"/>')
    return f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="Monthly energy">{"".join(out)}</svg>'


def render(site: dict, base_url: str = "") -> str:
    lay = site.get("layout") or {}
    est = site.get("estimate") or {}
    m = lay.get("metrics", {})
    e = est.get("energy", {})
    fin = est.get("finance", {})
    unc = est.get("uncertainty", {})
    cross = est.get("crosscheck")
    cur = _e((fin.get("inputs") or {}).get("currency", ""))
    name = _e(site.get("name") or site.get("address") or f"Site {site['id']}")
    created = dt.datetime.fromtimestamp(site.get("updated_at", 0), dt.UTC).strftime("%Y-%m-%d %H:%M UTC")
    rows_sys = [
        ("Roof area", f"{_n(m.get('roof_area_m2'), 1)} m²"),
        ("Usable area (after setbacks & obstacles)", f"{_n(m.get('usable_area_m2'), 1)} m²"),
        ("Modules", f"{_n(m.get('panel_count'))} ({_e(m.get('orientation', ''))}, {_e(m.get('mounting', ''))})"),
        ("Installed capacity", f"{_n(m.get('kwp'), 2)} kWp"),
        ("Tilt / azimuth", f"{_n(m.get('tilt_deg'), 1)}° / {_n(m.get('azimuth_deg'), 0)}°"),
        ("Row pitch / gap", f"{_n(m.get('row_pitch_m'), 2)} m / {_n(m.get('row_gap_m'), 2)} m"),
        ("Mean obstacle shading (beam)", f"{_n(m.get('mean_shade_loss_pct'), 1)} %"),
        ("Layout algorithm", _e(m.get("algorithm", "—"))),
    ]
    rows_energy = [
        ("Annual energy (P50)", f"{_n(e.get('annual_kwh'))} kWh"),
        ("P90 (90 % exceedance)", f"{_n(unc.get('p90_kwh'))} kWh"),
        ("Specific yield", f"{_n(e.get('specific_yield_kwh_per_kwp'))} kWh/kWp"),
        ("Performance ratio", _n(e.get("performance_ratio"), 2)),
        ("Plane-of-array irradiation", f"{_n(e.get('poa_kwh_m2'))} kWh/m²"),
        ("Weather data", _e(e.get("weather_source", "—"))),
    ]
    if cross:
        rows_energy.append(("PVGIS cross-check (unshaded)", f"{_n(cross.get('annual_kwh'))} kWh "
                                                             f"({_n(cross.get('difference_pct'), 1)} % difference)"))
    rows_fin = [
        ("Gross system cost", f"{cur} {_n(fin.get('gross_capex'))}"),
        ("Subsidy", f"{cur} {_n(fin.get('subsidy'))}"),
        ("Net cost", f"{cur} {_n(fin.get('net_capex'))}"),
        ("First-year savings", f"{cur} {_n(fin.get('first_year_savings'))}"),
        ("Simple payback", f"{_n(fin.get('simple_payback_years'), 1)} years"),
        ("NPV", f"{cur} {_n(fin.get('npv'))}"),
        ("IRR", f"{_n((fin.get('irr') or 0) * 100, 1)} %" if fin.get("irr") is not None else "—"),
        ("LCOE", f"{cur} {_n(fin.get('lcoe_per_kwh'), 2)} /kWh"),
        ("CO₂ avoided (lifetime)", f"{_n(fin.get('co2_avoided_t_lifetime'), 1)} t"),
    ]

    def table(rows):
        return "<table>" + "".join(f"<tr><th>{_e(k)}</th><td>{v}</td></tr>" for k, v in rows) + "</table>"

    assumptions = (fin.get("inputs") or {})
    assumption_rows = "".join(f"<tr><th>{_e(k)}</th><td>{_e(v)}</td></tr>" for k, v in assumptions.items())
    monthly = _monthly_svg(e["monthly_kwh"], cross["monthly_kwh"] if cross else None) if e.get("monthly_kwh") else ""
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>SolarScope report – {name}</title>
<style>
body{{font:14px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#0f172a;max-width:900px;margin:24px auto;padding:0 16px}}
h1{{font-size:24px;margin:0}} h2{{font-size:16px;margin:28px 0 8px;border-bottom:2px solid #f59e0b;padding-bottom:4px}}
.meta{{color:#475569}} .grid{{display:grid;grid-template-columns:1fr 1fr;gap:20px}}
table{{border-collapse:collapse;width:100%}} th,td{{text-align:left;padding:5px 8px;border-bottom:1px solid #e2e8f0;vertical-align:top}}
th{{font-weight:500;color:#334155;width:55%}} .note{{background:#fffbeb;border:1px solid #fde68a;padding:10px 12px;border-radius:8px}}
.small{{font-size:12px;color:#475569}} @media print{{.noprint{{display:none}}}} @media(max-width:700px){{.grid{{grid-template-columns:1fr}}}}
</style></head><body>
<p class="noprint"><button onclick="window.print()">Print / save as PDF</button></p>
<h1>☀ SolarScope preliminary rooftop report</h1>
<div class="meta">{name} · {site['location']['lat']:.5f}, {site['location']['lon']:.5f} · generated {created} · site id {_e(site['id'])}</div>
<p class="note"><b>Preliminary estimate only.</b> Not a structural, electrical or shading survey. Roof geometry is
{_e(site['roof'].get('source', 'drawn'))}-derived and has not been surveyed; obstacle heights are user-supplied.
Confirm with a site visit and a licensed installer before purchase.</p>
<div class="grid"><div><h2>Layout plan</h2>{_layout_svg(site)}
<p class="small">Blue: modules (darker purple = more shading) · grey: obstacles · red: excluded area (setbacks, clearances).</p></div>
<div><h2>System</h2>{table(rows_sys)}</div></div>
<div class="grid"><div><h2>Energy</h2>{table(rows_energy)}</div>
<div><h2>Monthly generation (kWh)</h2>{monthly}<p class="small">Bars: SolarScope (pvlib, shaded). Dots: PVGIS cross-check (unshaded).</p></div></div>
<h2>Financial summary</h2>{table(rows_fin)}
<h2>Financial assumptions</h2><table>{assumption_rows}</table>
<h2>Method & limitations</h2>
<p class="small">Weather: {_e(e.get('weather_source', '—'))}. Model: pvlib Perez transposition, Faiman cell temperature, PVWatts DC/AC,
obstacle shadows cast from user-entered heights at representative sun positions (no DSM). Uncertainty combines inter-annual weather,
irradiance-data, model, geometry and shading components (σ = {_n((unc.get('sigma_rel') or 0) * 100, 1)} %).
Subsidy and tariff figures are editable assumptions, not quotes. Map data © OpenStreetMap contributors.</p>
</body></html>"""
