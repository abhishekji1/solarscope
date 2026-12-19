// Fetch wrapper for the SolarScope API: relative URLs (works behind the HF Spaces proxy),
// timeouts, readable error messages and optional access-code support.

const BASE = "./api";
const CODE_KEY = "solarscope.accessCode";

export class ApiError extends Error {
  constructor(message, status = 0, aborted = false) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.aborted = aborted;
  }
}

let accessCodePrompt = null; // async () => string|null, set by the UI
export function setAccessCodePrompt(fn) {
  accessCodePrompt = fn;
}

function formatDetail(detail) {
  if (detail == null) return "";
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d) => {
        if (typeof d === "string") return d;
        const loc = Array.isArray(d.loc) ? d.loc.filter((p) => p !== "body").join(" → ") : "";
        return loc ? `${loc}: ${d.msg || "invalid value"}` : d.msg || JSON.stringify(d);
      })
      .slice(0, 4)
      .join("; ");
  }
  if (typeof detail === "object") return detail.msg || JSON.stringify(detail);
  return String(detail);
}

const STATUS_TEXT = {
  400: "Bad request",
  401: "Access code required",
  404: "Not found",
  409: "Not ready yet",
  413: "Request too large",
  422: "Invalid input",
  429: "Too many requests — please slow down",
  500: "Server error",
  502: "An upstream data service is unavailable",
  503: "Server busy — please retry in a moment",
  504: "Upstream service timed out",
};

async function request(path, { method = "GET", body, timeout = 20000, signal, query, retried = false } = {}) {
  let url = `${BASE}${path}`;
  if (query) {
    const qs = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
    url += `?${qs}`;
  }
  const ctrl = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    ctrl.abort();
  }, timeout);
  const onAbort = () => ctrl.abort();
  if (signal) {
    if (signal.aborted) ctrl.abort();
    else signal.addEventListener("abort", onAbort, { once: true });
  }
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const code = sessionStorage.getItem(CODE_KEY);
  if (code) headers["X-Access-Code"] = code;

  let res;
  try {
    res = await fetch(url, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: ctrl.signal,
    });
  } catch (err) {
    if (ctrl.signal.aborted) {
      if (timedOut) throw new ApiError("The server took too long to respond. Please try again.", 0);
      throw new ApiError("Request cancelled", 0, true);
    }
    throw new ApiError("Network error — check your connection and try again.", 0);
  } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener("abort", onAbort);
  }

  let data = null;
  const text = await res.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }
  if (!res.ok) {
    if (res.status === 401 && !retried && accessCodePrompt) {
      const entered = await accessCodePrompt();
      if (entered) {
        sessionStorage.setItem(CODE_KEY, entered);
        return request(path, { method, body, timeout, signal, query, retried: true });
      }
    }
    const msg = formatDetail(data && data.detail) || STATUS_TEXT[res.status] || `Request failed (HTTP ${res.status})`;
    throw new ApiError(msg, res.status);
  }
  return data;
}

export const api = {
  config: () => request("/config"),
  geocode: (q) => request("/geocode", { query: { q }, timeout: 20000 }),
  buildings: (lat, lon, radius = 60) => request("/buildings", { query: { lat, lon, radius }, timeout: 80000 }),
  rectangle: (lat, lon, length_m, width_m, rotation_deg) =>
    request("/rectangle", { query: { lat, lon, length_m, width_m, rotation_deg } }),
  createSite: (body) => request("/sites", { method: "POST", body }),
  getSite: (id) => request(`/sites/${encodeURIComponent(id)}`),
  layout: (id, body) => request(`/sites/${encodeURIComponent(id)}/layout`, { method: "POST", body, timeout: 90000 }),
  estimate: (id, body) =>
    request(`/sites/${encodeURIComponent(id)}/estimate`, { method: "POST", body, timeout: 120000 }),
  finance: (body, signal) => request("/finance", { method: "POST", body, signal, timeout: 15000 }),
  reportJson: (id) => request(`/sites/${encodeURIComponent(id)}/report`, { query: { format: "json" } }),
  reportUrl: (id) => `${BASE}/sites/${encodeURIComponent(id)}/report`,
};
