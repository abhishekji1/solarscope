// Number / currency formatting helpers (Intl based). INR uses Indian digit grouping (en-IN).

const LOCALES = { INR: "en-IN", USD: "en-US", EUR: "en-IE" };
let currency = "INR";
let symbol = "₹";

export function setCurrency(code, sym) {
  currency = code || "INR";
  symbol = sym || symbol;
}

export function getLocale() {
  return LOCALES[currency] || "en-US";
}

const cache = new Map();
function nf(opts) {
  const key = getLocale() + JSON.stringify(opts);
  let f = cache.get(key);
  if (!f) {
    f = new Intl.NumberFormat(getLocale(), opts);
    cache.set(key, f);
  }
  return f;
}

const isNum = (v) => typeof v === "number" && Number.isFinite(v);

export function num(v, digits = 0) {
  if (!isNum(v)) return "—";
  return nf({ maximumFractionDigits: digits, minimumFractionDigits: digits }).format(v);
}

export function numAuto(v) {
  if (!isNum(v)) return "—";
  const a = Math.abs(v);
  return num(v, a >= 100 ? 0 : a >= 10 ? 1 : 2);
}

export function money(v, { compact = false, digits } = {}) {
  if (!isNum(v)) return "—";
  const a = Math.abs(v);
  const opts = { style: "currency", currency };
  if (compact && a >= 100000) {
    opts.notation = "compact";
    opts.maximumFractionDigits = 2;
  } else {
    const d = digits ?? (a < 100 && !compact ? 2 : 0);
    opts.maximumFractionDigits = d;
    opts.minimumFractionDigits = d;
  }
  try {
    return nf(opts).format(v);
  } catch {
    return `${symbol}${num(v)}`;
  }
}

/** Tariff-style money: always two decimals ("₹7.50/kWh"). */
export function rate(v, unit = "kWh") {
  if (!isNum(v)) return "—";
  return `${money(v, { digits: 2 })}/${unit}`;
}

export function kwh(v) {
  if (!isNum(v)) return "—";
  if (Math.abs(v) >= 1e6) return `${num(v / 1e6, 2)} GWh`;
  if (Math.abs(v) >= 1e5) return `${num(v / 1000, 1)} MWh`;
  return `${num(v)} kWh`;
}

export function pct(v, digits = 1) {
  if (!isNum(v)) return "—";
  return `${num(v, digits)}%`;
}

/** fraction (0.11) -> "11.0%" */
export function frac(v, digits = 1) {
  if (!isNum(v)) return "—";
  return pct(v * 100, digits);
}

export function years(v) {
  if (!isNum(v)) return "not reached";
  return `${num(v, 1)} yrs`;
}

export function area(v) {
  if (!isNum(v)) return "—";
  return `${num(v, v < 100 ? 1 : 0)} m²`;
}

export function deg(v) {
  if (!isNum(v)) return "—";
  return `${num(v, 0)}°`;
}

const DIRS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
export function compass(az) {
  if (!isNum(az)) return "";
  return DIRS[Math.round((((az % 360) + 360) % 360) / 45) % 8];
}

export function ms(v) {
  if (!isNum(v)) return "—";
  return v >= 1000 ? `${num(v / 1000, 1)} s` : `${num(v, 0)} ms`;
}
