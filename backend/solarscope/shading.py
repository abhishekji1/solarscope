"""Solar-position based shading without a DSM.

Users describe obstacles (water tanks, stair rooms, parapets, trees) as
polygons with a height above the roof. For a set of representative sun
positions over the year we cast the exact shadow of each extruded obstacle
onto the roof plane and accumulate an irradiance-weighted shaded fraction for
every panel (and for a coarse grid used as a shade heat-map).

Simplifications (documented in docs/METHODOLOGY.md):
* the roof is treated as a horizontal plane for shadow casting;
* panel height above the roof is ignored (conservative for racks);
* weights are clear-sky beam irradiance on the panel plane (Ineichen model).
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import pandas as pd
import pvlib
import shapely
from shapely import affinity
from shapely.geometry import Polygon

MIN_ELEVATION_DEG = 3.0


@dataclass
class SunSamples:
    elevation: np.ndarray  # degrees
    azimuth: np.ndarray  # degrees clockwise from north
    weight: np.ndarray  # normalised beam-on-plane weights, sum = 1
    beam_share: float  # clear-sky beam share of plane-of-array irradiance


@lru_cache(maxsize=256)
def sun_samples(lat: float, lon: float, tilt: float, azimuth: float, step_min: int = 30) -> SunSamples:
    """Representative sun positions: the 21st of each month, every `step_min` minutes."""
    lat, lon = round(lat, 3), round(lon, 3)
    days = pd.to_datetime([f"2025-{m:02d}-21" for m in range(1, 13)], utc=True)
    offsets = pd.to_timedelta(np.arange(0, 24 * 60, step_min), unit="min")
    times = pd.DatetimeIndex([d + o for d in days for o in offsets])
    loc = pvlib.location.Location(lat, lon)
    sp = loc.get_solarposition(times)
    cs = loc.get_clearsky(times, model="ineichen", solar_position=sp)
    aoi = pvlib.irradiance.aoi(tilt, azimuth, sp["apparent_zenith"], sp["azimuth"])
    beam = (cs["dni"] * np.cos(np.radians(aoi))).clip(lower=0)
    diffuse = cs["dhi"] * (1 + np.cos(np.radians(tilt))) / 2
    elev = sp["apparent_elevation"].to_numpy()
    mask = (elev > MIN_ELEVATION_DEG) & (beam.to_numpy() > 1.0)
    w = beam.to_numpy()[mask]
    total_poa = float((beam + diffuse).to_numpy()[elev > 0].sum())
    beam_share = float(beam.to_numpy()[elev > 0].sum() / total_poa) if total_poa > 0 else 0.0
    if w.sum() <= 0:
        return SunSamples(np.array([]), np.array([]), np.array([]), 0.0)
    return SunSamples(elev[mask], sp["azimuth"].to_numpy()[mask], w / w.sum(), beam_share)


def clear_sky_poa_index(lat: float, lon: float, tilt: float, azimuth: float) -> float:
    """Relative clear-sky annual POA (beam + isotropic diffuse) used to compare azimuth choices."""
    lat, lon = round(lat, 3), round(lon, 3)
    return _poa_index(lat, lon, round(tilt, 1), round(azimuth % 360, 1))


@lru_cache(maxsize=512)
def _poa_index(lat, lon, tilt, azimuth) -> float:
    days = pd.to_datetime([f"2025-{m:02d}-21" for m in range(1, 13)], utc=True)
    offsets = pd.to_timedelta(np.arange(0, 24 * 60, 60), unit="min")
    times = pd.DatetimeIndex([d + o for d in days for o in offsets])
    loc = pvlib.location.Location(lat, lon)
    sp = loc.get_solarposition(times)
    cs = loc.get_clearsky(times, model="ineichen", solar_position=sp)
    poa = pvlib.irradiance.get_total_irradiance(
        tilt, azimuth, sp["apparent_zenith"], sp["azimuth"], cs["dni"], cs["ghi"], cs["dhi"]
    )["poa_global"]
    return float(poa.clip(lower=0).sum())


def extruded_shadow(poly: Polygon, height: float, elevation_deg: float, azimuth_deg: float):
    """Exact shadow on the base plane of a vertical prism (poly x height) for one sun position."""
    if height <= 0 or elevation_deg <= 0:
        return None
    length = height / np.tan(np.radians(elevation_deg))
    length = min(length, 200.0)  # cap very long low-sun shadows
    a = np.radians(azimuth_deg)
    dx, dy = -length * np.sin(a), -length * np.cos(a)  # shadow points away from the sun
    moved = affinity.translate(poly, dx, dy)
    if not poly.interiors and poly.convex_hull.area - poly.area <= 1e-9 * max(poly.area, 1.0):
        # convex prism: the shadow is simply the hull of the base and its translated copy
        return shapely.convex_hull(shapely.MultiPolygon([poly, moved]))
    parts = [poly, moved]
    rings = [poly.exterior, *poly.interiors]
    quads = []
    for ring in rings:
        c = np.asarray(ring.coords)
        if len(c) < 2:
            continue
        p0, p1 = c[:-1], c[1:]
        q = np.stack([p0, p1, p1 + [dx, dy], p0 + [dx, dy], p0], axis=1)
        quads.append(shapely.polygons(q))
    if quads:
        quads = np.concatenate(quads)
        quads = quads[shapely.area(quads) > 1e-9]
        parts.extend(list(quads))
    return shapely.union_all(parts).buffer(0)


def _panel_points(boxes: list[Polygon]) -> tuple[np.ndarray, np.ndarray]:
    """5 sample points per panel (centre + 4 points half-way to the corners)."""
    xs, ys = [], []
    for b in boxes:
        c = np.asarray(b.exterior.coords)[:4]
        cen = c.mean(axis=0)
        pts = np.vstack([cen, (c + cen) / 2])
        xs.append(pts[:, 0])
        ys.append(pts[:, 1])
    return np.asarray(xs), np.asarray(ys)


def shadow_set(obstacles: list[tuple[Polygon, float]], samples: SunSamples) -> list[tuple[float, object]]:
    """Pre-computed, prepared shadow union for every sun sample (reused by all panels/candidates)."""
    out = []
    if not obstacles:
        return out
    for elev, az, w in zip(samples.elevation, samples.azimuth, samples.weight):
        shadows = [extruded_shadow(p, h, elev, az) for p, h in obstacles]
        shadows = [s for s in shadows if s is not None and not s.is_empty]
        if not shadows:
            continue
        shadow = shapely.union_all(shadows)
        shapely.prepare(shadow)
        out.append((float(w), shadow))
    return out


def _accumulate(shadows: list[tuple[float, object]], x: np.ndarray, y: np.ndarray) -> np.ndarray:
    acc = np.zeros(x.shape)
    for w, shadow in shadows:
        acc += w * shapely.contains_xy(shadow, x, y)
    return acc


def shade_fractions(boxes: list[Polygon], shadows: list[tuple[float, object]]) -> np.ndarray:
    """Irradiance-weighted fraction of beam light each panel loses to obstacle shadows (0..1)."""
    n = len(boxes)
    if n == 0 or not shadows:
        return np.zeros(n)
    xs, ys = _panel_points(boxes)
    acc = _accumulate(shadows, xs.ravel(), ys.ravel())
    return np.clip(acc.reshape(xs.shape).mean(axis=1), 0.0, 1.0)


def shade_grid(area: Polygon, shadows: list[tuple[float, object]], cell: float = 0.5,
               max_cells: int = 2500) -> list[tuple[Polygon, float]]:
    """Coarse annual shade heat-map over `area` (cells with > 1 % beam loss only)."""
    if not shadows or area.is_empty:
        return []
    minx, miny, maxx, maxy = area.bounds
    if ((maxx - minx) / cell) * ((maxy - miny) / cell) > max_cells:
        cell = float(np.sqrt((maxx - minx) * (maxy - miny) / max_cells))
    gx = np.arange(minx + cell / 2, maxx, cell)
    gy = np.arange(miny + cell / 2, maxy, cell)
    X, Y = np.meshgrid(gx, gy)
    X, Y = X.ravel(), Y.ravel()
    inside = shapely.contains_xy(area, X, Y)
    X, Y = X[inside], Y[inside]
    if X.size == 0:
        return []
    acc = _accumulate(shadows, X, Y)
    h = cell / 2
    return [(shapely.box(x - h, y - h, x + h, y + h), float(min(f, 1.0))) for x, y, f in zip(X, Y, acc) if f > 0.01]


def row_gap_for_racks(lat: float, lon: float, tilt: float, azimuth: float, slant_len: float) -> float:
    """Inter-row gap so tilted rows do not shade each other 09:00-15:00 solar time on the winter solstice."""
    if tilt <= 0.5:
        return 0.0
    day = "2025-12-21" if lat >= 0 else "2025-06-21"
    # solar noon in UTC ≈ 12:00 - lon/15 h
    noon = pd.Timestamp(day, tz="UTC") + pd.to_timedelta(12 - lon / 15.0, unit="h")
    times = pd.DatetimeIndex([noon + pd.to_timedelta(h, unit="h") for h in np.linspace(-3, 3, 13)])
    sp = pvlib.solarposition.get_solarposition(times, lat, lon)
    elev = sp["apparent_elevation"].to_numpy()
    az = sp["azimuth"].to_numpy()
    height = slant_len * np.sin(np.radians(tilt))
    ok = elev > 5
    if not ok.any():
        return height / np.tan(np.radians(15))
    # sun in front of the modules shades the row behind; sun behind them shades the row in front
    along = np.abs(np.cos(np.radians(az[ok] - azimuth)))
    gap = height * along / np.tan(np.radians(elev[ok]))
    return float(gap.max())
