// SolarScope frontend: bootstrap, single state object, step logic and API orchestration.
import { api, setAccessCodePrompt } from "./api.js";
import * as fmt from "./format.js";
import * as geo from "./geo.js";
import * as M from "./map.js";
import * as charts from "./charts.js";
import {
  $, $$, el, setText, show, toast, errorToast, withBusy, initDialogs, openDialog, promptAccessCode,
  Stepper, initBottomSheet, debounce, numVal, icon,
} from "./ui.js";

// ------------------------------------------------------------------ constants
// Demo: a real flat RCC roof in Coimbatore (the coordinates in the brief fall on a road, so the
// rectangle is centred on the nearest clean flat roof and sized/rotated to match the imagery).
const DEMO = {
  lat: 11.016603,
  lon: 76.955445,
  length_m: 12.6, // along the rotated x axis (≈ east-west)
  width_m: 15.2,
  rotation_deg: 4,
  parapet_m: 0.9,
  tank: { east_m: 2.2, north_m: 2.2, size_m: 2, height_m: 1.8 },
  label: "Demo roof · Coimbatore, Tamil Nadu",
};

const KINDS = {
  tank: { label: "Water tank", h: 1.8 },
  stair_room: { label: "Stair room / headroom", h: 2.4 },
  ac_unit: { label: "AC outdoor unit", h: 0.8 },
  chimney: { label: "Chimney / vent pipe", h: 1.2 },
  skylight: { label: "Skylight", h: 0.2 },
  tree: { label: "Tree (overhang)", h: 6 },
  existing_panels: { label: "Existing panels", h: 0.3 },
  keepout: { label: "Keep-out zone", h: 0 },
  other: { label: "Other object", h: 1 },
};

const ALGO_LABEL = { grid: "Grid (naive)", offset: "Offset search", row_shift: "Row shift", cpsat: "CP-SAT", auto: "Auto" };
const ALGO_HELP = {
  auto: "Runs the fast row-shift heuristic, then an OR-Tools CP-SAT model warm-started from it, for every candidate azimuth and orientation — and keeps the best.",
  cpsat: "Exact maximum-weight placement with Google OR-Tools CP-SAT (time-limited). Modules may break rows to squeeze around obstacles.",
  row_shift: "Every row slides independently to its best offset. Fast and near-optimal on simple roofs.",
  offset: "A single regular grid, with an exhaustive search for the best x/y offset.",
  grid: "Naive baseline: one grid anchored at the roof’s bounding-box corner. Useful for comparison.",
};
const SOURCE_LABEL = { osm: "OpenStreetMap footprint", drawn: "Drawn outline", manual_dims: "From dimensions", surveyed: "Surveyed" };
const UNC_LABEL = {
  interannual_weather: "Year-to-year weather",
  irradiance_data: "Irradiance data",
  model_chain: "PV model chain",
  roof_geometry: "Roof geometry",
  shading_simplification: "Shading model",
};
const RANGES = {
  INR: { capex: [25000, 100000, 500], imp: [1, 20, 0.1], exp: [0, 12, 0.1], step: 500 },
  USD: { capex: [800, 6000, 50], imp: [0.03, 0.6, 0.01], exp: [0, 0.4, 0.01], step: 50 },
  EUR: { capex: [500, 3500, 25], imp: [0.05, 0.7, 0.01], exp: [0, 0.4, 0.01], step: 50 },
};

// ------------------------------------------------------------------ state (single source of truth)
const state = {
  config: null,
  mapReady: false,
  siteId: null,
  address: null,
  location: null, // {lon, lat, label}
  roof: null, // {geometry, source}
  roofProps: { roof_type: "flat", pitch_deg: 20, face_azimuth_deg: 180 },
  obstacles: [], // {uid, geometry, kind, height_m, label}
  nextObsId: 1,
  roofMethod: "pick",
  tiltTouched: false,
  layout: null,
  layoutSig: null,
  layoutStale: false,
  estimate: null,
  estimateFinanceSig: null,
  finance: null, // latest finance result (P50)
  financeP90: null,
  financeSeq: 0,
  financeCtrl: null,
  selectedUid: null,
};

let stepper;
let sheet;

// ------------------------------------------------------------------ small helpers
const byId = (id) => document.getElementById(id);
function setRangeFill(input) {
  const min = parseFloat(input.min) || 0;
  const max = parseFloat(input.max) || 100;
  const v = parseFloat(input.value);
  const pct = max > min ? ((v - min) / (max - min)) * 100 : 0;
  input.style.setProperty("--fill", `${Math.max(0, Math.min(100, pct))}%`);
}
function setSeg(container, value) {
  for (const b of $$(".seg-btn", container)) {
    const on = b.dataset.value === value;
    b.classList.toggle("is-on", on);
    if (b.getAttribute("role") === "radio") b.setAttribute("aria-checked", String(on));
  }
}
function segValue(container) {
  const b = $(".seg-btn.is-on", container);
  return b ? b.dataset.value : null;
}
function bindSeg(container, onChange) {
  for (const b of $$(".seg-btn", container)) {
    b.addEventListener("click", () => {
      setSeg(container, b.dataset.value);
      onChange(b.dataset.value);
    });
  }
  container.addEventListener("keydown", (e) => {
    if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
    const btns = $$(".seg-btn", container);
    const i = btns.indexOf(document.activeElement);
    if (i < 0) return;
    e.preventDefault();
    const j = (i + (e.key === "ArrowRight" ? 1 : btns.length - 1)) % btns.length;
    btns[j].focus();
    btns[j].click();
  });
}
function kpi(label, value, sub, cls = "") {
  return el(`div.kpi${cls ? "." + cls : ""}`, {}, el("div.kpi-label", { text: label, title: label }),
    el("div.kpi-value", { text: value, title: value }), sub ? el("div.kpi-sub", { text: sub, title: sub }) : null);
}
function heroKpi(label, value, sub, sideLabel, sideValue, sideSub) {
  return el("div.kpi.kpi-hero", {},
    el("div", {}, el("div.kpi-label", { text: label }), el("div.kpi-value", { text: value }), sub ? el("div.kpi-sub", { text: sub }) : null),
    el("div.kpi-side", {}, el("div.kpi-label", { text: sideLabel }), el("div.kpi-value", { text: sideValue }), sideSub ? el("div.kpi-sub", { text: sideSub }) : null));
}

// ------------------------------------------------------------------ map hint
function setHint(text, { cancel = false } = {}) {
  const h = byId("map-hint");
  if (!text) {
    h.hidden = true;
    return;
  }
  setText("#map-hint-text", text);
  byId("map-hint-cancel").hidden = !cancel;
  h.hidden = false;
}

function refreshHint() {
  if (!state.mapReady) return;
  const mode = M.getDrawMode();
  if (mode === "polygon") {
    return setHint(state.drawingRole === "roof"
      ? "Click each roof corner · click the first corner (or press Enter) to finish"
      : "Click the obstacle’s corners · click the first corner to finish", { cancel: true });
  }
  if (mode === "rectangle") return setHint("Click one corner of the obstacle, then the opposite corner", { cancel: true });
  if (stepper && stepper.current === 2 && state.picking) {
    return setHint(M.getZoom() < 16 ? "Zoom in closer to select your building" : "Click a building to use its footprint");
  }
  setHint(null);
}

// ------------------------------------------------------------------ step management
function refreshSteps() {
  const hasRoof = !!state.roof;
  const hasLayout = !!(state.layout && state.layout.metrics.panel_count > 0);
  stepper.setEnabled(3, hasRoof);
  stepper.setEnabled(4, hasLayout);
  stepper.setEnabled(5, !!state.estimate);
  stepper.setEnabled(6, !!(state.siteId && state.layout));
  stepper.setDone(1, !!(state.location || hasRoof));
  stepper.setDone(2, hasRoof);
  stepper.setDone(3, hasLayout && !state.layoutStale);
  stepper.setDone(4, !!state.estimate);
  stepper.setDone(5, !!state.estimate);
  stepper.setBadge(3, state.layoutStale ? "stale" : "");
  byId("to-panels-btn").disabled = !hasRoof;
  byId("to-energy-btn").disabled = !hasLayout;
  byId("to-finance-btn").disabled = !state.estimate;
  byId("stale-banner").hidden = !state.layoutStale;
  const estBtn = byId("estimate-btn");
  estBtn.disabled = !hasLayout || state.layoutStale;
  setText("#estimate-hint", state.layoutStale
    ? "The layout is out of date — regenerate it in step 3 first."
    : state.estimate ? "Re-run after changing losses. Weather data is cached." : "The first run downloads weather data and can take ~10 seconds.");
  byId("map-legend").hidden = !state.layout;
}

