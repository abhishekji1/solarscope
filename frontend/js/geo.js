// Small client-side geometry helpers (lon/lat GeoJSON). Accurate enough for single roofs:
// an equirectangular projection around the polygon's first vertex.

const R = 6371008.8;
const rad = (d) => (d * Math.PI) / 180;

function project(coords, lat0, lon0) {
  const kx = R * Math.cos(rad(lat0));
  return coords.map(([lon, lat]) => [rad(lon - lon0) * kx, rad(lat - lat0) * R]);
}

function ringArea(xy) {
  let a = 0;
  for (let i = 0, n = xy.length; i < n; i++) {
    const [x1, y1] = xy[i];
    const [x2, y2] = xy[(i + 1) % n];
    a += x1 * y2 - x2 * y1;
  }
  return a / 2;
}

/** Area of a GeoJSON Polygon / MultiPolygon in m² (holes subtracted). */
export function areaM2(geom) {
  if (!geom) return 0;
  const polys = geom.type === "MultiPolygon" ? geom.coordinates : geom.type === "Polygon" ? [geom.coordinates] : [];
  let total = 0;
  for (const rings of polys) {
    if (!rings.length || !rings[0].length) continue;
    const [lon0, lat0] = rings[0][0];
    rings.forEach((ring, i) => {
      const a = Math.abs(ringArea(project(ring, lat0, lon0)));
      total += i === 0 ? a : -a;
    });
  }
  return Math.max(0, total);
}

export function perimeterM(geom) {
  if (!geom || geom.type !== "Polygon") return 0;
  const ring = geom.coordinates[0];
  const xy = project(ring, ring[0][1], ring[0][0]);
  let p = 0;
  for (let i = 1; i < xy.length; i++) p += Math.hypot(xy[i][0] - xy[i - 1][0], xy[i][1] - xy[i - 1][1]);
  return p;
}

/** Area-weighted centroid of a Polygon's outer ring -> [lon, lat]. */
export function centroid(geom) {
  const ring = geom.type === "MultiPolygon" ? geom.coordinates[0][0] : geom.coordinates[0];
  const [lon0, lat0] = ring[0];
  const xy = project(ring, lat0, lon0);
  let a = 0, cx = 0, cy = 0;
  for (let i = 0, n = xy.length - 1; i < n; i++) {
    const [x1, y1] = xy[i];
    const [x2, y2] = xy[i + 1];
    const c = x1 * y2 - x2 * y1;
    a += c;
    cx += (x1 + x2) * c;
    cy += (y1 + y2) * c;
  }
  if (Math.abs(a) < 1e-9) return ring[0];
  cx /= 3 * a;
  cy /= 3 * a;
  return offset(lon0, lat0, cx, cy);
}

/** Move a lon/lat point by (east, north) metres. */
export function offset(lon, lat, east, north) {
  return [lon + (east / (R * Math.cos(rad(lat)))) * (180 / Math.PI), lat + (north / R) * (180 / Math.PI)];
}

export function bbox(geom) {
  let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity;
  const walk = (c) => {
    if (typeof c[0] === "number") {
      w = Math.min(w, c[0]); e = Math.max(e, c[0]);
      s = Math.min(s, c[1]); n = Math.max(n, c[1]);
    } else c.forEach(walk);
  };
  walk(geom.coordinates);
  return [w, s, e, n];
}

function inRing(pt, ring) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if (yi > pt[1] !== yj > pt[1] && pt[0] < ((xj - xi) * (pt[1] - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

export function pointInPolygon(pt, rings) {
  if (!inRing(pt, rings[0])) return false;
  for (let i = 1; i < rings.length; i++) if (inRing(pt, rings[i])) return false;
  return true;
}

/** Split Polygon/MultiPolygon into an array of Polygon geometries. */
export function polygons(geom) {
  if (!geom) return [];
  if (geom.type === "Polygon") return [geom];
  if (geom.type === "MultiPolygon") return geom.coordinates.map((c) => ({ type: "Polygon", coordinates: c }));
  return [];
}

/** Closed, de-duplicated outer ring only (roofs are submitted without holes). */
export function cleanPolygon(geom, digits = 8) {
  const f = 10 ** digits;
  const ring = [];
  for (const [x, y] of geom.coordinates[0]) {
    const p = [Math.round(x * f) / f, Math.round(y * f) / f];
    const last = ring[ring.length - 1];
    if (!last || last[0] !== p[0] || last[1] !== p[1]) ring.push(p);
  }
  if (ring.length && (ring[0][0] !== ring[ring.length - 1][0] || ring[0][1] !== ring[ring.length - 1][1])) {
    ring.push([...ring[0]]);
  }
  return { type: "Polygon", coordinates: [ring] };
}

/** Intersection-over-union approximation using bbox overlap (cheap similarity test). */
export function bboxIoU(a, b) {
  const [aw, as, ae, an] = bbox(a);
  const [bw, bs, be, bn] = bbox(b);
  const iw = Math.max(0, Math.min(ae, be) - Math.max(aw, bw));
  const ih = Math.max(0, Math.min(an, bn) - Math.max(as, bs));
  const inter = iw * ih;
  const union = (ae - aw) * (an - as) + (be - bw) * (bn - bs) - inter;
  return union > 0 ? inter / union : 0;
}

/** Bounds of the z-level web-mercator tile containing a point: [west, south, east, north]. */
export function tileBounds(lon, lat, z) {
  const n = 2 ** z;
  const x = Math.floor(((lon + 180) / 360) * n);
  const latR = rad(lat);
  const y = Math.floor(((1 - Math.log(Math.tan(latR) + 1 / Math.cos(latR)) / Math.PI) / 2) * n);
  const lonOf = (xx) => (xx / n) * 360 - 180;
  const latOf = (yy) => (Math.atan(Math.sinh(Math.PI * (1 - (2 * yy) / n))) * 180) / Math.PI;
  return [lonOf(x), latOf(y + 1), lonOf(x + 1), latOf(y)];
}

/** Metres between two lon/lat points. */
export function distanceM(a, b) {
  const lat0 = (a[1] + b[1]) / 2;
  const dx = rad(b[0] - a[0]) * R * Math.cos(rad(lat0));
  const dy = rad(b[1] - a[1]) * R;
  return Math.hypot(dx, dy);
}
