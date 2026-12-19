"""Usable-area computation and panel-layout optimisation.

Algorithms (all place identical rectangular modules, rows perpendicular to the
module azimuth):

* ``grid``        – naive baseline: one grid anchored at the bounding-box corner.
* ``offset``      – grid with an exhaustive search over x/y offsets.
* ``row_shift``   – for every candidate row offset, each row picks its own best
                    horizontal shift independently (rows are independent once the
                    row pitch is fixed). Fast, near-optimal for convex roofs.
* ``cpsat``       – OR-Tools CP-SAT maximum-weight independent set over a dense
                    candidate set (fine x/y offsets). Weights reward panel count
                    first and unshaded energy second; panels may break rows,
                    which helps on irregular / L-shaped roofs and around obstacles.
* ``auto``        – row_shift, then CP-SAT warm-started from it; keeps the better.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import Polygon
from shapely.ops import unary_union

from . import shading

Algorithm = Literal["auto", "grid", "offset", "row_shift", "cpsat"]
MAX_ROOF_AREA_M2 = 20000.0
MAX_PANELS = 3000
MAX_CANDIDATES = 6000
MITRE = {"join_style": "mitre", "mitre_limit": 5.0}
LAYOUT_TIME_BUDGET_S = 10.0


@dataclass
class PanelSpec:
    width_m: float = 1.134  # short side
    length_m: float = 2.278  # long side
    power_w: float = 550.0
    gap_m: float = 0.02  # gap between modules in a row
    orientation: Literal["portrait", "landscape", "auto"] = "auto"


@dataclass
class Mounting:
    kind: Literal["flush", "rack"] = "rack"  # flush on pitched roof, or tilted rack on flat roof
    tilt_deg: float = 15.0
    azimuth_deg: float = 180.0
    azimuth_mode: Literal["manual", "equator", "roof_aligned", "auto"] = "auto"
    row_gap_m: float | None = None  # None => automatic (shading rule for racks, 0.05 m for flush)
    extra_row_gap_m: float = 0.0  # maintenance walkway added to automatic gap


@dataclass
class LayoutResult:
    panels: list[Polygon]  # local metric frame
    shade: np.ndarray
    algorithm: str
    orientation: str
    azimuth_deg: float
    tilt_deg: float
    row_pitch_m: float
    row_gap_m: float
    runtime_ms: float
    alternatives: list[dict] = field(default_factory=list)
    shadows: list = field(default_factory=list)  # prepared shadow set for the chosen azimuth (reused for maps)


# ---------------------------------------------------------------- usable area
def usable_area(
    roof: Polygon,
    obstacles: list[tuple[Polygon, float]],
    keepouts: list[Polygon],
    setback_m: float,
    clearance_m: float,
) -> tuple[Polygon, Polygon]:
    """Return (usable, exclusions). Usable = roof shrunk by the edge setback minus buffered obstacles/keep-outs."""
    if roof.area > MAX_ROOF_AREA_M2:
        raise ValueError(f"roof area {roof.area:.0f} m² exceeds the {MAX_ROOF_AREA_M2:.0f} m² limit")
    inner = roof.buffer(-setback_m, **MITRE) if setback_m > 0 else roof
    excl_parts = [p.buffer(clearance_m, **MITRE) if clearance_m > 0 else p for p, _ in obstacles]
    excl_parts += list(keepouts)
    exclusions = unary_union(excl_parts) if excl_parts else Polygon()
    usable = inner.difference(exclusions) if not exclusions.is_empty else inner
    usable = usable.buffer(0)
    return usable, roof.difference(usable).buffer(0)


def parapet_obstacles(roof: Polygon, height_m: float, thickness_m: float = 0.23) -> list[tuple[Polygon, float]]:
    """A parapet wall along the roof edge, modelled as a thin ring obstacle of the given height."""
    if height_m <= 0:
        return []
    ring = roof.difference(roof.buffer(-thickness_m, **MITRE))
    parts = [ring] if isinstance(ring, Polygon) else [g for g in getattr(ring, "geoms", []) if isinstance(g, Polygon)]
    return [(p, height_m) for p in parts if not p.is_empty]


def dominant_edge_azimuths(roof: Polygon) -> list[float]:
    """Azimuths perpendicular to the edges of the roof's minimum rotated rectangle."""
    mrr = roof.minimum_rotated_rectangle
    c = np.asarray(mrr.exterior.coords)
    out = []
    for i in range(2):
        dx, dy = c[i + 1] - c[i]
        edge_bearing = math.degrees(math.atan2(dx, dy)) % 360
        out += [(edge_bearing + 90) % 360, (edge_bearing - 90) % 360]
    return out


