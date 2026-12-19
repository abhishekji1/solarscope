// Generic UI helpers: safe DOM building (no innerHTML with data), toasts, dialogs, stepper,
// button busy states and the mobile bottom sheet.

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/** el("div.card.kpi", {attrs}, children...) — text children become text nodes. */
export function el(tag, attrs = {}, ...children) {
  const [name, ...classes] = tag.split(".");
  const node = document.createElement(name || "div");
  if (classes.length) node.className = classes.join(" ");
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className += (node.className ? " " : "") + v;
    else if (k === "text") node.textContent = v;
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
    else if (k === "style" && typeof v === "object") Object.assign(node.style, v);
    else if (v === true) node.setAttribute(k, "");
    else node.setAttribute(k, String(v));
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

export function setText(target, text) {
  const node = typeof target === "string" ? $(target) : target;
  if (node) node.textContent = text;
}

export function show(node, visible = true) {
  const n = typeof node === "string" ? $(node) : node;
  if (n) n.hidden = !visible;
}

// ---------------------------------------------------------------- SVG icons (static markup)
const SVG_NS = "http://www.w3.org/2000/svg";
const ICONS = {
  check: "M5 12.5l4.5 4.5L19 7.5",
  alert: "M12 8v5m0 3.5v.5M10.3 3.9L2.4 18a2 2 0 001.7 3h15.8a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z",
  info: "M12 16v-4m0-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z",
  close: "M6 6l12 12M18 6L6 18",
  trash: "M4 7h16M10 11v6m4-6v6M6 7l1 13h10l1-13M9 7V4h6v3",
};
export function icon(name, size = 18) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  const p = document.createElementNS(SVG_NS, "path");
  p.setAttribute("d", ICONS[name] || ICONS.info);
  svg.append(p);
  return svg;
}

// ---------------------------------------------------------------- toasts
export function toast(message, type = "info", { timeout } = {}) {
  const region = $("#toasts");
  const t = el(
    "div.toast",
    { class: `toast-${type}`, role: type === "error" ? "alert" : "status" },
    el("span.toast-icon", {}, icon(type === "error" ? "alert" : type === "success" ? "check" : "info")),
    el("span.toast-msg", { text: message }),
  );
  const close = el("button.toast-close", { type: "button", "aria-label": "Dismiss notification" }, icon("close", 16));
  t.append(close);
  const remove = () => {
    t.classList.add("leaving");
    setTimeout(() => t.remove(), 200);
  };
  close.addEventListener("click", remove);
  region.append(t);
  while (region.children.length > 4) region.firstElementChild.remove();
  setTimeout(remove, timeout ?? (type === "error" ? 9000 : 4500));
  return t;
}

export function errorToast(err, prefix = "") {
  if (err && err.aborted) return;
  const msg = (err && err.message) || String(err);
  toast(prefix ? `${prefix}: ${msg}` : msg, "error");
}

// ---------------------------------------------------------------- busy buttons
export async function withBusy(button, fn, busyLabel) {
  if (!button) return fn();
  if (button.dataset.busy === "1") return undefined;
  const label = button.querySelector(".btn-label");
  const original = label ? label.textContent : null;
  button.dataset.busy = "1";
  button.classList.add("is-busy");
  button.setAttribute("aria-busy", "true");
  button.disabled = true;
  if (label && busyLabel) label.textContent = busyLabel;
  try {
    return await fn();
  } finally {
    button.dataset.busy = "";
    button.classList.remove("is-busy");
    button.removeAttribute("aria-busy");
    button.disabled = false;
    if (label && original !== null) label.textContent = original;
  }
}

// ---------------------------------------------------------------- dialogs
export function openDialog(dialog) {
  if (!dialog.open) dialog.showModal();
}

export function initDialogs() {
  for (const d of $$("dialog")) {
    d.addEventListener("click", (e) => {
      if (e.target === d) d.close(); // backdrop click
    });
    for (const b of $$("[data-close]", d)) b.addEventListener("click", () => d.close());
  }
}

/** Ask for an access code (only used when the deployment sets APP_ACCESS_CODE). */
export function promptAccessCode() {
  const d = $("#access-dialog");
  const input = $("#access-code", d);
  input.value = "";
  return new Promise((resolve) => {
    const onClose = () => {
      d.removeEventListener("close", onClose);
      resolve(d.returnValue === "ok" && input.value.trim() ? input.value.trim() : null);
    };
    d.addEventListener("close", onClose);
    d.showModal();
    input.focus();
  });
}

