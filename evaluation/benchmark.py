"""Reproducible evaluation for the blueprint's research questions.

1. Layout: naive area-factor estimate vs grid vs offset search vs row-shift vs CP-SAT on seeded
   synthetic roofs (rectangles, L-shapes, irregular polygons; random obstacles). Metrics: module
   count, utilisation, mean shade loss, runtime. Every layout is checked for feasibility.
2. Energy: SolarScope (pvlib, PVGIS TMY weather) vs PVGIS PVcalc (independent model chain) for a
   set of cities. This is a model-to-model comparison, NOT a validation against metered data.

Usage (from the repo root):
    python evaluation/benchmark.py --roofs 40 --seed 7 [--energy]
Writes evaluation/results/*.json and prints Markdown tables.
"""
from __future__ import annotations

import argparse
import json
import statistics as st
import sys
import time
from pathlib import Path

import numpy as np
from shapely import affinity
from shapely.geometry import Polygon, box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from solarscope import energy, layout  # noqa: E402

ALGOS = ["grid", "offset", "row_shift", "cpsat"]
LAT, LON = 11.0168, 76.9558  # Coimbatore (blueprint reading list)


def synthetic_roof(rng: np.random.Generator) -> tuple[str, Polygon, list[tuple[Polygon, float]]]:
    kind = rng.choice(["rectangle", "l_shape", "irregular"])
    w, h = rng.uniform(8, 22), rng.uniform(6, 16)
    if kind == "rectangle":
        roof = box(-w / 2, -h / 2, w / 2, h / 2)
    elif kind == "l_shape":
        cx, cy = rng.uniform(0.3, 0.7) * w, rng.uniform(0.3, 0.7) * h
        roof = Polygon([(0, 0), (w, 0), (w, cy), (cx, cy), (cx, h), (0, h)])
        roof = affinity.translate(roof, -w / 2, -h / 2)
    else:
        n = int(rng.integers(6, 10))
        ang = np.sort(rng.uniform(0, 2 * np.pi, n))
        rad = rng.uniform(0.75, 1.0, n)
        roof = Polygon(np.c_[np.cos(ang) * rad * w / 2, np.sin(ang) * rad * h / 2]).buffer(0)
    roof = affinity.rotate(roof, rng.uniform(-40, 40), origin=(0, 0))
    obstacles = []
    for _ in range(int(rng.integers(0, 4))):
        for _try in range(20):
            x, y = rng.uniform(*roof.bounds[0::2]), rng.uniform(*roof.bounds[1::2])
            s = rng.uniform(0.8, 2.5)
            o = box(x, y, x + s, y + s * rng.uniform(0.6, 1.4))
            if roof.buffer(-0.8).contains(o):
                obstacles.append((o, float(rng.uniform(0.5, 2.5))))
                break
    return str(kind), roof, obstacles


def feasible(panels, usable) -> bool:
    u = usable.buffer(1e-6)
    if not all(u.contains(p) for p in panels):
        return False
    for i, a in enumerate(panels):
        for b in panels[i + 1:]:
            if a.intersection(b).area > 1e-6:
                return False
    return True


def run_layout(n_roofs: int, seed: int, azimuth_mode: str = "equator") -> dict:
    rng = np.random.default_rng(seed)
    spec = layout.PanelSpec(orientation="auto")
    rows = []
    for i in range(n_roofs):
        kind, roof, obs = synthetic_roof(rng)
        usable, _ = layout.usable_area(roof, obs, [], 0.6, 0.3)
        mount = layout.Mounting(kind="rack", tilt_deg=12, azimuth_mode=azimuth_mode)
        rec = {"roof": i, "kind": kind, "roof_area": roof.area, "usable_area": usable.area,
               "obstacles": len(obs), "area_factor": layout.area_factor_estimate(usable.area, spec)}
        for algo in ALGOS:
            t = time.perf_counter()
            res = layout.optimise_layout(usable, roof, LAT, LON, spec, mount, obs, algo)
            rec[f"{algo}_count"] = len(res.panels)
            rec[f"{algo}_ms"] = (time.perf_counter() - t) * 1000
            rec[f"{algo}_shade"] = float(np.mean(res.shade)) if len(res.shade) else 0.0
            rec[f"{algo}_feasible"] = feasible(res.panels, usable)
            rec[f"{algo}_util"] = (sum(p.area for p in res.panels) / usable.area) if usable.area else 0
            if algo == "cpsat":
                rec["cpsat_status"] = [a["status"] for a in res.alternatives]
        rows.append(rec)
        print(f"roof {i:3d} {kind:10s} usable {usable.area:6.1f} m² | " +
              " ".join(f"{a}={rec[a + '_count']:3d}" for a in ALGOS) + f" | area-factor={rec['area_factor']}",
              flush=True)
    return {"seed": seed, "n": n_roofs, "azimuth_mode": azimuth_mode, "rows": rows}