def equator_azimuth(lat: float) -> float:
    return 180.0 if lat >= 0 else 0.0


def _angdiff(a, b):
    return abs((a - b + 180) % 360 - 180)


# ---------------------------------------------------------------- packing core
@dataclass
class _Frame:
    poly: Polygon  # usable area rotated so rows run along x
    rot: float
    cw: float  # cell width (along row)
    ch: float  # cell depth (horizontal footprint across row)
    px: float  # column pitch
    py: float  # row pitch


def _contained(prepared: Polygon, x0: np.ndarray, y0: np.ndarray, w: float, h: float) -> np.ndarray:
    # a convex box lies inside a polygon iff all 4 corners are inside and no polygon edge crosses it;
    # check corners vectorised, then confirm survivors exactly.
    eps = 1e-6
    ok = (
        shapely.contains_xy(prepared, x0 + eps, y0 + eps)
        & shapely.contains_xy(prepared, x0 + w - eps, y0 + eps)
        & shapely.contains_xy(prepared, x0 + eps, y0 + h - eps)
        & shapely.contains_xy(prepared, x0 + w - eps, y0 + h - eps)
    )
    idx = np.nonzero(ok)[0]
    if idx.size:
        boxes = shapely.box(x0[idx], y0[idx], x0[idx] + w, y0[idx] + h)
        exact = shapely.contains(prepared, boxes)
        ok[idx] = exact
    return ok


def _grid_positions(fr: _Frame, ox: float, oy: float):
    minx, miny, maxx, maxy = fr.poly.bounds
    xs = np.arange(minx + ox, maxx - fr.cw + 1e-9, fr.px)
    ys = np.arange(miny + oy, maxy - fr.ch + 1e-9, fr.py)
    if xs.size == 0 or ys.size == 0:
        return np.empty(0), np.empty(0)
    X, Y = np.meshgrid(xs, ys)
    X, Y = X.ravel(), Y.ravel()
    ok = _contained(fr.poly, X, Y, fr.cw, fr.ch)
    return X[ok], Y[ok]


def _pack_grid(fr: _Frame):
    return _grid_positions(fr, 0.0, 0.0)


def _pack_offset(fr: _Frame, steps: int = 8):
    best = (np.empty(0), np.empty(0))
    for ox in np.linspace(0, fr.px, steps, endpoint=False):
        for oy in np.linspace(0, fr.py, steps, endpoint=False):
            X, Y = _grid_positions(fr, ox, oy)
            if X.size > best[0].size:
                best = (X, Y)
    return best


def _pack_row_shift(fr: _Frame, y_steps: int = 6, x_steps: int = 8):
    minx, miny, maxx, maxy = fr.poly.bounds
    best = (np.empty(0), np.empty(0))
    xs_base = np.arange(minx, maxx - fr.cw + 1e-9, fr.px)
    if xs_base.size == 0:
        return best
    for oy in np.linspace(0, fr.py, y_steps, endpoint=False):
        ys = np.arange(miny + oy, maxy - fr.ch + 1e-9, fr.py)
        RX, RY = [], []
        for y in ys:
            row_best = np.empty(0)
            for ox in np.linspace(0, fr.px, x_steps, endpoint=False):
                xs = xs_base + ox
                xs = xs[xs + fr.cw <= maxx + 1e-9]
                ok = _contained(fr.poly, xs, np.full(xs.shape, y), fr.cw, fr.ch)
                if ok.sum() > row_best.size:
                    row_best = xs[ok]
            RX.append(row_best)
            RY.append(np.full(row_best.shape, y))
        if RX:
            X, Y = np.concatenate(RX), np.concatenate(RY)
            if X.size > best[0].size:
                best = (X, Y)
    return best


