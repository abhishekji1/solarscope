// Map: MapLibre GL (v6 ESM), basemaps, overlay layers, building picking and Terra Draw editing.
import * as maplibregl from "https://cdn.jsdelivr.net/npm/maplibre-gl@6.23.0/dist/maplibre-gl.mjs";
import { cleanPolygon, polygons, pointInPolygon, tileBounds, bbox, distanceM, offset } from "./geo.js";

const MAPLIBRE_VERSION = "6.23.0";
const WORKER_URL = `https://cdn.jsdelivr.net/npm/maplibre-gl@${MAPLIBRE_VERSION}/dist/maplibre-gl-worker.mjs`;
// Cross-origin module workers are not allowed directly: bootstrap the worker from a same-origin blob.
maplibregl.setWorkerUrl(
  URL.createObjectURL(new Blob([`import ${JSON.stringify(WORKER_URL)};`], { type: "text/javascript" })),
);

const LIBERTY = "https://tiles.openfreemap.org/styles/liberty";
const OFM_PLANET = "https://tiles.openfreemap.org/planet";
const SAT_TILES = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}";
const SAT_ATTR = "Imagery © Esri, Maxar, Earthstar Geographics, GIS User Community";
const EMPTY = { type: "FeatureCollection", features: [] };

const COLORS = {
  roof: "#f59e0b",
  obstacle: "#475569",
  obstacleLine: "#e2e8f0",
  keepout: "#ef4444",
  draft: "#38bdf8",
};

let map = null;
let draw = null;
let basemap = "satellite";
let libertyIds = [];
let hasGlyphs = false;
let handlers = {};
let pickMode = false;
let drawTarget = null; // {role:'roof'|'obstacle', kind}
let suppress = 0;
let syncQueued = new Set();
let marker = null;
let hoverPopup = null;
let editEnabled = false;

export function getMap() {
  return map;
}

async function fetchLiberty() {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), 8000);
  try {
    const r = await fetch(LIBERTY, { signal: ctrl.signal });
    if (!r.ok) throw new Error(String(r.status));
    return await r.json();
  } catch {
    return null;
  } finally {
    clearTimeout(t);
  }
}