def summarise_layout(res: dict) -> str:
    rows = res["rows"]
    base = [r["grid_count"] for r in rows]
    lines = ["| Method | Modules (mean) | vs naive grid | Utilisation | Mean shade loss | Runtime median (ms) | Feasible |",
             "|---|---|---|---|---|---|---|"]
    af = [r["area_factor"] for r in rows]
    lines.append(f"| Area-factor estimate (usable × 0.7 ÷ module) | {st.mean(af):.1f} | "
                 f"{100 * (sum(af) / max(sum(base), 1) - 1):+.1f} % | – | not modelled | – | not a layout |")
    for a in ALGOS:
        c = [r[f"{a}_count"] for r in rows]
        lines.append(
            f"| {a} | {st.mean(c):.1f} | {100 * (sum(c) / max(sum(base), 1) - 1):+.1f} % | "
            f"{100 * st.mean(r[f'{a}_util'] for r in rows):.1f} % | {100 * st.mean(r[f'{a}_shade'] for r in rows):.2f} % | "
            f"{st.median(r[f'{a}_ms'] for r in rows):.0f} | {sum(r[f'{a}_feasible'] for r in rows)}/{len(rows)} |")
    wins = sum(r["cpsat_count"] > r["row_shift_count"] for r in rows)
    ties = sum(r["cpsat_count"] == r["row_shift_count"] for r in rows)
    over = [100 * (r["area_factor"] / r["cpsat_count"] - 1) for r in rows if r["cpsat_count"]]
    statuses = [s for r in rows for s in r["cpsat_status"]]
    lines.append("")
    lines.append(f"CP-SAT vs row-shift: more modules on {wins}/{len(rows)} roofs, equal on {ties}. "
                 f"CP-SAT solves: {statuses.count('optimal')}/{len(statuses)} proven optimal on the lattice. "
                 f"Area-factor estimate error vs CP-SAT layout: mean {st.mean(over):+.1f} %, "
                 f"range {min(over):+.0f} … {max(over):+.0f} %.")
    return "\n".join(lines)


CITIES = [("Coimbatore", 11.0168, 76.9558), ("Chennai", 13.0827, 80.2707), ("Delhi", 28.6139, 77.2090),
          ("Mumbai", 19.0760, 72.8777), ("Bengaluru", 12.9716, 77.5946), ("Jaipur", 26.9124, 75.7873),
          ("Berlin", 52.52, 13.405), ("Madrid", 40.4168, -3.7038), ("Nairobi", -1.2864, 36.8172),
          ("Sydney", -33.8688, 151.2093)]