LATTICE_NX = 8  # sub-steps per column pitch (shared by row_shift and cpsat so hints are on-lattice)
LATTICE_NY = 6  # sub-steps per row pitch


def _pack_cpsat(fr: _Frame, weights_fn, hint: tuple[np.ndarray, np.ndarray] | None, time_limit_s: float = 2.5,
                rows_aligned: bool = False):
    """Exact max-weight packing on a lattice with one at-most-one constraint per lattice cell.

    Every candidate sits on a lattice of step (px/NX, py/NY) and its pitch-inflated footprint covers
    exactly NX x NY lattice cells, so two candidates overlap iff they share a cell.
    """

    nx, ny = LATTICE_NX, LATTICE_NY
    sx, sy = fr.px / nx, fr.py / ny
    minx, miny, _, _ = fr.poly.bounds
    cand = []
    for i in range(nx):
        for j in range(ny):
            X, Y = _grid_positions(fr, i * sx, j * sy)
            cand.append(np.stack([X, Y], axis=1))
    C = np.concatenate(cand) if cand else np.empty((0, 2))
    if C.shape[0] == 0:
        return np.empty(0), np.empty(0), "empty"
    if C.shape[0] > MAX_CANDIDATES:
        return None
    ix = np.rint((C[:, 0] - minx) / sx).astype(np.int64)
    iy = np.rint((C[:, 1] - miny) / sy).astype(np.int64)

    w = weights_fn(C)
    if rows_aligned:
        # tilted racks: all rows share one y-offset (continuous rows, as the solstice row-gap rule assumes);
        # solve one model per row offset and keep the best
        best = (np.empty(0), np.empty(0), "empty", -1)
        for j in range(ny):
            sel = (iy % ny) == j
            if not sel.any():
                continue
            sub = _solve_lattice(C[sel], ix[sel], iy[sel], w[sel], nx, ny, hint, minx, miny, sx, sy,
                                 time_limit_s / ny)
            if sub[3] > best[3]:
                best = sub
        return best[0], best[1], best[2]
    X, Y, status, _ = _solve_lattice(C, ix, iy, w, nx, ny, hint, minx, miny, sx, sy, time_limit_s)
    return X, Y, status


def _solve_lattice(C, ix, iy, w, nx, ny, hint, minx, miny, sx, sy, time_limit_s):
    from ortools.sat.python import cp_model

    di, dj = np.meshgrid(np.arange(nx), np.arange(ny), indexing="ij")
    cx = (ix[:, None] + di.ravel()[None, :]).ravel()
    cy = (iy[:, None] + dj.ravel()[None, :]).ravel()
    owner = np.repeat(np.arange(C.shape[0]), nx * ny)
    key = cx * 1_000_003 + cy
    order = np.argsort(key, kind="stable")
    key, owner = key[order], owner[order]
    groups = np.split(owner, np.flatnonzero(np.diff(key)) + 1)
    m = cp_model.CpModel()
    v = [m.NewBoolVar(f"p{i}") for i in range(C.shape[0])]
    seen = set()
    for g in groups:
        if g.size > 1:
            t = tuple(g.tolist())
            if t in seen:
                continue
            seen.add(t)
            m.AddAtMostOne([v[i] for i in t])
    for i in np.flatnonzero(w <= 0):
        m.Add(v[i] == 0)
    m.Maximize(sum(int(wi) * vi for wi, vi in zip(w, v) if wi > 0))
    if hint is not None and hint[0].size:
        hint_set = {(int(a), int(b)) for a, b in zip(np.rint((hint[0] - minx) / sx), np.rint((hint[1] - miny) / sy))}
        for i in range(C.shape[0]):
            m.AddHint(v[i], (int(ix[i]), int(iy[i])) in hint_set)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_s
    solver.parameters.num_workers = 4
    status = solver.Solve(m)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return np.empty(0), np.empty(0), "no solution in time", -1
    sel = np.array([solver.Value(x) for x in v], dtype=bool)
    return (C[sel, 0], C[sel, 1], "optimal" if status == cp_model.OPTIMAL else "feasible (time limit)",
            solver.ObjectiveValue())


