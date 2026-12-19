"""Coordinate handling: WGS84 lon/lat GeoJSON <-> local metric plane.

All geometry work (areas, setbacks, packing, shadows) happens in a local
azimuthal-equidistant projection centred on the site, so x is metres east and
y is metres north. Distortion over a single roof (< 1 km) is negligible.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry import Polygon, mapping, shape

MAX_VERTICES = 2000
MAX_REPAIR_VERTICES = 300


class GeometryError(ValueError):
    """Raised for unusable user geometry (self-intersections that cannot be repaired, empty, too big)."""


@dataclass(frozen=True)
class LocalFrame:
    lat0: float
    lon0: float

    @property
    def _fwd(self) -> Transformer:
        return _transformer(self.lat0, self.lon0, inverse=False)

    @property
    def _inv(self) -> Transformer:
        return _transformer(self.lat0, self.lon0, inverse=True)

    def to_local(self, geom):
        return _apply(self._fwd, geom)

    def to_lonlat(self, geom):
        return _apply(self._inv, geom)


def _apply(t: Transformer, geom):
    def fn(coords: np.ndarray) -> np.ndarray:
        x, y = t.transform(coords[:, 0], coords[:, 1])
        return np.column_stack([x, y])

    return shapely.transform(geom, fn)


_CACHE: dict[tuple[float, float, bool], Transformer] = {}


def _transformer(lat0: float, lon0: float, inverse: bool) -> Transformer:
    key = (round(lat0, 7), round(lon0, 7), inverse)
    t = _CACHE.get(key)
    if t is None:
        aeqd = f"+proj=aeqd +lat_0={lat0} +lon_0={lon0} +datum=WGS84 +units=m +no_defs"
        t = Transformer.from_crs("EPSG:4326", aeqd, always_xy=True) if not inverse else Transformer.from_crs(
            aeqd, "EPSG:4326", always_xy=True
        )
        if len(_CACHE) > 512:
            _CACHE.clear()
        _CACHE[key] = t
    return t


def frame_for(geojson_polygon: dict[str, Any]) -> LocalFrame:
    poly = shape(geojson_polygon)
    c = poly.centroid
    return LocalFrame(lat0=c.y, lon0=c.x)


def polygon_from_geojson(obj: dict[str, Any], max_vertices: int = MAX_VERTICES) -> Polygon:
    """Parse a GeoJSON Polygon (or Feature wrapping one) in lon/lat, validating it.

    Self-intersections are repaired with the linear-time ``structure`` method (the default linework
    method is super-linear and was a CPU-exhaustion vector). Outlines that are really several separate
    shapes (bow-ties, multi-part input) are rejected instead of silently keeping one part.
    """
    if not isinstance(obj, dict):
        raise GeometryError("geometry is missing")
    if obj.get("type") == "Feature":
        obj = obj.get("geometry") or {}
    if obj.get("type") not in ("Polygon", "MultiPolygon"):
        raise GeometryError("geometry must be a GeoJSON Polygon")
    try:
        geom = shape({"type": obj["type"], "coordinates": obj.get("coordinates")})
    except Exception as exc:  # malformed coordinates
        raise GeometryError(f"invalid polygon coordinates: {exc}") from exc
    n = shapely.get_num_coordinates(geom)
    if n > max_vertices:
        raise GeometryError(f"polygon has {n} vertices; limit is {max_vertices}")
    if geom.is_empty:
        raise GeometryError("polygon is empty or degenerate")
    minx, miny, maxx, maxy = geom.bounds
    if not all(np.isfinite([minx, miny, maxx, maxy])):
        raise GeometryError("coordinates must be finite numbers")
    if not (-180 <= minx <= 180 and -180 <= maxx <= 180 and -85 <= miny <= 85 and -85 <= maxy <= 85):
        raise GeometryError("coordinates must be lon/lat in degrees (lat within ±85)")
    if maxx - minx > 180:
        raise GeometryError("polygons crossing the antimeridian are not supported")
    if not geom.is_valid:
        if n > MAX_REPAIR_VERTICES:  # repair cost grows with the number of self-intersections
            raise GeometryError("outline crosses itself; redraw it (or simplify it below "
                                f"{MAX_REPAIR_VERTICES} vertices)")
        geom = shapely.make_valid(geom, method="structure", keep_collapsed=False)
    geom = _single_polygon(geom)
    if geom is None or geom.is_empty or geom.area == 0:
        raise GeometryError("polygon is empty or degenerate")
    return geom


def _single_polygon(geom):
    if isinstance(geom, Polygon):
        return geom
    polys = [g for g in getattr(geom, "geoms", []) if isinstance(g, Polygon)]
    polys += [p for g in getattr(geom, "geoms", []) for p in getattr(g, "geoms", []) if isinstance(p, Polygon)]
    if not polys:
        return None
    total = sum(p.area for p in polys)
    significant = [p for p in polys if p.area > 0.05 * total]
    if len(significant) > 1:
        raise GeometryError("outline crosses itself or has several separate parts; draw one roof plane per site")
    return max(polys, key=lambda p: p.area)


def to_geojson(geom) -> dict[str, Any]:
    return mapping(geom)


def rect_polygon_lonlat(lat: float, lon: float, length_m: float, width_m: float, rotation_deg: float = 0.0) -> dict:
    """A rectangle of the given size centred on (lat, lon), for manually entered roof dimensions."""
    from shapely import affinity
    from shapely.geometry import box

    frame = LocalFrame(lat0=lat, lon0=lon)
    rect = box(-length_m / 2, -width_m / 2, length_m / 2, width_m / 2)
    rect = affinity.rotate(rect, rotation_deg, origin=(0, 0))
    return to_geojson(frame.to_lonlat(rect))