// ---------------------------------------------------------------- stepper
export class Stepper {
  constructor(nav, panels, onChange) {
    this.nav = nav;
    this.panels = panels;
    this.onChange = onChange;
    this.current = 1;
    this.enabled = new Set([1, 2]);
    this.buttons = $$("[data-step]", nav);
    for (const b of this.buttons) {
      b.addEventListener("click", () => this.go(Number(b.dataset.step)));
    }
    nav.addEventListener("keydown", (e) => {
      if (!["ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
      const enabled = this.buttons.filter((b) => !b.disabled);
      const i = enabled.indexOf(document.activeElement);
      if (i < 0) return;
      e.preventDefault();
      let j = i;
      if (e.key === "ArrowDown" || e.key === "ArrowRight") j = Math.min(enabled.length - 1, i + 1);
      if (e.key === "ArrowUp" || e.key === "ArrowLeft") j = Math.max(0, i - 1);
      if (e.key === "Home") j = 0;
      if (e.key === "End") j = enabled.length - 1;
      enabled[j].focus();
    });
  }

  setEnabled(step, on) {
    if (on) this.enabled.add(step);
    else this.enabled.delete(step);
    this.refresh();
  }

  setBadge(step, text, kind = "warn") {
    const b = this.buttons.find((x) => Number(x.dataset.step) === step);
    if (!b) return;
    const badge = $(".step-badge", b);
    badge.textContent = text || "";
    badge.hidden = !text;
    badge.className = `step-badge badge-${kind}`;
  }

  setDone(step, done) {
    const b = this.buttons.find((x) => Number(x.dataset.step) === step);
    if (b) b.classList.toggle("is-done", !!done);
  }

  refresh() {
    for (const b of this.buttons) {
      const s = Number(b.dataset.step);
      b.disabled = !this.enabled.has(s);
      b.setAttribute("aria-disabled", String(!this.enabled.has(s)));
      const active = s === this.current;
      b.classList.toggle("is-active", active);
      if (active) b.setAttribute("aria-current", "step");
      else b.removeAttribute("aria-current");
    }
    for (const p of this.panels) p.hidden = Number(p.dataset.panel) !== this.current;
  }

  go(step, { focus = false } = {}) {
    if (!this.enabled.has(step)) return false;
    const prev = this.current;
    this.current = step;
    this.refresh();
    const panel = this.panels.find((p) => Number(p.dataset.panel) === step);
    const scroller = $("#sidebar-scroll");
    if (scroller) scroller.scrollTop = 0;
    if (focus && panel) {
      const h = $("h2", panel);
      if (h) {
        h.setAttribute("tabindex", "-1");
        h.focus({ preventScroll: true });
      }
    }
    if (this.onChange) this.onChange(step, prev);
    return true;
  }
}

// ---------------------------------------------------------------- bottom sheet (narrow screens)
export function initBottomSheet(sheet, handle) {
  const mq = window.matchMedia("(max-width: 899px)");
  const SNAP = { peek: 0.22, half: 0.55, full: 0.9 };
  let state = "half";
  const apply = () => {
    if (!mq.matches) {
      sheet.style.removeProperty("--sheet-h");
      document.documentElement.style.removeProperty("--sheet-h");
      sheet.dataset.sheet = "";
      return;
    }
    sheet.dataset.sheet = state;
    const px = `${Math.round(window.innerHeight * SNAP[state])}px`;
    sheet.style.setProperty("--sheet-h", px);
    document.documentElement.style.setProperty("--sheet-h", px);
    handle.setAttribute("aria-expanded", String(state !== "peek"));
  };
  let startY = 0, startH = 0, dragging = false, moved = false;
  handle.addEventListener("pointerdown", (e) => {
    if (!mq.matches) return;
    dragging = true;
    moved = false;
    startY = e.clientY;
    startH = sheet.getBoundingClientRect().height;
    handle.setPointerCapture(e.pointerId);
    sheet.classList.add("is-dragging");
  });
  handle.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const dy = startY - e.clientY;
    if (Math.abs(dy) > 4) moved = true;
    const h = Math.max(window.innerHeight * 0.12, Math.min(window.innerHeight * 0.94, startH + dy));
    sheet.style.setProperty("--sheet-h", `${h}px`);
    document.documentElement.style.setProperty("--sheet-h", `${h}px`);
  });
  const end = (e) => {
    if (!dragging) return;
    dragging = false;
    sheet.classList.remove("is-dragging");
    if (!moved) {
      state = state === "peek" ? "half" : state === "half" ? "full" : "peek";
    } else {
      const frac = sheet.getBoundingClientRect().height / window.innerHeight;
      state = Object.entries(SNAP).reduce((best, [k, v]) =>
        Math.abs(v - frac) < Math.abs(SNAP[best] - frac) ? k : best, "half");
    }
    apply();
    if (e && handle.hasPointerCapture(e.pointerId)) handle.releasePointerCapture(e.pointerId);
  };
  handle.addEventListener("pointerup", end);
  handle.addEventListener("pointercancel", end);
  handle.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      state = state === "peek" ? "half" : state === "half" ? "full" : "peek";
      apply();
    }
  });
  mq.addEventListener("change", apply);
  window.addEventListener("resize", apply);
  apply();
  return {
    set(s) {
      state = s;
      apply();
    },
    get state() {
      return state;
    },
    get isSheet() {
      return mq.matches;
    },
  };
}

export function debounce(fn, wait = 250) {
  let t = null;
  const d = (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), wait);
  };
  d.cancel = () => clearTimeout(t);
  return d;
}

/** Read a number from an input; returns fallback when empty/invalid. */
export function numVal(input, fallback = 0) {
  const v = parseFloat(input.value);
  return Number.isFinite(v) ? v : fallback;
}