# ---------------------------------------------------------------- public API
def _make_frame(usable: Polygon, spec: PanelSpec, orientation: str, tilt: float, azimuth: float,
                row_gap: float) -> _Frame:
    rot = azimuth - 180.0  # rotate so the module faces -y and rows run along x
    poly = affinity.rotate(usable, rot, origin=(0, 0))
    shapely.prepare(poly)
    along, slant = (spec.width_m, spec.length_m) if orientation == "portrait" else (spec.length_m, spec.width_m)
    depth = slant * math.cos(math.radians(tilt))
    return _Frame(poly=poly, rot=rot, cw=along, ch=depth, px=along + spec.gap_m, py=depth + row_gap)


def _boxes_local(fr: _Frame, X: np.ndarray, Y: np.ndarray) -> list[Polygon]:
    boxes = shapely.box(X, Y, X + fr.cw, Y + fr.ch)
    return [affinity.rotate(b, -fr.rot, origin=(0, 0)) for b in boxes]


def compute_row_gap(lat, lon, spec: PanelSpec, mount: Mounting, orientation: str) -> float:
    if mount.row_gap_m is not None:
        return max(0.0, mount.row_gap_m)
    slant = spec.length_m if orientation == "portrait" else spec.width_m
    if mount.kind == "rack":
        g = shading.row_gap_for_racks(lat, lon, mount.tilt_deg, mount.azimuth_deg, slant)
    else:
        g = 0.05
    return g + max(0.0, mount.extra_row_gap_m)