function buildStyle(liberty) {
  const sources = {
    satellite: { type: "raster", tiles: [SAT_TILES], tileSize: 256, maxzoom: 19, attribution: SAT_ATTR },
  };
  const layers = [{ id: "bg", type: "background", paint: { "background-color": "#0b1220" } }];
  let glyphs, sprite;
  if (liberty) {
    glyphs = liberty.glyphs;
    sprite = liberty.sprite;
    Object.assign(sources, liberty.sources);
    for (const l of liberty.layers) {
      if (l.id === "building-3d") continue; // extrusions hide the roof we are tracing
      const layer = JSON.parse(JSON.stringify(l));
      if (layer.id === "building") delete layer.maxzoom;
      layer.id = `lib-${layer.id}`;
      layer.layout = { ...(layer.layout || {}), visibility: "none" };
      libertyIds.push(layer.id);
      layers.push(layer);
    }
  }
  if (!sources.openmaptiles) sources.openmaptiles = { type: "vector", url: OFM_PLANET };
  sources.openmaptiles.attribution = '<a href="https://openfreemap.org" target="_blank" rel="noopener">OpenFreeMap</a> <a href="https://www.openmaptiles.org/" target="_blank" rel="noopener">© OpenMapTiles</a>';
  for (const id of ["hover", "panels", "usable", "exclusions", "shade", "dims", "selected-building"]) {
    sources[id] = { type: "geojson", data: EMPTY };
  }
  layers.push(
    { id: "sat", type: "raster", source: "satellite", paint: { "raster-fade-duration": 150 } },
    {
      id: "bld-outline", type: "line", source: "openmaptiles", "source-layer": "building", minzoom: 15,
      paint: {
        "line-color": "#ffffff",
        "line-opacity": ["interpolate", ["linear"], ["zoom"], 15, 0.15, 18, 0.4],
        "line-width": 0.8,
      },
    },
    {
      id: "bld-hit", type: "fill", source: "openmaptiles", "source-layer": "building", minzoom: 14,
      paint: { "fill-color": "#000000", "fill-opacity": 0 },
    },
    {
      id: "hover-fill", type: "fill", source: "hover",
      paint: { "fill-color": COLORS.roof, "fill-opacity": 0.18 },
    },
    {
      id: "hover-line", type: "line", source: "hover",
      paint: { "line-color": COLORS.roof, "line-width": 2, "line-dasharray": [2, 1.5] },
    },
    {
      id: "shade-fill", type: "fill", source: "shade", layout: { visibility: "none" },
      paint: {
        "fill-color": ["interpolate", ["linear"], ["get", "shade"],
          0.02, "#fde047", 0.25, "#fb923c", 0.6, "#ef4444", 1, "#7f1d1d"],
        "fill-opacity": ["case", ["<", ["get", "shade"], 0.02], 0, 0.62],
      },
    },
    {
      id: "excl-fill", type: "fill", source: "exclusions",
      paint: { "fill-color": "#ef4444", "fill-opacity": 0.22 },
    },
    {
      id: "usable-line", type: "line", source: "usable",
      paint: { "line-color": "#22c55e", "line-width": 1.6, "line-dasharray": [2, 1.6] },
    },
    {
      id: "panels-fill", type: "fill", source: "panels",
      paint: {
        "fill-color": ["interpolate", ["linear"], ["coalesce", ["get", "shade_loss"], 0],
          0, "#1d4ed8", 0.08, "#4f46e5", 0.16, "#7c3aed", 0.26, "#c026d3", 0.36, "#db2777"],
        "fill-opacity": 0.92,
      },
    },
    {
      id: "panels-line", type: "line", source: "panels",
      paint: { "line-color": "#e0f2fe", "line-width": ["interpolate", ["linear"], ["zoom"], 17, 0.3, 20, 1] },
    },
  );
  if (glyphs) {
    layers.push({
      id: "dims", type: "symbol", source: "dims", minzoom: 17.5,
      layout: {
        "text-field": ["get", "label"],
        "text-font": ["Noto Sans Bold"],
        "text-size": 11,
        "text-rotation-alignment": "map",
        "text-rotate": ["get", "angle"],
        "text-allow-overlap": false,
        "text-padding": 2,
      },
      paint: { "text-color": "#0f172a", "text-halo-color": "#fde68a", "text-halo-width": 1.6 },
    });
    hasGlyphs = true;
  }
  return { version: 8, glyphs, sprite, sources, layers };
}

// ---------------------------------------------------------------- init
export async function initMap(container, opts) {
  handlers = opts.handlers || {};
  const liberty = await fetchLiberty();
  map = new maplibregl.Map({
    container,
    style: buildStyle(liberty),
    center: opts.center || [78.9, 21.5],
    zoom: opts.zoom ?? 4.3,
    maxZoom: 21.5,
    attributionControl: false,
    dragRotate: true,
    pitchWithRotate: false,
    maxPitch: 0,
    cooperativeGestures: false,
  });
  map.addControl(
    new maplibregl.AttributionControl({
      compact: true,
      customAttribution: [
        '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap contributors</a>',
        '<a href="https://openfreemap.org" target="_blank" rel="noopener">OpenFreeMap</a>',
      ],
    }),
    "bottom-right",
  );
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: false, showCompass: true }), "top-right");
  map.addControl(new maplibregl.ScaleControl({ unit: "metric", maxWidth: 110 }), "bottom-right");
  map.touchZoomRotate.disableRotation();

  map.on("error", (e) => {
    // Tile/network hiccups are common on free tile services: log quietly, never spam the user.
    const msg = e && e.error && e.error.message ? e.error.message : "map error";
    console.warn("[map]", msg);
  });

  await new Promise((resolve) => map.once("load", resolve));
  setBasemap(basemap);
  initDraw();
  initPicking();
  initPanelHover();
  return map;
}