function onStepChange(step) {
  state.step = step;
  if (!state.mapReady) return;
  M.cancelDrawing();
  const onRoof = step === 2;
  setPicking(onRoof && state.roofMethod === "pick" && !state.roof);
  M.setEditing(onRoof && !!state.roof);
  renderChartsFor(step);
  if (step === 6) renderSummary();
  refreshHint();
  if (sheet && sheet.isSheet && sheet.state === "peek") sheet.set("half");
}

/** Scroll the sidebar (not the page/sheet) so `node` is at the top. */
function scrollPanelTo(node) {
  const sc = byId("sidebar-scroll");
  if (!node || !sc) return;
  const top = node.getBoundingClientRect().top - sc.getBoundingClientRect().top + sc.scrollTop - 8;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  sc.scrollTo({ top, behavior: reduce ? "auto" : "smooth" });
}

function setPicking(on) {
  state.picking = on;
  M.setPickMode(on);
  refreshHint();
}

// ------------------------------------------------------------------ change tracking
function layoutSignature() {
  try {
    return JSON.stringify(buildLayoutBody());
  } catch {
    return null;
  }
}

function markChanged() {
  if (state.layout) {
    state.layoutStale = layoutSignature() !== state.layoutSig;
    M.setLayoutStale(state.layoutStale);
  }
  refreshSteps();
}

// ------------------------------------------------------------------ locate
function setLocation(lon, lat, label) {
  state.location = { lon, lat, label };
  byId("locate-status").hidden = false;
  setText("#locate-label", label || "Selected point");
  setText("#locate-coords", `${lat.toFixed(5)}, ${lon.toFixed(5)}`);
  if (!state.tiltTouched) applyDefaultTilt(lat);
  refreshSteps();
}

function applyDefaultTilt(lat) {
  const t = Math.max(5, Math.min(Math.round(Math.abs(lat)), 20));
  const tilt = byId("tilt");
  tilt.value = String(t);
  setText("#tilt-out", `${t}°`);
  setRangeFill(tilt);
}

function locateAndContinue(lon, lat, label, bounds) {
  M.setMarker(lon, lat);
  if (bounds) M.fitBounds(bounds, 19.5);
  else M.flyTo(lon, lat, 19.3);
  setLocation(lon, lat, label);
  state.address = label || null;
  stepper.go(2);
  toast("Location set. Click your building to load its footprint, or draw it.", "info");
}

const COORD_RE = /^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$/;

function closeResults() {
  const list = byId("search-results");
  list.hidden = true;
  byId("search-input").setAttribute("aria-expanded", "false");
}

function renderResults(results) {
  const list = byId("search-results");
  list.replaceChildren();
  if (!results.length) {
    list.append(el("li.r-empty", { text: "No matches. Try a fuller address, a landmark, or “lat, lon”." }));
  }
  for (const r of results) {
    const btn = el("button", { type: "button", role: "option" },
      el("span.r-pin", {}, icon("info", 16)),
      el("span", {}, el("span.r-name", { text: r.name }), el("span.r-type", { text: (r.type || "place").replace(/_/g, " ") })));
    $(".r-pin", btn).replaceChildren(pinIcon());
    btn.addEventListener("click", () => {
      closeResults();
      byId("search-input").value = r.name.split(",").slice(0, 2).join(",");
      let bounds = null;
      if (Array.isArray(r.bbox) && r.bbox.length === 4) {
        const [s, n, w, e] = r.bbox;
        if (Math.abs(n - s) > 0.004 || Math.abs(e - w) > 0.004) bounds = [w, s, e, n];
      }
      locateAndContinue(r.lon, r.lat, r.name, bounds);
    });
    list.append(el("li", {}, btn));
  }
  list.hidden = false;
  byId("search-input").setAttribute("aria-expanded", "true");
}

function pinIcon() {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", "16");
  svg.setAttribute("height", "16");
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", "M12 21s-7-6.2-7-11.5A7 7 0 0119 9.5C19 14.8 12 21 12 21zm0-9a2.5 2.5 0 100-5 2.5 2.5 0 000 5z");
  p.setAttribute("fill", "currentColor");
  svg.append(p);
  return svg;
}

async function onSearch(e) {
  e.preventDefault();
  const q = byId("search-input").value.trim();
  if (!q) return;
  const m = q.match(COORD_RE);
  if (m) {
    const lat = parseFloat(m[1]);
    const lon = parseFloat(m[2]);
    if (Math.abs(lat) <= 85 && Math.abs(lon) <= 180) {
      closeResults();
      locateAndContinue(lon, lat, `${lat.toFixed(5)}, ${lon.toFixed(5)}`);
      return;
    }
  }
  if (q.length < 3) {
    toast("Type at least 3 characters to search.", "warn");
    return;
  }
  await withBusy(byId("search-btn"), async () => {
    try {
      const res = await api.geocode(q);
      renderResults(res.results || []);
    } catch (err) {
      errorToast(err, "Address search failed");
    }
  });
}

function onGeolocate() {
  if (!("geolocation" in navigator)) {
    toast("Your browser does not support geolocation.", "error");
    return;
  }
  const btn = byId("geolocate-btn");
  withBusy(btn, () => new Promise((resolve) => {
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        const { longitude, latitude, accuracy } = pos.coords;
        locateAndContinue(longitude, latitude, `Your location (±${Math.round(accuracy)} m)`);
        resolve();
      },
      (err) => {
        toast(err.code === 1 ? "Location permission was denied. Search for your address instead." : "Could not get your location. Search for your address instead.", "error");
        resolve();
      },
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 60000 },
    );
  }), "Locating…");
}

// ------------------------------------------------------------------ roof
function applyRoof(geometry, source, { fit = true, silent = false } = {}) {
  const poly = geo.cleanPolygon(geo.polygons(geometry)[0]);
  const area = geo.areaM2(poly);
  if (area < 4) {
    toast("That outline is smaller than 4 m² — pick or draw the roof again.", "error");
    return false;
  }
  if (area > 20000) {
    toast("That outline is larger than 20,000 m² — draw just the roof you want to assess.", "error");
    return false;
  }
  try {
    M.setRoof(poly);
  } catch (err) {
    toast(`Could not use this outline (${err.message}). Try drawing it.`, "error");
    return false;
  }
  state.roof = { geometry: poly, source };
  M.clearMarker();
  if (!state.location) {
    const c = geo.centroid(poly);
    setLocation(c[0], c[1], state.address || "Roof location");
  }
  setPicking(false);
  if (stepper.current === 2) M.setEditing(true);
  renderRoof();
  markChanged();
  if (fit) M.fitGeometry(poly, 20.3);
  if (!silent) toast(`Roof outline set — ${fmt.area(area)}. Drag the corners to fine-tune.`, "success");
  return true;
}

function renderRoof() {
  const has = !!state.roof;
  byId("roof-card").hidden = !has;
  byId("roof-settings").hidden = !has;
  byId("obstacle-group").hidden = !has;
  if (!has) return;
  const g = state.roof.geometry;
  setText("#roof-area", fmt.area(geo.areaM2(g)));
  setText("#roof-perimeter", `Perimeter ${fmt.num(geo.perimeterM(g), 1)} m`);
  setText("#roof-source", SOURCE_LABEL[state.roof.source] || state.roof.source);
}

function clearRoof() {
  M.setRoof(null);
  for (const o of state.obstacles) M.removeObstacle(o.uid);
  state.roof = null;
  state.obstacles = [];
  // a new roof makes the old layout and estimate meaningless
  Object.assign(state, { layout: null, layoutSig: null, layoutStale: false, estimate: null, finance: null, financeP90: null, estimateFinanceSig: null });
  M.renderLayout(null);
  byId("layout-results").hidden = true;
  clearEnergyAndFinance();
  renderObstacles();
  renderRoof();
  markChanged();
  setMethod(state.roofMethod);
}