def optimise_layout(
    usable: Polygon,
    roof: Polygon,
    lat: float,
    lon: float,
    spec: PanelSpec,
    mount: Mounting,
    obstacles: list[tuple[Polygon, float]],
    algorithm: Algorithm = "auto",
    max_shade: float = 0.35,
    max_panels: int | None = None,
    time_limit_s: float = 2.5,
) -> LayoutResult:
    t0 = time.perf_counter()
    if usable.is_empty or usable.area < spec.width_m * spec.length_m * 0.5:
        return LayoutResult([], np.zeros(0), algorithm, spec.orientation, mount.azimuth_deg, mount.tilt_deg,
                            0, 0, (time.perf_counter() - t0) * 1000)

    # candidate azimuths
    if mount.azimuth_mode == "manual":  # pitched roofs arrive here as manual (face azimuth)
        azimuths = [mount.azimuth_deg % 360]
    else:
        eq = equator_azimuth(lat)
        aligned = min(dominant_edge_azimuths(roof), key=lambda a: _angdiff(a, eq))
        azimuths = {"equator": [eq], "roof_aligned": [aligned], "auto": [eq, aligned]}[mount.azimuth_mode]
        if len(azimuths) == 2 and _angdiff(azimuths[0], azimuths[1]) < 1.0:
            azimuths = [azimuths[0]]
    orientations = ["portrait", "landscape"] if spec.orientation == "auto" else [spec.orientation]
    tilt = mount.tilt_deg

    trials = []
    for az in azimuths:
        poa = shading.clear_sky_poa_index(lat, lon, tilt, az)
        samples = shading.sun_samples(round(lat, 3), round(lon, 3), round(tilt, 1), round(az, 1), 60)
        shadows = shading.shadow_set(obstacles, samples)
        for ori in orientations:
            m2 = Mounting(**{**mount.__dict__, "azimuth_deg": az})
            gap = compute_row_gap(lat, lon, spec, m2, ori)
            fr = _make_frame(usable, spec, ori, tilt, az, gap)
            trials.append((az, ori, gap, fr, poa, samples, shadows))

    def shade_of(fr, X, Y, shadows):
        if not shadows or X.size == 0:
            return np.zeros(X.size)
        # 5 sample points per module (centre + half-way to each corner), rotated back to the local frame
        fx = np.array([0.5, 0.25, 0.75, 0.25, 0.75]) * fr.cw
        fy = np.array([0.5, 0.25, 0.25, 0.75, 0.75]) * fr.ch
        px = X[:, None] + fx[None, :]
        py = Y[:, None] + fy[None, :]
        a = math.radians(-fr.rot)
        lx = px * math.cos(a) - py * math.sin(a)
        ly = px * math.sin(a) + py * math.cos(a)
        acc = shading._accumulate(shadows, lx.ravel(), ly.ravel())
        return np.clip(acc.reshape(px.shape).mean(axis=1), 0.0, 1.0)

    algos = ["row_shift", "cpsat"] if algorithm == "auto" else [algorithm]
    results = []
    deadline = t0 + LAYOUT_TIME_BUDGET_S
    for az, ori, gap, fr, poa, samples, shadows in trials:
        hint = None
        for algo in algos:
            ta = time.perf_counter()
            status = ""
            if algo == "grid":
                X, Y = _pack_grid(fr)
            elif algo == "offset":
                X, Y = _pack_offset(fr)
            elif algo == "row_shift":
                X, Y = _pack_row_shift(fr)
                hint = (X, Y)
            else:
                beam_share = samples.beam_share

                def weights(C, fr=fr, shadows=shadows, beam_share=beam_share):
                    f = shade_of(fr, C[:, 0], C[:, 1], shadows)
                    # count first (1000 per panel), unshaded energy second; heavily shaded spots rejected
                    w = 1000 + np.round(200 * (1 - f * beam_share)).astype(int)
                    w[f > max_shade] = 0
                    return w

                remaining = deadline - time.perf_counter()
                out = (_pack_cpsat(fr, weights, hint, min(time_limit_s, remaining), rows_aligned=mount.kind == "rack")
                       if remaining > 0.3 else None)
                if out is None:  # candidate set too large or time budget spent: keep the heuristic
                    if hint is None:
                        X, Y = _pack_row_shift(fr)
                    else:
                        X, Y = hint
                    status = "skipped (size/time budget)"
                else:
                    X, Y, status = out
            f = shade_of(fr, X, Y, shadows)
            keep = f <= max_shade
            X, Y, f = X[keep], Y[keep], f[keep]
            energy_idx = float(np.sum(1 - f * samples.beam_share) * poa)
            results.append(dict(algorithm=algo, status=status, azimuth=az, orientation=ori, row_gap=gap, frame=fr,
                                shadows=shadows,
                                X=X, Y=Y, shade=f, count=int(X.size), energy_index=energy_idx,
                                runtime_ms=(time.perf_counter() - ta) * 1000))

    # objective: expected (clear-sky, shade-adjusted) energy. Among results within 0.5 % of the best energy
    # and with the same module count, prefer the most regular layout (row-based heuristics over CP-SAT),
    # since installers build rows and the optimiser's gain there is negligible.
    top = max(results, key=lambda r: (round(r["energy_index"], 6), r["count"]))
    regularity = {"grid": 3, "offset": 2, "row_shift": 1, "cpsat": 0}
    near = [r for r in results if r["count"] >= top["count"] and r["energy_index"] >= 0.995 * top["energy_index"]]
    best = max(near, key=lambda r: (regularity.get(r["algorithm"], 0), r["energy_index"]))
    X, Y, f = best["X"], best["Y"], best["shade"]
    if max_panels is not None and X.size > max_panels:
        order = np.argsort(f, kind="stable")[:max_panels]
        X, Y, f = X[order], Y[order], f[order]
    if X.size > MAX_PANELS:
        X, Y, f = X[:MAX_PANELS], Y[:MAX_PANELS], f[:MAX_PANELS]
    fr = best["frame"]
    panels = _boxes_local(fr, X, Y)
    alts = [
        {k: (round(v, 2) if isinstance(v, float) else v) for k, v in r.items()
         if k in ("algorithm", "status", "azimuth", "orientation", "count", "runtime_ms", "energy_index")}
        for r in results
    ]
    return LayoutResult(
        panels=panels,
        shade=f,
        algorithm=best["algorithm"],
        orientation=best["orientation"],
        azimuth_deg=float(best["azimuth"]),
        tilt_deg=float(tilt),
        row_pitch_m=float(fr.py),
        row_gap_m=float(best["row_gap"]),
        runtime_ms=(time.perf_counter() - t0) * 1000,
        alternatives=alts,
        shadows=best["shadows"],
    )


def area_factor_estimate(usable_area_m2: float, spec: PanelSpec, gcr: float = 0.7) -> int:
    """The naive 'usable area × packing factor ÷ module area' estimate used as a comparison baseline."""
    return int(usable_area_m2 * gcr // (spec.width_m * spec.length_m))