export function setBasemap(mode) {
  basemap = mode;
  if (!map) return;
  const sat = mode === "satellite";
  for (const id of libertyIds) map.setLayoutProperty(id, "visibility", sat ? "none" : "visible");
  map.setLayoutProperty("sat", "visibility", sat ? "visible" : "none");
  map.setPaintProperty("bld-outline", "line-color", sat ? "#ffffff" : "#64748b");
}

// ---------------------------------------------------------------- Terra Draw
function roleOf(f) {
  return (f && f.properties && f.properties.role) || (drawTarget && drawTarget.role) || "roof";
}
function isKeepout(f) {
  const k = (f && f.properties && f.properties.kind) || (drawTarget && drawTarget.kind);
  return k === "keepout";
}
function fillColor(f) {
  const role = roleOf(f);
  if (role === "obstacle") return isKeepout(f) ? COLORS.keepout : COLORS.obstacle;
  return COLORS.roof;
}

function initDraw() {
  const TD = window.terraDraw;
  const Adapter = window.terraDrawMaplibreGlAdapter;
  if (!TD || !Adapter) throw new Error("Terra Draw failed to load");
  const polygonStyles = {
    fillColor: (f) => fillColor(f),
    fillOpacity: (f) => (roleOf(f) === "obstacle" ? (isKeepout(f) ? 0.35 : 0.72) : 0.1),
    outlineColor: (f) => (roleOf(f) === "obstacle" ? (isKeepout(f) ? COLORS.keepout : COLORS.obstacleLine) : COLORS.roof),
    outlineWidth: (f) => (roleOf(f) === "obstacle" ? 1.6 : 2.6),
    closingPointColor: "#ffffff",
    closingPointOutlineColor: COLORS.roof,
    closingPointWidth: 6,
    closingPointOutlineWidth: 2,
  };
  const flags = {
    feature: {
      draggable: true,
      coordinates: { midpoints: true, draggable: true, deletable: true },
    },
  };
  draw = new TD.TerraDraw({
    adapter: new Adapter.TerraDrawMapLibreGLAdapter({ map, coordinatePrecision: 9 }),
    modes: [
      new TD.TerraDrawPolygonMode({
        styles: polygonStyles,
        pointerDistance: 30,
        snapping: { toCoordinate: true },
      }),
      new TD.TerraDrawRectangleMode({
        styles: {
          fillColor: (f) => fillColor(f),
          fillOpacity: 0.45,
          outlineColor: "#ffffff",
          outlineWidth: 1.6,
        },
      }),
      new TD.TerraDrawSelectMode({
        pointerDistance: 30,
        allowManualDeselection: true,
        keyEvents: { deselect: "Escape", delete: null, rotate: null, scale: null },
        flags: { polygon: flags },
        styles: {
          selectedPolygonColor: (f) => fillColor(f),
          selectedPolygonFillOpacity: (f) => (roleOf(f) === "obstacle" ? 0.8 : 0.18),
          selectedPolygonOutlineColor: (f) => (roleOf(f) === "obstacle" ? "#ffffff" : "#fbbf24"),
          selectedPolygonOutlineWidth: 3,
          selectionPointColor: "#ffffff",
          selectionPointOutlineColor: "#0f172a",
          selectionPointWidth: 5,
          selectionPointOutlineWidth: 2,
          midPointColor: "#fbbf24",
          midPointOutlineColor: "#0f172a",
          midPointWidth: 3.5,
          midPointOutlineWidth: 1,
        },
      }),
    ],
  });
  draw.start();
  draw.setMode("static");

  draw.on("finish", (id, ctx) => {
    if (!ctx) return;
    if (ctx.action === "draw") onDrawFinished(id, ctx.mode);
    else queueSync([id]);
  });
  draw.on("change", (ids, type) => {
    if (suppress) return;
    if (type === "update" || type === "delete") queueSync(ids);
  });
  draw.on("select", (id) => {
    const f = safeFeature(id);
    if (f && handlers.onSelect) handlers.onSelect(f.properties.role, f.properties.uid);
  });
  draw.on("deselect", () => handlers.onSelect && handlers.onSelect(null, null));
}