async function onBuildingClick({ lon, lat, geometry, clipped }) {
  if (geometry && !clipped) {
    applyRoof(geometry, "osm");
    return;
  }
  const status = byId("pick-status");
  status.hidden = false;
  try {
    const fc = await api.buildings(lat, lon, 40);
    const pt = [lon, lat];
    let best = null;
    for (const f of fc.features || []) {
      for (const poly of geo.polygons(f.geometry)) {
        if (geo.pointInPolygon(pt, poly.coordinates)) {
          best = poly;
          break;
        }
      }
      if (best) break;
    }
    if (!best && fc.features && fc.features.length && fc.features[0].properties.distance_m < 2) {
      best = geo.polygons(fc.features[0].geometry)[0];
    }
    if (best) applyRoof(best, "osm");
    else if (geometry) {
      applyRoof(geometry, "osm");
      toast("This building crosses a map-tile edge; its outline may be cut. Adjust the corners if needed.", "warn");
    } else toast("No mapped building here. Use “Draw outline” to trace your roof.", "warn");
  } catch (err) {
    if (geometry) {
      applyRoof(geometry, "osm");
      toast("Full outline unavailable right now — the footprint may be cut at a tile edge. Adjust the corners if needed.", "warn");
    } else {
      const msg = err && err.message ? err.message : "unavailable";
      toast(/draw/i.test(msg) ? `Building outline unavailable: ${msg}.` : `Building outline unavailable (${msg}). Trace the roof with “Draw outline”.`, "error");
    }
  } finally {
    status.hidden = true;
  }
}

function setMethod(method) {
  state.roofMethod = method;
  for (const b of $$("#roof-method .seg-btn")) {
    const on = b.dataset.method === method;
    b.classList.toggle("is-on", on);
    b.setAttribute("aria-selected", String(on));
  }
  byId("method-pick").hidden = method !== "pick";
  byId("method-draw").hidden = method !== "draw";
  byId("method-dims").hidden = method !== "dims";
  M.cancelDrawing();
  setPicking(method === "pick" && stepper.current === 2);
  if (method !== "pick") M.setEditing(stepper.current === 2 && !!state.roof);
  refreshHint();
}

function startDraw(role, shape, kind) {
  if (!state.mapReady) return;
  if (role === "roof" && M.getZoom() < 17) {
    toast("Zoom in on your roof first (the outline needs to be accurate).", "warn");
  }
  state.drawingRole = role;
  M.startDrawing(role, shape, kind);
  refreshHint();
  if (sheet && sheet.isSheet) sheet.set("peek");
}

function cancelDraw() {
  M.cancelDrawing();
  state.drawingRole = null;
  refreshHint();
}

async function onDims() {
  const L = numVal(byId("dim-length"), 0);
  const W = numVal(byId("dim-width"), 0);
  const R = numVal(byId("dim-rot"), 0);
  if (!(L >= 2 && L <= 200 && W >= 2 && W <= 200)) {
    toast("Enter a length and width between 2 and 200 m.", "error");
    return;
  }
  const c = M.getCenter();
  await withBusy(byId("dims-btn"), async () => {
    try {
      const f = await api.rectangle(c.lat, c.lon, L, W, R);
      applyRoof(f.geometry, "manual_dims", { fit: M.getZoom() < 17 });
    } catch (err) {
      errorToast(err, "Could not create the rectangle");
    }
  });
}

// roof properties ----------------------------------------------------
function buildCompass() {
  const c = byId("compass");
  const dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  c.append(el("div.compass-needle", { id: "compass-needle" }), el("div.compass-hub"));
  dirs.forEach((d, i) => {
    const az = i * 45;
    const r = 52;
    const x = 66 + r * Math.sin((az * Math.PI) / 180);
    const y = 66 - r * Math.cos((az * Math.PI) / 180);
    const b = el("button.compass-dir", {
      type: "button", role: "radio", "aria-checked": "false", "aria-label": `${d} (${az}°)`, text: d,
      style: { left: `${x}px`, top: `${y}px` }, dataset: { az: String(az) },
    });
    b.addEventListener("click", () => setFaceAz(az));
    c.append(b);
  });
}

function setFaceAz(az, { fromInput = false } = {}) {
  const v = ((Number(az) % 360) + 360) % 360;
  state.roofProps.face_azimuth_deg = v;
  if (!fromInput) byId("face-az").value = String(Math.round(v));
  byId("compass-needle").style.transform = `rotate(${v}deg)`;
  for (const b of $$(".compass-dir")) b.setAttribute("aria-checked", String(Number(b.dataset.az) === Math.round(v)));
  setText("#face-out", `${fmt.compass(v)} (${Math.round(v)}°)`);
  markChanged();
}

function setRoofType(type) {
  state.roofProps.roof_type = type;
  setSeg(byId("roof-type"), type);
  byId("pitched-fields").hidden = type !== "pitched";
  byId("parapet-field").hidden = type === "pitched";
  byId("flat-mount").hidden = type === "pitched";
  byId("pitched-mount").hidden = type !== "pitched";
  markChanged();
}

// obstacles ---------------------------------------------------------
function addObstacle(geometry, kind = "other", height, label, { silent = false, uid } = {}) {
  const id = uid || `o${state.nextObsId++}`;
  const k = KINDS[kind] ? kind : "other";
  const h = k === "keepout" ? 0 : height ?? KINDS[k].h;
  const geom = geo.cleanPolygon(geo.polygons(geometry)[0]);
  try {
    M.setObstacle(id, geom, k);
  } catch (err) {
    toast(`Could not add the obstacle (${err.message}).`, "error");
    return null;
  }
  state.obstacles.push({ uid: id, geometry: geom, kind: k, height_m: h, label: label || null });
  renderObstacles();
  markChanged();
  if (!silent) toast(k === "keepout" ? "Keep-out zone added — modules will avoid it." : `${KINDS[k].label} added. Check its height in the list.`, "success");
  return id;
}

function deleteObstacle(uid) {
  M.removeObstacle(uid);
  state.obstacles = state.obstacles.filter((o) => o.uid !== uid);
  renderObstacles();
  markChanged();
}

function renderObstacles() {
  const list = byId("obstacle-list");
  list.replaceChildren();
  byId("obstacle-empty").hidden = state.obstacles.length > 0;
  state.obstacles.forEach((o, i) => {
    const kindSel = el("select", { id: `obs-kind-${o.uid}` });
    for (const [k, v] of Object.entries(KINDS)) kindSel.append(el("option", { value: k, text: v.label }));
    kindSel.value = o.kind;
    const hIn = el("input", { id: `obs-h-${o.uid}`, type: "number", min: "0", max: "40", step: "0.1", value: String(o.height_m), inputmode: "decimal" });
    hIn.disabled = o.kind === "keepout";
    const dot = el(`span.obs-dot${o.kind === "keepout" ? ".is-keepout" : ""}`, { "aria-hidden": "true" });
    const title = el("button", { type: "button", text: `${i + 1}. ${o.label || KINDS[o.kind].label}`, title: "Select on map" });
    title.addEventListener("click", () => {
      M.selectUid(o.uid);
      M.fitGeometry(o.geometry, 20.5);
    });
    const areaSpan = el("span.obs-area", { id: `obs-area-${o.uid}`, text: fmt.area(geo.areaM2(o.geometry)) });
    const del = el("button.btn-icon", { type: "button", "aria-label": `Delete obstacle ${i + 1}`, title: "Delete" }, icon("trash", 16));
    del.addEventListener("click", () => deleteObstacle(o.uid));
    kindSel.addEventListener("change", () => {
      const prevDefault = KINDS[o.kind].h;
      o.kind = kindSel.value;
      if (o.kind === "keepout") o.height_m = 0;
      else if (o.height_m === prevDefault || o.height_m === 0) o.height_m = KINDS[o.kind].h;
      o.label = null;
      M.setObstacleKind(o.uid, o.kind);
      renderObstacles();
      markChanged();
    });
    hIn.addEventListener("input", () => {
      const v = parseFloat(hIn.value);
      if (Number.isFinite(v) && v >= 0 && v <= 40) {
        o.height_m = v;
        markChanged();
      }
    });
    const li = el("li.obstacle-item", { id: `obs-${o.uid}`, dataset: { uid: o.uid } },
      el("div.obs-title", {}, dot, title, areaSpan),
      el("div.field", {}, el("label", { for: kindSel.id, text: "Type" }), kindSel),
      el("div.field", {}, el("label", { for: hIn.id, text: "Height (m)" }), hIn),
      del);
    if (state.selectedUid === o.uid) li.classList.add("is-selected");
    list.append(li);
  });
}

