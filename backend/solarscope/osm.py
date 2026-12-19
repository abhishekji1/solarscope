"""OpenStreetMap services: address search (Nominatim) and building footprints (Overpass).

Both are free community services with usage policies (≤ 1 req/s for Nominatim, fair use for
Overpass). Calls are proxied through the backend so we can cache, throttle and identify the
application with a User-Agent. Results carry the ODbL attribution.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import OrderedDict

import httpx
from shapely.geometry import LineString, Point, Polygon, mapping
from shapely.ops import linemerge, polygonize, unary_union

from .geo import LocalFrame

log = logging.getLogger("solarscope.osm")
UA = {"User-Agent": "SolarScope/0.1 (open-source rooftop solar estimator"
      + (f"; {os.environ['SOLARSCOPE_CONTACT']}" if os.getenv("SOLARSCOPE_CONTACT") else "") + ")"}
NOMINATIM = "https://nominatim.openstreetmap.org/search"
OVERPASS_MIRRORS = [
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]
ATTRIBUTION = "© OpenStreetMap contributors (ODbL)"


class _TTLCache:
    def __init__(self, maxsize=512, ttl=24 * 3600):
        self.maxsize, self.ttl = maxsize, ttl
        self._d: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def get(self, k):
        with self._lock:
            v = self._d.get(k)
            if v and time.time() - v[0] < self.ttl:
                self._d.move_to_end(k)
                return v[1]
            return None

    def put(self, k, val):
        with self._lock:
            self._d[k] = (time.time(), val)
            self._d.move_to_end(k)
            while len(self._d) > self.maxsize:
                self._d.popitem(last=False)


_geo_cache = _TTLCache()
_bld_cache = _TTLCache()
_nominatim_lock = threading.Lock()
_last_nominatim = [0.0]


def geocode(q: str, limit: int = 5) -> list[dict]:
    q = " ".join(q.split())[:200]
    if len(q) < 3:
        return []
    key = (q.lower(), limit)
    hit = _geo_cache.get(key)
    if hit is not None:
        return hit
    with _nominatim_lock:  # reserve a slot: global 1 request / second (the HTTP call happens outside)
        slot = max(time.time(), _last_nominatim[0] + 1.05)
        if slot - time.time() > 8:
            raise RuntimeError("address search is busy; try again in a few seconds")
        _last_nominatim[0] = slot
    wait = slot - time.time()
    if wait > 0:
        time.sleep(wait)
    r = httpx.get(NOMINATIM, params={"q": q, "format": "jsonv2", "limit": limit, "addressdetails": 0},
                  headers=UA, timeout=10)
    r.raise_for_status()
    out = [{"name": it.get("display_name", ""), "lat": float(it["lat"]), "lon": float(it["lon"]),
            "type": it.get("type", ""), "bbox": [float(x) for x in it.get("boundingbox", [])]} for it in r.json()]
    _geo_cache.put(key, out)
    return out


def _way_polygon(el: dict) -> Polygon | None:
    pts = [(p["lon"], p["lat"]) for p in el.get("geometry", [])]
    if len(pts) < 4:
        return None
    poly = Polygon(pts)
    return poly if poly.is_valid and poly.area > 0 else poly.buffer(0) if poly.area > 0 else None


def _relation_polygons(el: dict) -> list[Polygon]:
    """Assemble a multipolygon relation: outer/inner member ways may be split across several ways,
    so merge them into rings first, then subtract inner rings (courtyards) from the outer polygons."""
    lines = {"outer": [], "inner": []}
    for m in el.get("members", []):
        role = m.get("role") or "outer"
        pts = [(g["lon"], g["lat"]) for g in m.get("geometry", []) or []]
        if role in lines and len(pts) >= 2:
            lines[role].append(LineString(pts))
    if not lines["outer"]:
        return []
    outers = list(polygonize(linemerge(lines["outer"])))
    inners = list(polygonize(linemerge(lines["inner"]))) if lines["inner"] else []
    out = []
    for o in outers:
        holes = [i for i in inners if o.contains(i.representative_point())]
        poly = o.difference(unary_union(holes)) if holes else o
        for part in getattr(poly, "geoms", [poly]):
            if isinstance(part, Polygon) and part.area > 0:
                out.append(part)
    return out


def buildings_near(lat: float, lon: float, radius_m: float = 60.0) -> dict:
    """Building footprints within `radius_m` (GeoJSON FeatureCollection, nearest first)."""
    radius_m = max(10.0, min(radius_m, 150.0))
    key = (round(lat, 5), round(lon, 5), int(radius_m))
    hit = _bld_cache.get(key)
    if hit is not None:
        return hit
    query = (f'[out:json][timeout:12];(way(around:{radius_m:.0f},{lat:.6f},{lon:.6f})["building"];'
             f'relation(around:{radius_m:.0f},{lat:.6f},{lon:.6f})["building"];);out geom;')
    data, errors = None, []
    deadline = time.time() + 30
    for url in OVERPASS_MIRRORS:
        if time.time() > deadline:
            errors.append("overall deadline reached")
            break
        try:
            r = httpx.post(url, data={"data": query}, headers=UA, timeout=httpx.Timeout(14.0, connect=5.0))
            if r.status_code == 200:
                try:
                    data = r.json()
                    break
                except ValueError:
                    errors.append(f"{url.split('/')[2]}: non-JSON reply")
                    continue
            errors.append(f"{url.split('/')[2]}: HTTP {r.status_code}")
        except Exception as exc:
            errors.append(f"{url.split('/')[2]}: {type(exc).__name__}")
    if data is None:
        raise RuntimeError("all Overpass mirrors failed: " + "; ".join(errors))
    frame = LocalFrame(lat0=lat, lon0=lon)
    here = Point(lon, lat)
    feats = []
    for el in data.get("elements", []):
        polys = []
        if el.get("type") == "way":
            p = _way_polygon(el)
            if p is not None:
                polys.append(p)
        elif el.get("type") == "relation":
            polys.extend(_relation_polygons(el))
        tags = el.get("tags", {})
        for p in polys:
            local = frame.to_local(p)
            dist = 0.0 if p.contains(here) else frame.to_local(p.exterior).distance(frame.to_local(here))
            levels = tags.get("building:levels")
            feats.append({
                "type": "Feature",
                "geometry": mapping(p),
                "properties": {
                    "osm_id": f"{el['type']}/{el['id']}",
                    "building": tags.get("building", "yes"),
                    "name": tags.get("name"),
                    "levels": levels,
                    "height": tags.get("height"),
                    "roof_shape": tags.get("roof:shape"),
                    "area_m2": round(local.area, 1),
                    "distance_m": round(dist, 1),
                    "contains_point": dist == 0.0,
                },
            })
    feats.sort(key=lambda f: f["properties"]["distance_m"])
    out = {"type": "FeatureCollection", "features": feats[:25], "attribution": ATTRIBUTION}
    _bld_cache.put(key, out)
    return out