function safeFeature(id) {
  try {
    return draw.getSnapshotFeature(id) || null;
  } catch {
    return null;
  }
}

function queueSync(ids) {
  for (const id of ids) syncQueued.add(id);
  requestAnimationFrame(flushSync);
}

function flushSync() {
  if (!syncQueued.size) return;
  const ids = Array.from(syncQueued);
  syncQueued.clear();
  let roofChanged = false;
  for (const id of ids) {
    const f = safeFeature(id);
    if (!f || !f.properties || !f.properties.role) continue;
    if (f.geometry.type !== "Polygon") continue;
    if (f.properties.role === "roof") {
      roofChanged = true;
      handlers.onRoofGeometry && handlers.onRoofGeometry(f.geometry, { edited: true });
    } else if (f.properties.role === "obstacle") {
      handlers.onObstacleGeometry && handlers.onObstacleGeometry(f.properties.uid, f.geometry);
    }
  }
  if (roofChanged) updateDims();
}

function onDrawFinished(id, mode) {
  const f = safeFeature(id);
  const target = drawTarget;
  drawTarget = null;
  if (!f) return;
  const geom = cleanPolygon(f.geometry);
  suppress++;
  try {
    draw.removeFeatures([id]);
  } finally {
    suppress--;
  }
  setTimeout(() => {
    draw.setMode(editEnabled ? "select" : "static");
    if (!target) return;
    if (target.role === "roof") handlers.onRoofDrawn && handlers.onRoofDrawn(geom);
    else handlers.onObstacleDrawn && handlers.onObstacleDrawn(geom, target.kind);
  }, 0);
  void mode;
}

function findByUid(uid) {
  return draw.getSnapshot().find((f) => f.properties && f.properties.uid === uid);
}

function addPolygon(geometry, props) {
  const geom = cleanPolygon(geometry);
  suppress++;
  try {
    const res = draw.addFeatures([{ type: "Feature", geometry: geom, properties: { mode: "polygon", ...props } }]);
    if (!res[0] || !res[0].valid) {
      throw new Error(`invalid polygon: ${(res[0] && res[0].reason) || "rejected"}`);
    }
    return res[0].id;
  } finally {
    suppress--;
  }
}

function removeByUid(uid) {
  const f = findByUid(uid);
  if (!f) return;
  suppress++;
  try {
    if (f.properties.selected) draw.deselectFeature(f.id);
    draw.removeFeatures([f.id]);
  } finally {
    suppress--;
  }
}

/** Replace the roof polygon (from building pick, dimensions, restore...). */
export function setRoof(geometry) {
  removeByUid("roof");
  if (geometry) addPolygon(geometry, { role: "roof", uid: "roof" });
  updateDims();
}

export function setObstacle(uid, geometry, kind) {
  removeByUid(uid);
  addPolygon(geometry, { role: "obstacle", uid, kind });
}

export function setObstacleKind(uid, kind) {
  const f = findByUid(uid);
  if (!f) return;
  suppress++;
  try {
    draw.updateFeatureProperties(f.id, { kind });
  } catch {
    // Older Terra Draw: re-add with the new property
    const g = f.geometry;
    removeByUid(uid);
    addPolygon(g, { role: "obstacle", uid, kind });
  } finally {
    suppress--;
  }
}

export function removeObstacle(uid) {
  removeByUid(uid);
}

export function clearDrawings() {
  suppress++;
  try {
    draw.setMode("static");
    draw.clear();
  } finally {
    suppress--;
  }
  updateDims();
}

export function selectUid(uid) {
  const f = findByUid(uid);
  if (!f || !editEnabled) return;
  if (draw.getMode() !== "select") draw.setMode("select");
  try {
    draw.selectFeature(f.id);
  } catch {
    /* ignore */
  }
}