def run_energy() -> dict:
    rows = []
    for name, lat, lon in CITIES:
        az = 180.0 if lat >= 0 else 0.0
        tilt = round(min(abs(lat), 30), 0)
        w = energy.get_weather(lat, lon)
        ours = energy.simulate(lat, lon, energy.SystemSpec(kwp=5, tilt_deg=tilt, azimuth_deg=az, losses_pct=14), w)
        pvw = energy.simulate(lat, lon, energy.SystemSpec(kwp=5, tilt_deg=tilt, azimuth_deg=az, losses_pct=14,
                                                          dc_model="pvwatts"), w)
        ref = energy.pvgis_crosscheck(lat, lon, 5, tilt, az, 14)
        time.sleep(1.0)  # be polite to PVGIS
        row = {"city": name, "lat": lat, "lon": lon, "tilt": tilt, "weather": w.source,
               "ours_kwh": ours["annual_kwh"], "pvwatts_kwh": pvw["annual_kwh"],
               "pvgis_kwh": ref["annual_kwh"] if ref else None,
               "ours_monthly": ours["monthly_kwh"], "pvgis_monthly": ref["monthly_kwh"] if ref else None}
        if ref:
            row["diff_pct"] = 100 * (ours["annual_kwh"] / ref["annual_kwh"] - 1)
            row["pvwatts_diff_pct"] = 100 * (pvw["annual_kwh"] / ref["annual_kwh"] - 1)
            mo = np.array(ours["monthly_kwh"]) - np.array(ref["monthly_kwh"])
            row["monthly_mae_kwh"] = float(np.mean(np.abs(mo)))
            row["monthly_rmse_kwh"] = float(np.sqrt(np.mean(mo ** 2)))
        rows.append(row)
        print(f"{name:11s} ours {ours['annual_kwh']:7.0f}  pvgis {row['pvgis_kwh'] or float('nan'):7.0f}  "
              f"diff {row.get('diff_pct', float('nan')):+.1f} %", flush=True)
    return {"rows": rows}


def summarise_energy(res: dict) -> str:
    lines = ["| City | Tilt | PVGIS kWh/yr | SolarScope (Huld DC, default) | Diff | Monthly MAE (kWh) | PVWatts DC variant | Diff |",
             "|---|---|---|---|---|---|---|---|"]
    diffs, pdiffs = [], []
    for r in res["rows"]:
        if r.get("pvgis_kwh"):
            diffs.append(r["diff_pct"])
            pdiffs.append(r["pvwatts_diff_pct"])
            lines.append(f"| {r['city']} | {r['tilt']:.0f}° | {r['pvgis_kwh']:,.0f} | {r['ours_kwh']:,.0f} | "
                         f"{r['diff_pct']:+.1f} % | {r['monthly_mae_kwh']:.1f} | {r['pvwatts_kwh']:,.0f} | "
                         f"{r['pvwatts_diff_pct']:+.1f} % |")
        else:
            lines.append(f"| {r['city']} | {r['tilt']:.0f}° | unavailable | {r['ours_kwh']:,.0f} | – | – | – | – |")
    if diffs:
        lines.append("")
        lines.append(f"Huld (default): mean absolute annual difference {st.mean(abs(d) for d in diffs):.1f} % "
                     f"(range {min(diffs):+.1f} … {max(diffs):+.1f} %). PVWatts DC: "
                     f"{st.mean(abs(d) for d in pdiffs):.1f} % (range {min(pdiffs):+.1f} … {max(pdiffs):+.1f} %). "
                     f"n = {len(diffs)}. Losses compared like-for-like (PVGIS loss = 1 − 0.86 × 0.965).")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--roofs", type=int, default=40)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--energy", action="store_true", help="also run the live PVGIS comparison")
    ap.add_argument("--azimuth", default="equator", choices=["equator", "auto", "roof_aligned"],
                    help="module azimuth rule for the layout benchmark")
    args = ap.parse_args()
    out = ROOT / "evaluation" / "results"
    out.mkdir(parents=True, exist_ok=True)
    lay = run_layout(args.roofs, args.seed, args.azimuth)
    suffix = "" if args.azimuth == "equator" else f"_{args.azimuth}"
    (out / f"layout_benchmark{suffix}.json").write_text(json.dumps(lay, indent=1), encoding="utf-8")
    md = [f"## Layout benchmark (azimuth rule: {args.azimuth})",
          f"{args.roofs} seeded synthetic roofs (seed {args.seed}), 550 W modules, 12° racks, "
          "0.6 m setback, 0.3 m obstacle clearance, Coimbatore sun.", "", summarise_layout(lay)]
    if args.energy:
        en = run_energy()
        (out / "energy_vs_pvgis.json").write_text(json.dumps(en, indent=1), encoding="utf-8")
        md += ["", "## Energy model vs PVGIS PVcalc", "5 kWp, equator-facing, 14 % system losses.", "",
               summarise_energy(en)]
    text = "\n".join(md)
    (out / f"summary{suffix}.md").write_text(text + "\n", encoding="utf-8")
    print("\n" + text)


if __name__ == "__main__":
    main()