function onSelect(role, uid) {
  state.selectedUid = role === "obstacle" ? uid : null;
  for (const li of $$(".obstacle-item")) li.classList.toggle("is-selected", li.dataset.uid === state.selectedUid);
  if (state.selectedUid) {
    const li = byId(`obs-${uid}`);
    if (li) li.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
}

// ------------------------------------------------------------------ layout
function panelSpec() {
  return {
    width_m: numVal(byId("pw"), 1.134),
    length_m: numVal(byId("pl"), 2.278),
    power_w: numVal(byId("pp"), 550),
    gap_m: numVal(byId("gap"), 0.02),
    orientation: segValue(byId("orientation")) || "auto",
  };
}

function roofPayload() {
  if (!state.roof) return null;
  const pitched = state.roofProps.roof_type === "pitched";
  return {
    geometry: state.roof.geometry,
    source: state.roof.source,
    roof_type: state.roofProps.roof_type,
    pitch_deg: pitched ? numVal(byId("pitch"), 20) : 0,
    face_azimuth_deg: pitched ? state.roofProps.face_azimuth_deg : 180,
    parapet_height_m: pitched ? 0 : Math.max(0, Math.min(3, numVal(byId("parapet"), 0))),
  };
}

function obstaclesPayload() {
  return state.obstacles.map((o) => ({
    geometry: o.geometry, height_m: o.kind === "keepout" ? 0 : o.height_m, kind: o.kind,
    label: (o.label || KINDS[o.kind].label).slice(0, 60),
  }));
}

function buildLayoutBody() {
  const azMode = byId("az-mode").value;
  const body = {
    roof: roofPayload(),
    obstacles: obstaclesPayload(),
    panel: panelSpec(),
    mounting: {
      tilt_deg: numVal(byId("tilt"), 12),
      azimuth_mode: azMode,
      azimuth_deg: azMode === "manual" ? numVal(byId("az-deg"), 180) : 180,
      extra_row_gap_m: numVal(byId("extra-gap"), 0),
    },
    setback_m: numVal(byId("setback"), 0.6),
    obstacle_clearance_m: numVal(byId("clearance"), 0.3),
    algorithm: byId("algorithm").value,
    max_shade: numVal(byId("max-shade"), 35) / 100,
  };
  const t = parseFloat(byId("target-kwp").value);
  if (Number.isFinite(t) && t > 0) body.target_kwp = t;
  return body;
}

async function ensureSite() {
  if (state.siteId) return state.siteId;
  const rec = await api.createSite({
    name: "Rooftop assessment",
    address: (state.address || (state.location && state.location.label) || "").slice(0, 300) || null,
    roof: roofPayload(),
    obstacles: obstaclesPayload(),
  });
  state.siteId = rec.id;
  const url = new URL(window.location.href);
  url.searchParams.set("site", rec.id);
  history.replaceState(null, "", url);
  return rec.id;
}

async function onGenerateLayout() {
  if (!state.roof) return;
  await withBusy(byId("layout-btn"), async () => {
    try {
      const body = buildLayoutBody();
      const sig = JSON.stringify(body);
      const id = await ensureSite();
      const res = await api.layout(id, body);
      state.layout = res;
      state.layoutSig = sig;
      state.layoutStale = layoutSignature() !== sig;
      state.estimate = null; // the server clears the estimate when the layout changes
      state.finance = null;
      state.estimateFinanceSig = null;
      M.renderLayout(res, { stale: state.layoutStale });
      renderLayoutResults();
      clearEnergyAndFinance();
      refreshSteps();
      scrollPanelTo(byId("layout-results"));
      const n = res.metrics.panel_count;
      if (n > 0) toast(`${n} modules · ${fmt.num(res.metrics.kwp, 2)} kWp placed.`, "success");
      else toast("No modules fit. Try a smaller setback or clearance, a smaller module, or remove keep-out zones.", "warn", { timeout: 9000 });
    } catch (err) {
      errorToast(err, "Layout failed");
    }
  }, "Optimising layout…");
}

function renderLayoutResults() {
  const L = state.layout;
  byId("layout-results").hidden = !L;
  if (!L) return;
  const m = L.metrics;
  const kp = byId("layout-kpis");
  kp.replaceChildren(
    heroKpi("System size", `${fmt.num(m.kwp, 2)} kWp`, `${m.panel_count} modules · ${m.orientation}`,
      "Mounting", `${fmt.deg(m.tilt_deg)} tilt`, `facing ${fmt.compass(m.azimuth_deg)} (${fmt.deg(m.azimuth_deg)})`),
    kpi("Usable area", fmt.area(m.usable_area_m2), `of ${fmt.area(m.roof_area_m2)} roof`),
    kpi("Utilisation", fmt.pct(m.utilization_pct, 0), `GCR ${fmt.num(m.ground_coverage_ratio, 2)}`),
    kpi("Mean shading", fmt.pct(m.mean_shade_loss_pct, 1), "beam-light loss", m.mean_shade_loss_pct > 10 ? "is-bad" : ""),
    kpi("Row gap", m.mounting === "rack" ? `${fmt.num(m.row_gap_m, 2)} m` : "Flush", m.mounting === "rack" ? `pitch ${fmt.num(m.row_pitch_m, 2)} m` : "no inter-row gap"),
    kpi("Excluded", fmt.area(m.excluded_area_m2), "not usable"),
    kpi("Optimiser", ALGO_LABEL[m.algorithm] || m.algorithm, fmt.ms(m.runtime_ms)),
  );
  // algorithm comparison
  const tbody = $("#alt-table tbody");
  tbody.replaceChildren();
  const alts = [...(L.alternatives || [])].sort((a, b) => b.count - a.count || (b.energy_index || 0) - (a.energy_index || 0));
  let chosenMarked = false;
  for (const a of alts.slice(0, 8)) {
    const chosen = !chosenMarked && a.algorithm === m.algorithm && a.orientation === m.orientation &&
      Math.abs(a.azimuth - m.azimuth_deg) < 0.6 && a.count === m.panel_count;
    if (chosen) chosenMarked = true;
    const name = el("td", {}, `${ALGO_LABEL[a.algorithm] || a.algorithm}${a.status === "optimal" ? " ✓" : ""}`,
      chosen ? el("span.chosen-tag", { text: "★", title: "Chosen layout", "aria-label": "chosen" }) : null);
    tbody.append(el(`tr${chosen ? ".is-chosen" : ""}`, {},
      name,
      el("td", { text: `${fmt.deg(a.azimuth)} ${a.orientation === "portrait" ? "portr." : "landsc."}`, title: a.orientation }),
      el("td.num", { text: fmt.num(a.count) }),
      el("td.num", { text: fmt.ms(a.runtime_ms) })));
  }
  tbody.append(el("tr.is-baseline", {},
    el("td", { text: "Area ÷ module", title: "Rule-of-thumb estimate" }),
    el("td", { text: "—" }),
    el("td.num", { text: fmt.num(m.area_factor_estimate_panels) }),
    el("td.num", { text: "—" })));
  const heur = alts.filter((a) => a.algorithm !== "cpsat").reduce((mx, a) => Math.max(mx, a.count), 0);
  const note = [];
  if (heur && m.panel_count > heur) note.push(`The optimiser placed ${m.panel_count - heur} more module${m.panel_count - heur > 1 ? "s" : ""} than the best heuristic.`);
  if (m.area_factor_estimate_panels && m.area_factor_estimate_panels !== m.panel_count) {
    note.push(`A naive area-factor estimate would say ${m.area_factor_estimate_panels}.`);
  }
  note.push("✓ = proven optimal on the candidate lattice.");
  setText("#alt-note", note.join(" "));
  setText("#algo-runtime", `${alts.length} runs · ${fmt.ms(m.runtime_ms)} total`);
}

function onPresetChange() {
  const id = byId("preset").value;
  const p = state.config && state.config.panel_presets.find((x) => x.id === id);
  if (p) {
    byId("pw").value = String(p.width_m);
    byId("pl").value = String(p.length_m);
    byId("pp").value = String(p.power_w);
  }
  markChanged();
}

function syncPresetFromFields() {
  if (!state.config) return;
  const w = numVal(byId("pw"));
  const l = numVal(byId("pl"));
  const p = numVal(byId("pp"));
  const match = state.config.panel_presets.find((x) => Math.abs(x.width_m - w) < 1e-6 && Math.abs(x.length_m - l) < 1e-6 && Math.abs(x.power_w - p) < 1e-6);
  byId("preset").value = match ? match.id : "custom";
}

// ------------------------------------------------------------------ energy
function clearEnergyAndFinance() {
  byId("energy-results").hidden = true;
  charts.destroyAll();
  byId("finance-kpis").replaceChildren();
  setText("#p90-note", "");
}

async function onEstimate() {
  if (!state.siteId || !state.layout) return;
  const lossesEl = byId("losses");
  await withBusy(byId("estimate-btn"), async () => {
    try {
      const fin = financeInputs();
      const res = await api.estimate(state.siteId, { losses_pct: numVal(lossesEl, 14), crosscheck: true, finance: fin });
      state.estimate = res;
      state.estimateFinanceSig = JSON.stringify(fin);
      state.finance = { ...res.finance, sensitivity: res.sensitivity };
      state.financeP90 = res.finance_p90;
      renderEnergy();
      renderFinance();
      refreshSteps();
      toast(`Estimated ${fmt.kwh(res.energy.annual_kwh)} per year.`, "success");
      scrollPanelTo(byId("energy-results"));
    } catch (err) {
      errorToast(err, "Energy estimate failed");
    }
  }, "Simulating 8,760 hours…");
}

function renderEnergy() {
  const est = state.estimate;
  byId("energy-results").hidden = !est;
  if (!est) return;
  const e = est.energy;
  const u = est.uncertainty || {};
  byId("energy-kpis").replaceChildren(
    heroKpi("Annual generation (P50)", fmt.kwh(e.annual_kwh), `${fmt.num(est.system.kwp, 2)} kWp · ${est.system.panel_count} modules`,
      "P90 (poor year)", fmt.kwh(u.p90_kwh), `P75 ${fmt.kwh(u.p75_kwh)}`),
    kpi("Specific yield", fmt.num(e.specific_yield_kwh_per_kwp), "kWh per kWp · year"),
    kpi("Performance ratio", fmt.frac(e.performance_ratio, 1), "AC out ÷ ideal"),
    kpi("Capacity factor", fmt.frac(e.capacity_factor, 1), "of nameplate"),
    kpi("Plane-of-array sun", fmt.num(e.poa_kwh_m2), `kWh/m² · GHI ${fmt.num(e.ghi_kwh_m2)}`),
    kpi("Peak AC output", `${fmt.num(e.peak_ac_kw, 1)} kW`, "hourly maximum"),
    kpi("Shading loss", fmt.kwh(e.shading_loss_kwh), "per year"),
  );
  const conf = e.weather_confidence || "medium";
  const badge = byId("weather-badge");
  badge.className = `badge badge-${conf}`;
  badge.textContent = `${conf[0].toUpperCase()}${conf.slice(1)} confidence weather`;
  setText("#weather-source", e.weather_source || "");
  const cc = est.crosscheck;
  if (cc && Number.isFinite(cc.difference_pct)) {
    const d = cc.difference_pct;
    setText("#crosscheck-diff", `vs PVGIS: ${d >= 0 ? "+" : ""}${fmt.num(d, 1)}%`);
    setText("#crosscheck-note", `${cc.source}: ${fmt.kwh(cc.annual_kwh)}/yr. ${cc.note || ""}`);
  } else {
    setText("#crosscheck-diff", "");
    setText("#crosscheck-note", "PVGIS cross-check unavailable for this run.");
  }
  // uncertainty
  const list = byId("unc-list");
  list.replaceChildren();
  const comps = Object.entries(u.components || {});
  const maxC = Math.max(0.01, ...comps.map(([, v]) => v));
  for (const [k, v] of comps) {
    const bar = el("span", { style: { width: `${(v / maxC) * 100}%` } });
    list.append(el("div.unc-row", {}, el("span", { text: UNC_LABEL[k] || k.replace(/_/g, " ") }),
      el("div.unc-bar", { role: "img", "aria-label": `${fmt.frac(v, 1)}` }, bar), el("span.num", { text: `±${fmt.frac(v, 1)}` })));
  }
  setText("#sigma-text", Number.isFinite(u.sigma_rel) ? `combined ±${fmt.frac(u.sigma_rel, 1)}` : "");
  renderChartsFor(stepper.current);
}

// ------------------------------------------------------------------ finance
function cur() {
  return byId("currency").value || "INR";
}

function financeInputs() {
  const c = cur();
  const d = (state.config && state.config.currencies[c]) || {};
  return {
    currency: c,
    capex_per_kwp: numVal(byId("capex"), d.capex_per_kwp || 0),
    subsidy_scheme: byId("subsidy").value,
    subsidy_custom: numVal(byId("subsidy-custom"), 0),
    state_subsidy_per_kwp: numVal(byId("state-subsidy"), 0),
    state_subsidy_cap: numVal(byId("state-cap"), 0),
    import_tariff: numVal(byId("import-tariff"), d.import_tariff || 0),
    export_tariff: numVal(byId("export-tariff"), d.export_tariff || 0),
    metering: byId("metering").value,
    annual_consumption_kwh: numVal(byId("consumption"), 0),
    self_consumption_share: numVal(byId("selfcons"), 60) / 100,
    tariff_escalation: numVal(byId("escalation"), 3) / 100,
    discount_rate: numVal(byId("discount"), 8) / 100,
    om_pct_of_capex: numVal(byId("om"), 1) / 100,
    lifetime_years: Math.round(Math.max(1, Math.min(40, numVal(byId("lifetime"), 25)))),
    inverter_cost_per_kwp: numVal(byId("inverter-cost"), d.inverter_cost_per_kwp || 0),
    degradation_annual: numVal(byId("degradation"), 0.5) / 100,
    grid_emission_factor_kg_per_kwh: d.grid_emission_factor_kg_per_kwh ?? 0.71,
  };
}

function setRange(id, [min, max, step], value) {
  const r = byId(id);
  r.min = String(min);
  r.max = String(Math.max(max, value));
  r.step = String(step);
  r.value = String(value);
  setRangeFill(r);
}

function applyCurrencyDefaults(code, { keepValues = null } = {}) {
  const d = state.config.currencies[code];
  if (!d) return;
  fmt.setCurrency(code, d.symbol);
  const rg = RANGES[code] || RANGES.USD;
  const v = keepValues || d;
  setRange("capex", rg.capex, v.capex_per_kwp);
  setRange("import-tariff", rg.imp, v.import_tariff);
  setRange("export-tariff", rg.exp, v.export_tariff);
  const cons = byId("consumption");
  cons.max = String(Math.max(40000, v.annual_consumption_kwh || 0));
  cons.value = String(v.annual_consumption_kwh ?? d.annual_consumption_kwh);
  setRangeFill(cons);
  byId("inverter-cost").value = String(v.inverter_cost_per_kwp ?? d.inverter_cost_per_kwp);
  byId("state-subsidy").step = String(rg.step);
  const sub = byId("subsidy");
  for (const o of sub.options) {
    if (o.value.startsWith("pm_")) o.disabled = code !== "INR";
  }
  sub.value = v.subsidy_scheme || d.subsidy_scheme || "none";
  if (sub.selectedOptions[0] && sub.selectedOptions[0].disabled) sub.value = "none";
  setText("#currency-note", d.note || "");
  updateFinanceOutputs();
}

function updateFinanceOutputs() {
  setText("#capex-out", `${fmt.money(numVal(byId("capex")))}/kWp`);
  setText("#import-out", fmt.rate(numVal(byId("import-tariff"))));
  setText("#export-out", fmt.rate(numVal(byId("export-tariff"))));
  setText("#consumption-out", `${fmt.num(numVal(byId("consumption")))} kWh/yr`);
  setText("#selfcons-out", `${fmt.num(numVal(byId("selfcons")))}%`);
  setText("#escalation-out", `${fmt.num(numVal(byId("escalation")), 1)}%/yr`);
  setText("#discount-out", `${fmt.num(numVal(byId("discount")), 1)}%`);
  byId("subsidy-custom-field").hidden = byId("subsidy").value !== "custom";
  byId("selfcons-field").hidden = byId("metering").value !== "net_billing";
}

const refreshFinance = debounce(async () => {
  if (!state.estimate) return;
  const fin = financeInputs();
  const seq = ++state.financeSeq;
  if (state.financeCtrl) state.financeCtrl.abort();
  const ctrl = new AbortController();
  state.financeCtrl = ctrl;
  const kwp = state.estimate.system.kwp;
  byId("finance-kpis").classList.add("is-updating");
  try {
    const p90kwh = state.estimate.uncertainty && state.estimate.uncertainty.p90_kwh;
    const [p50, p90] = await Promise.all([
      api.finance({ kwp, annual_kwh: state.estimate.energy.annual_kwh, finance: fin }, ctrl.signal),
      p90kwh ? api.finance({ kwp, annual_kwh: p90kwh, finance: fin }, ctrl.signal) : Promise.resolve(null),
    ]);
    if (seq !== state.financeSeq) return;
    state.finance = p50;
    if (p90) state.financeP90 = p90;
    renderFinance();
  } catch (err) {
    if (!err.aborted) errorToast(err, "Finance update failed");
  } finally {
    if (seq === state.financeSeq) byId("finance-kpis").classList.remove("is-updating");
  }
}, 250);

function onFinanceInput() {
  updateFinanceOutputs();
  refreshFinance();
  refreshReportSync();
}

function renderFinance() {
  const f = state.finance;
  if (!f) return;
  const lifetime = (f.inputs && f.inputs.lifetime_years) || f.years.length;
  byId("finance-kpis").replaceChildren(
    heroKpi("Net cost after subsidy", fmt.money(f.net_capex, { compact: true }), `gross ${fmt.money(f.gross_capex, { compact: true })}`,
      "Simple payback", fmt.years(f.simple_payback_years), `discounted ${fmt.years(f.discounted_payback_years)}`),
    kpi("Subsidy", fmt.money(f.subsidy, { compact: true }), f.inputs ? schemeLabel(f.inputs.subsidy_scheme) : ""),
    kpi("First-year savings", fmt.money(f.first_year_savings, { compact: true }), "bill reduction"),
    kpi("NPV", fmt.money(f.npv, { compact: true }), `at ${fmt.frac(f.inputs ? f.inputs.discount_rate : 0.08, 1)}`, f.npv >= 0 ? "is-good" : "is-bad"),
    kpi("IRR", Number.isFinite(f.irr) ? fmt.frac(f.irr, 1) : "—", "project return"),
    kpi("LCOE", fmt.rate(f.lcoe_per_kwh), "lifetime cost / kWh"),
    kpi(`${lifetime}-yr net savings`, fmt.money(f.lifetime_net_savings, { compact: true }), "after all costs"),
    kpi("CO₂ avoided", `${fmt.num(f.co2_avoided_t_lifetime, 0)} t`, `over ${lifetime} years`),
    kpi("Lifetime output", fmt.kwh(f.lifetime_generation_kwh), "with degradation"),
  );
  const p90 = state.financeP90;
  setText("#p90-note", p90
    ? `In a poor solar year (P90 yield) the payback would be ${fmt.years(p90.simple_payback_years)} and the NPV ${fmt.money(p90.npv, { compact: true })}.`
    : "");
  renderChartsFor(stepper.current);
}

function schemeLabel(s) {
  return { pm_surya_ghar: "PM Surya Ghar", pm_surya_ghar_special: "PM Surya Ghar (special)", none: "no subsidy", custom: "custom" }[s] || s;
}

function renderChartsFor(step) {
  if (step === 4 && state.estimate) {
    charts.monthlyChart(byId("monthly-chart"), state.estimate.energy, state.estimate.crosscheck);
    charts.hourlyChart(byId("hourly-chart"), state.estimate.energy.hourly_profile_kw || []);
  }
  if (step === 5 && state.finance) {
    charts.cashflowChart(byId("cashflow-chart"), state.finance);
    charts.tornadoChart(byId("tornado-chart"), state.finance.sensitivity || []);
  }
}

// ------------------------------------------------------------------ report
function shareUrl() {
  const url = new URL(window.location.href);
  url.search = "";
  url.hash = "";
  url.searchParams.set("site", state.siteId);
  return url.toString();
}

function refreshReportSync() {
  const dirty = !!state.estimate && JSON.stringify(financeInputs()) !== state.estimateFinanceSig;
  byId("report-sync").hidden = !dirty;
}

function renderSummary() {
  const card = byId("summary-card");
  card.replaceChildren();
  if (!state.layout) return;
  const m = state.layout.metrics;
  const est = state.estimate;
  const f = state.finance;
  const loc = state.location;
  card.append(el("div.summary-head", {},
    el("div", {}, el("div.eyebrow", { text: "Site" }),
      el("div.strong", { text: state.address || (loc && loc.label) || "Rooftop assessment" }),
      el("div.small.muted", { text: loc ? `${loc.lat.toFixed(5)}, ${loc.lon.toFixed(5)} · ID ${state.siteId}` : `ID ${state.siteId}` })),
    el("span.badge.badge-high", { text: state.layoutStale ? "Layout outdated" : "Ready" })));
  const items = [
    ["System", `${fmt.num(m.kwp, 2)} kWp · ${m.panel_count} modules`],
    ["Roof", `${fmt.area(m.roof_area_m2)} (${fmt.area(m.usable_area_m2)} usable)`],
  ];
  if (est) {
    items.push(["Annual energy (P50)", fmt.kwh(est.energy.annual_kwh)], ["P90 energy", fmt.kwh(est.uncertainty.p90_kwh)]);
  }
  if (f) {
    items.push(["Net cost", fmt.money(f.net_capex, { compact: true })], ["Payback", fmt.years(f.simple_payback_years)],
      ["First-year savings", fmt.money(f.first_year_savings, { compact: true })], ["NPV", fmt.money(f.npv, { compact: true })]);
  }
  card.append(el("div.summary-grid", {}, items.map(([k, v]) => el("div.summary-item", {}, el("div.k", { text: k }), el("div.v", { text: v })))));
  if (!est) {
    const b = el("button.btn.btn-secondary.btn-sm", { type: "button", text: "Estimate energy & savings →" });
    b.addEventListener("click", () => stepper.go(4));
    card.append(b);
  }
  byId("share-url").value = shareUrl();
  refreshReportSync();
}

async function copyShare() {
  const url = shareUrl();
  byId("share-url").value = url;
  try {
    await navigator.clipboard.writeText(url);
    toast("Share link copied to the clipboard.", "success");
  } catch {
    const input = byId("share-url");
    input.focus();
    input.select();
    toast("Press Ctrl+C (⌘C) to copy the selected link.", "info");
  }
}

async function downloadJson() {
  await withBusy(byId("download-json-btn"), async () => {
    try {
      const data = await api.reportJson(state.siteId);
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const a = el("a", { href: URL.createObjectURL(blob), download: `solarscope-${state.siteId}.json` });
      document.body.append(a);
      a.click();
      setTimeout(() => {
        URL.revokeObjectURL(a.href);
        a.remove();
      }, 1000);
    } catch (err) {
      errorToast(err, "Download failed");
    }
  });
}

function openReport() {
  const url = new URL(api.reportUrl(state.siteId), window.location.href).toString();
  const w = window.open(url, "_blank", "noopener");
  if (!w) toast("Pop-up blocked — allow pop-ups or use the share link.", "warn");
}

async function saveFinanceToReport() {
  await withBusy(byId("save-finance-btn"), async () => {
    try {
      const fin = financeInputs();
      const res = await api.estimate(state.siteId, { losses_pct: numVal(byId("losses"), 14), crosscheck: true, finance: fin });
      state.estimate = res;
      state.estimateFinanceSig = JSON.stringify(fin);
      state.finance = { ...res.finance, sensitivity: res.sensitivity };
      state.financeP90 = res.finance_p90;
      renderEnergy();
      renderFinance();
      renderSummary();
      toast("Report updated with your finance assumptions.", "success");
    } catch (err) {
      errorToast(err, "Could not update the report");
    }
  }, "Saving…");
}

function newSite() {
  if (state.siteId && !window.confirm("Start a new assessment? The current one stays available at its share link.")) return;
  M.clearDrawings();
  M.renderLayout(null);
  M.clearMarker();
  Object.assign(state, {
    siteId: null, address: null, location: null, roof: null, obstacles: [], layout: null, layoutSig: null,
    layoutStale: false, estimate: null, finance: null, financeP90: null, estimateFinanceSig: null, selectedUid: null,
  });
  history.replaceState(null, "", window.location.pathname);
  renderRoof();
  renderObstacles();
  byId("layout-results").hidden = true;
  byId("locate-status").hidden = true;
  clearEnergyAndFinance();
  refreshSteps();
  stepper.go(1);
}

// ------------------------------------------------------------------ demo
async function loadDemo() {
  if (!state.mapReady) return;
  await withBusy(byId("demo-btn"), async () => {
    try {
      if (state.siteId || state.roof) {
        M.clearDrawings();
        M.renderLayout(null);
        Object.assign(state, { siteId: null, roof: null, obstacles: [], layout: null, layoutSig: null, layoutStale: false, estimate: null, finance: null, estimateFinanceSig: null });
        history.replaceState(null, "", window.location.pathname);
        clearEnergyAndFinance();
        byId("layout-results").hidden = true;
      }
      const [roofF, tankF] = await Promise.all([
        api.rectangle(DEMO.lat, DEMO.lon, DEMO.length_m, DEMO.width_m, DEMO.rotation_deg),
        (() => {
          const [tlon, tlat] = geo.offset(DEMO.lon, DEMO.lat, DEMO.tank.east_m, DEMO.tank.north_m);
          return api.rectangle(tlat, tlon, DEMO.tank.size_m, DEMO.tank.size_m, DEMO.rotation_deg);
        })(),
      ]);
      state.address = DEMO.label;
      setLocation(DEMO.lon, DEMO.lat, DEMO.label);
      M.clearMarker();
      setRoofType("flat");
      byId("parapet").value = String(DEMO.parapet_m);
      stepper.go(2);
      applyRoof(roofF.geometry, "manual_dims", { silent: true });
      addObstacle(tankF.geometry, "tank", DEMO.tank.height_m, "Water tank", { silent: true });
      toast("Demo roof loaded: a 0.9 m-parapet terrace with a water tank. Continue to Panels & layout.", "success", { timeout: 6000 });
    } catch (err) {
      errorToast(err, "Could not load the demo");
    }
  }, "Loading demo…");
}

// ------------------------------------------------------------------ restore ?site=<id>
async function restoreSite(id) {
  let site;
  try {
    site = await api.getSite(id);
  } catch (err) {
    errorToast(err, err.status === 404 ? "Saved site not found" : "Could not load the saved site");
    const url = new URL(window.location.href);
    url.searchParams.delete("site");
    history.replaceState(null, "", url);
    return;
  }
  state.siteId = site.id;
  state.address = site.address || null;
  const r = site.roof;
  const loc = site.location || {};
  if (Number.isFinite(loc.lat)) setLocation(loc.lon, loc.lat, site.address || "Saved site");
  setRoofType(r.roof_type || "flat");
  if (r.roof_type === "pitched") {
    byId("pitch").value = String(r.pitch_deg || 20);
    setText("#pitch-out", `${byId("pitch").value}°`);
    setRangeFill(byId("pitch"));
    setFaceAz(r.face_azimuth_deg ?? 180);
  } else {
    byId("parapet").value = String(r.parapet_height_m ?? 0);
  }
  stepper.go(2);
  applyRoof(r.geometry, r.source || "drawn", { silent: true });
  for (const o of site.obstacles || []) addObstacle(o.geometry, o.kind, o.height_m, o.label, { silent: true });

  const lay = site.layout;
  if (lay) {
    const q = lay.request || {};
    const p = q.panel || {};
    if (p.width_m) byId("pw").value = String(p.width_m);
    if (p.length_m) byId("pl").value = String(p.length_m);
    if (p.power_w) byId("pp").value = String(p.power_w);
    if (p.gap_m !== undefined) byId("gap").value = String(p.gap_m);
    syncPresetFromFields();
    setSeg(byId("orientation"), p.orientation || "auto");
    const mt = q.mounting || {};
    if (mt.tilt_deg !== undefined) {
      byId("tilt").value = String(mt.tilt_deg);
      setText("#tilt-out", `${mt.tilt_deg}°`);
      setRangeFill(byId("tilt"));
      state.tiltTouched = true;
    }
    byId("az-mode").value = mt.azimuth_mode || "auto";
    byId("az-deg").value = String(mt.azimuth_deg ?? 180);
    byId("az-manual-field").hidden = byId("az-mode").value !== "manual";
    byId("extra-gap").value = String(mt.extra_row_gap_m ?? 0);
    byId("setback").value = String(q.setback_m ?? 0.6);
    byId("clearance").value = String(q.obstacle_clearance_m ?? 0.3);
    byId("algorithm").value = q.algorithm || "auto";
    setText("#algo-help", ALGO_HELP[byId("algorithm").value]);
    const ms = Math.round((q.max_shade ?? 0.35) * 100);
    byId("max-shade").value = String(ms);
    setText("#max-shade-out", `${ms}%`);
    byId("target-kwp").value = q.target_kwp ? String(q.target_kwp) : "";
    state.layout = lay;
    state.layoutSig = layoutSignature();
    state.layoutStale = false;
    M.renderLayout(lay);
    renderLayoutResults();
  }
  const est = site.estimate;
  if (est) {
    const a = est.assumptions || {};
    if (a.model && Number.isFinite(a.model.losses_pct)) {
      byId("losses").value = String(a.model.losses_pct);
      setText("#losses-out", `${a.model.losses_pct}%`);
      setRangeFill(byId("losses"));
    }
    const fi = a.finance || (est.finance && est.finance.inputs);
    if (fi) applyFinanceInputs(fi);
    state.estimate = est;
    state.estimateFinanceSig = JSON.stringify(financeInputs());
    state.finance = { ...est.finance, sensitivity: est.sensitivity };
    state.financeP90 = est.finance_p90;
    renderEnergy();
    renderFinance();
  }
  refreshSteps();
  stepper.go(est ? 6 : lay ? 3 : 2);
  if (state.roof) M.fitGeometry(state.roof.geometry, 20.3);
  toast("Saved assessment restored.", "success");
}

function applyFinanceInputs(fi) {
  const code = state.config.currencies[fi.currency] ? fi.currency : "INR";
  byId("currency").value = code;
  applyCurrencyDefaults(code, { keepValues: fi });
  byId("metering").value = fi.metering || "net_metering";
  byId("subsidy-custom").value = String(fi.subsidy_custom || 0);
  byId("state-subsidy").value = String(fi.state_subsidy_per_kwp || 0);
  byId("state-cap").value = String(fi.state_subsidy_cap || 0);
  const pairs = [["selfcons", (fi.self_consumption_share ?? 0.6) * 100], ["escalation", (fi.tariff_escalation ?? 0.03) * 100],
    ["discount", (fi.discount_rate ?? 0.08) * 100]];
  for (const [id, v] of pairs) {
    byId(id).value = String(Math.round(v * 10) / 10);
    setRangeFill(byId(id));
  }
  byId("om").value = String(Math.round((fi.om_pct_of_capex ?? 0.01) * 1000) / 10);
  byId("lifetime").value = String(fi.lifetime_years ?? 25);
  byId("degradation").value = String(Math.round((fi.degradation_annual ?? 0.005) * 10000) / 100);
  if (fi.inverter_cost_per_kwp !== undefined) byId("inverter-cost").value = String(fi.inverter_cost_per_kwp);
  updateFinanceOutputs();
}

// ------------------------------------------------------------------ wiring
function wireInputs() {
  byId("search-form").addEventListener("submit", onSearch);
  byId("search-input").addEventListener("keydown", (e) => {
    const list = byId("search-results");
    if (e.key === "Escape") closeResults();
    if (e.key === "ArrowDown" && !list.hidden) {
      e.preventDefault();
      const first = $("button", list);
      if (first) first.focus();
    }
  });
  byId("search-results").addEventListener("keydown", (e) => {
    const btns = $$("#search-results button");
    const i = btns.indexOf(document.activeElement);
    if (e.key === "ArrowDown" && i < btns.length - 1) { e.preventDefault(); btns[i + 1].focus(); }
    if (e.key === "ArrowUp") { e.preventDefault(); if (i > 0) btns[i - 1].focus(); else byId("search-input").focus(); }
    if (e.key === "Escape") { closeResults(); byId("search-input").focus(); }
  });
  document.addEventListener("click", (e) => {
    if (!byId("search-form").contains(e.target)) closeResults();
  });

  for (const b of $$("[data-basemap]")) {
    b.addEventListener("click", () => {
      for (const x of $$("[data-basemap]")) {
        const on = x === b;
        x.classList.toggle("is-on", on);
        x.setAttribute("aria-pressed", String(on));
      }
      M.setBasemap(b.dataset.basemap);
    });
  }
  byId("help-btn").addEventListener("click", () => openDialog(byId("help-dialog")));
  for (const b of $$("[data-goto]")) b.addEventListener("click", () => stepper.go(Number(b.dataset.goto), { focus: true }));

  // step 1
  byId("geolocate-btn").addEventListener("click", onGeolocate);
  byId("demo-btn").addEventListener("click", loadDemo);

  // step 2
  for (const b of $$("#roof-method .seg-btn")) b.addEventListener("click", () => setMethod(b.dataset.method));
  byId("draw-roof-btn").addEventListener("click", () => startDraw("roof", "polygon"));
  byId("dims-btn").addEventListener("click", onDims);
  const rot = byId("dim-rot");
  const rotR = byId("dim-rot-range");
  rot.addEventListener("input", () => { rotR.value = rot.value; setRangeFill(rotR); });
  rotR.addEventListener("input", () => { rot.value = rotR.value; setRangeFill(rotR); });
  byId("zoom-roof-btn").addEventListener("click", () => state.roof && M.fitGeometry(state.roof.geometry, 20.3));
  byId("clear-roof-btn").addEventListener("click", clearRoof);
  bindSeg(byId("roof-type"), setRoofType);
  byId("pitch").addEventListener("input", (e) => { setText("#pitch-out", `${e.target.value}°`); markChanged(); });
  byId("face-az").addEventListener("input", (e) => {
    const v = parseFloat(e.target.value);
    if (Number.isFinite(v) && v >= 0 && v <= 360) setFaceAz(v, { fromInput: true });
  });
  for (const id of ["parapet", "setback", "clearance"]) byId(id).addEventListener("input", markChanged);
  const kindSel = byId("new-obs-kind");
  for (const [k, v] of Object.entries(KINDS)) kindSel.append(el("option", { value: k, text: v.label }));
  kindSel.value = "tank";
  byId("add-obs-rect").addEventListener("click", () => startDraw("obstacle", "rectangle", kindSel.value));
  byId("add-obs-poly").addEventListener("click", () => startDraw("obstacle", "polygon", kindSel.value));
  byId("map-hint-cancel").addEventListener("click", cancelDraw);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.mapReady && M.isDrawing()) {
      cancelDraw();
    }
  });

  // step 3
  byId("preset").addEventListener("change", onPresetChange);
  for (const id of ["pw", "pl", "pp"]) byId(id).addEventListener("input", () => { syncPresetFromFields(); markChanged(); });
  bindSeg(byId("orientation"), markChanged);
  byId("tilt").addEventListener("input", (e) => {
    state.tiltTouched = true;
    setText("#tilt-out", `${e.target.value}°`);
    markChanged();
  });
  byId("az-mode").addEventListener("change", () => {
    byId("az-manual-field").hidden = byId("az-mode").value !== "manual";
    markChanged();
  });
  byId("algorithm").addEventListener("change", () => {
    setText("#algo-help", ALGO_HELP[byId("algorithm").value]);
    markChanged();
  });
  setText("#algo-help", ALGO_HELP.auto);
  byId("max-shade").addEventListener("input", (e) => { setText("#max-shade-out", `${e.target.value}%`); markChanged(); });
  for (const id of ["az-deg", "target-kwp", "gap", "extra-gap"]) byId(id).addEventListener("input", markChanged);
  byId("layout-btn").addEventListener("click", onGenerateLayout);
  byId("shade-toggle").addEventListener("change", (e) => {
    M.setShadeVisible(e.target.checked);
    byId("legend-shade").hidden = !e.target.checked;
  });

  // step 4
  byId("losses").addEventListener("input", (e) => setText("#losses-out", `${e.target.value}%`));
  byId("estimate-btn").addEventListener("click", onEstimate);

  // step 5
  byId("currency").addEventListener("change", () => {
    applyCurrencyDefaults(cur());
    onFinanceInput();
  });
  for (const id of ["capex", "import-tariff", "export-tariff", "consumption", "selfcons", "escalation", "discount",
    "subsidy-custom", "state-subsidy", "state-cap", "om", "lifetime", "inverter-cost", "degradation"]) {
    byId(id).addEventListener("input", onFinanceInput);
  }
  for (const id of ["subsidy", "metering"]) byId(id).addEventListener("change", onFinanceInput);

  // step 6
  byId("open-report-btn").addEventListener("click", openReport);
  byId("download-json-btn").addEventListener("click", downloadJson);
  byId("share-btn").addEventListener("click", copyShare);
  byId("save-finance-btn").addEventListener("click", saveFinanceToReport);
  byId("new-site-btn").addEventListener("click", newSite);

  for (const r of $$('input[type="range"]')) {
    setRangeFill(r);
    r.addEventListener("input", () => setRangeFill(r));
  }
}