/** Start an interactive drawing: 'roof' polygon, or obstacle 'polygon' / 'rectangle'. */
export function startDrawing(role, shape = "polygon", kind = "other") {
  setPickMode(false);
  drawTarget = { role, kind };
  draw.setMode(shape === "rectangle" ? "rectangle" : "polygon");
  map.getCanvas().focus();
}

export function cancelDrawing() {
  if (!draw) return;
  drawTarget = null;
  const mode = draw.getMode();
  if (mode === "polygon" || mode === "rectangle") draw.setMode(editEnabled ? "select" : "static");
}

export function isDrawing() {
  const m = draw && draw.getMode();
  return m === "polygon" || m === "rectangle";
}

export function setEditing(on) {
  editEnabled = on;
  if (!draw || isDrawing()) return;
  draw.setMode(on ? "select" : "static");
}

export function getDrawMode() {
  return draw ? draw.getMode() : null;
}

// ---------------------------------------------------------------- building picking
export function setPickMode(on) {
  pickMode = on;
  if (!map) return;
  map.getCanvas().style.cursor = on ? "pointer" : "";
  if (!on) setHover(null);
}

function setHover(geom) {
  const src = map.getSource("hover");
  if (src) src.setData(geom ? { type: "Feature", geometry: geom, properties: {} } : EMPTY);
}

function buildingAt(point, lngLat) {
  const box = [[point.x - 2, point.y - 2], [point.x + 2, point.y + 2]];
  const feats = map.queryRenderedFeatures(box, { layers: ["bld-hit"] });
  const pt = [lngLat.lng, lngLat.lat];
  for (const f of feats) {
    for (const poly of polygons(f.geometry)) {
      if (pointInPolygon(pt, poly.coordinates)) return poly;
    }
  }
  return null;
}

function looksClipped(poly, pt) {
  // OpenMapTiles buildings are cut at z14 tile edges. If this footprint reaches its tile's edge it is
  // probably only a piece of the building.
  const [tw, ts, te, tn] = tileBounds(pt[0], pt[1], 14);
  const [w, s, e, n] = bbox(poly);
  const tol = 0.5; // metres
  const near = (a, b, lat) => distanceM([a, lat], [b, lat]) < tol;
  const nearLat = (a, b) => distanceM([0, a], [0, b]) < tol;
  return w <= tw || near(w, tw, pt[1]) || e >= te || near(e, te, pt[1]) || s <= ts || nearLat(s, ts) || n >= tn || nearLat(n, tn);
}

let hoverRaf = 0;
function initPicking() {
  map.on("mousemove", (e) => {
    if (!pickMode) return;
    cancelAnimationFrame(hoverRaf);
    hoverRaf = requestAnimationFrame(() => setHover(buildingAt(e.point, e.lngLat)));
  });
  map.on("mouseout", () => pickMode && setHover(null));
  map.on("click", (e) => {
    if (!pickMode || isDrawing()) return;
    const pt = [e.lngLat.lng, e.lngLat.lat];
    const poly = buildingAt(e.point, e.lngLat);
    if (handlers.onBuildingClick) {
      handlers.onBuildingClick({ lon: pt[0], lat: pt[1], geometry: poly, clipped: poly ? looksClipped(poly, pt) : false });
    }
  });
}

// ---------------------------------------------------------------- layout overlays
function setData(id, data) {
  const src = map && map.getSource(id);
  if (src) src.setData(data || EMPTY);
}

const asFeature = (g) => (g ? { type: "Feature", geometry: g, properties: {} } : EMPTY);

export function renderLayout(layout, { stale = false } = {}) {
  if (!map) return;
  if (!layout) {
    for (const id of ["panels", "usable", "exclusions", "shade"]) setData(id, EMPTY);
    return;
  }
  setData("panels", layout.panels);
  setData("usable", asFeature(layout.usable));
  setData("exclusions", asFeature(layout.exclusions));
  setData("shade", layout.shade_map);
  setLayoutStale(stale);
}

export function setLayoutStale(stale) {
  if (!map) return;
  map.setPaintProperty("panels-fill", "fill-opacity", stale ? 0.32 : 0.92);
  map.setPaintProperty("panels-line", "line-opacity", stale ? 0.4 : 1);
  map.setPaintProperty("usable-line", "line-opacity", stale ? 0.3 : 1);
  map.setPaintProperty("excl-fill", "fill-opacity", stale ? 0.08 : 0.22);
}

export function setShadeVisible(on) {
  if (map) map.setLayoutProperty("shade-fill", "visibility", on ? "visible" : "none");
}

function initPanelHover() {
  hoverPopup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10, className: "panel-popup" });
  map.on("mousemove", "panels-fill", (e) => {
    if (pickMode || isDrawing()) return;
    const f = e.features && e.features[0];
    if (!f) return;
    const loss = Number(f.properties.shade_loss || 0) * 100;
    map.getCanvas().style.cursor = "default";
    hoverPopup.setLngLat(e.lngLat).setText(`Module #${f.properties.id} · beam shading ${loss.toFixed(1)}%`).addTo(map);
  });
  map.on("mouseleave", "panels-fill", () => hoverPopup.remove());
}

// ---------------------------------------------------------------- roof edge dimensions
function updateDims() {
  if (!map || !hasGlyphs) return;
  const f = draw && findByUid("roof");
  if (!f) return setData("dims", EMPTY);
  const ring = f.geometry.coordinates[0];
  const feats = [];
  for (let i = 0; i < ring.length - 1; i++) {
    const a = ring[i], b = ring[i + 1];
    const len = distanceM(a, b);
    if (len < 1.5) continue;
    const mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
    const dx = (b[0] - a[0]) * Math.cos((mid[1] * Math.PI) / 180);
    const dy = b[1] - a[1];
    let angle = (-Math.atan2(dy, dx) * 180) / Math.PI;
    if (angle > 90) angle -= 180;
    if (angle < -90) angle += 180;
    feats.push({ type: "Feature", geometry: { type: "Point", coordinates: mid }, properties: { label: `${len.toFixed(1)} m`, angle } });
  }
  setData("dims", { type: "FeatureCollection", features: feats });
}

// ---------------------------------------------------------------- camera helpers
function padding() {
  const wide = window.matchMedia("(min-width: 900px)").matches;
  if (wide) {
    const sb = document.getElementById("sidebar");
    const w = sb ? sb.getBoundingClientRect().width : 420;
    return { top: 80, bottom: 60, left: w + 40, right: 70 };
  }
  const sheet = document.getElementById("sidebar");
  const h = sheet ? sheet.getBoundingClientRect().height : 300;
  return { top: 80, bottom: Math.min(h + 20, window.innerHeight * 0.6), left: 30, right: 50 };
}

export function flyTo(lon, lat, zoom = 19) {
  if (!map) return;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  map.flyTo({ center: [lon, lat], zoom, padding: padding(), essential: true, duration: reduce ? 0 : 1800 });
}

export function fitBounds(b, maxZoom = 19) {
  if (!map) return;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  map.fitBounds([[b[0], b[1]], [b[2], b[3]]], { padding: padding(), maxZoom, duration: reduce ? 0 : 1400 });
}

export function fitGeometry(geom, maxZoom = 20) {
  if (geom) fitBounds(bbox(geom), maxZoom);
}

export function getCenter() {
  const c = map.getCenter();
  return { lon: c.lng, lat: c.lat };
}

export function getZoom() {
  return map ? map.getZoom() : 0;
}

export function setMarker(lon, lat) {
  if (!map) return;
  if (!marker) {
    const elx = document.createElement("div");
    elx.className = "loc-marker";
    elx.setAttribute("aria-hidden", "true");
    marker = new maplibregl.Marker({ element: elx });
  }
  marker.setLngLat([lon, lat]).addTo(map);
}

export function clearMarker() {
  if (marker) marker.remove();
}

export function resize() {
  if (map) map.resize();
}

export { offset as offsetLonLat, MAPLIBRE_VERSION };