function applyConfig(cfg) {
  state.config = cfg;
  const sel = byId("preset");
  sel.replaceChildren();
  for (const p of cfg.panel_presets) sel.append(el("option", { value: p.id, text: p.label }));
  sel.append(el("option", { value: "custom", text: "Custom module…" }));
  sel.value = cfg.panel_presets[0].id;
  onPresetChange();
  const cs = byId("currency");
  cs.replaceChildren();
  for (const [code, c] of Object.entries(cfg.currencies)) cs.append(el("option", { value: code, text: `${code} (${c.symbol})` }));
  cs.value = cfg.currencies.INR ? "INR" : Object.keys(cfg.currencies)[0];
  applyCurrencyDefaults(cs.value);
}

const FALLBACK_CONFIG = {
  panel_presets: [{ id: "generic_550", label: "550 W mono (2278 × 1134 mm)", width_m: 1.134, length_m: 2.278, power_w: 550 }],
  currencies: {
    INR: { symbol: "₹", capex_per_kwp: 55000, import_tariff: 7.5, export_tariff: 3, inverter_cost_per_kwp: 6000, subsidy_scheme: "pm_surya_ghar", grid_emission_factor_kg_per_kwh: 0.71, annual_consumption_kwh: 4800, note: "" },
  },
};

async function boot() {
  initDialogs();
  setAccessCodePrompt(promptAccessCode);
  stepper = new Stepper(byId("stepper"), $$("[data-panel]"), onStepChange);
  stepper.refresh();
  sheet = initBottomSheet(byId("sidebar"), byId("sheet-handle"));
  buildCompass();
  setFaceAz(180);
  wireInputs();

  const configP = api.config().catch((err) => {
    errorToast(err, "Could not load settings");
    return FALLBACK_CONFIG;
  });

  let mapOk = true;
  try {
    await M.initMap(byId("map"), {
      handlers: {
        onBuildingClick,
        onRoofDrawn: (g) => {
          state.drawingRole = null;
          applyRoof(g, "drawn");
          refreshHint();
          if (sheet.isSheet) sheet.set("half");
        },
        onObstacleDrawn: (g, kind) => {
          state.drawingRole = null;
          addObstacle(g, kind);
          refreshHint();
          if (sheet.isSheet) sheet.set("half");
        },
        onRoofGeometry: (g) => {
          if (!state.roof) return;
          state.roof.geometry = geo.cleanPolygon(g);
          if (state.roof.source !== "drawn") state.roof.source = "drawn";
          renderRoof();
          markChanged();
        },
        onObstacleGeometry: (uid, g) => {
          const o = state.obstacles.find((x) => x.uid === uid);
          if (!o) return;
          o.geometry = geo.cleanPolygon(g);
          setText(`#obs-area-${uid}`, fmt.area(geo.areaM2(o.geometry)));
          markChanged();
        },
        onSelect,
      },
    });
    state.mapReady = true;
    const map = M.getMap();
    map.on("zoomend", refreshHint);
    window.addEventListener("resize", () => M.resize());
  } catch (err) {
    mapOk = false;
    console.error(err);
    toast(`The map could not start (${err.message}). Check your connection or try another browser.`, "error", { timeout: 15000 });
  } finally {
    byId("map-loading").classList.add("is-done");
  }

  applyConfig(await configP);
  refreshSteps();
  onStepChange(stepper.current);

  const params = new URLSearchParams(window.location.search);
  if (params.has("debug")) window.__solarscope = { state, map: M.getMap(), drawMode: M.getDrawMode }; // test hook only
  const sid = params.get("site");
  if (sid && mapOk) await restoreSite(sid);
  document.body.dataset.ready = "1";
}

boot();
