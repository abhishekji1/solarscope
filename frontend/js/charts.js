// Chart.js 4 (UMD global `Chart`) wrappers for the energy and finance views.
import * as fmt from "./format.js";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const C = {
  amber: "#f59e0b",
  amberSoft: "rgba(245, 158, 11, 0.85)",
  navy: "#0f172a",
  slate: "#64748b",
  grid: "rgba(148, 163, 184, 0.22)",
  blue: "#2563eb",
  green: "#16a34a",
  red: "#dc2626",
  teal: "#0d9488",
};
const charts = {};

function ready() {
  const Chart = window.Chart;
  if (!Chart) return null;
  if (!ready.done) {
    Chart.defaults.font.family =
      'Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif';
    Chart.defaults.font.size = 11;
    Chart.defaults.color = "#475569";
    Chart.defaults.maintainAspectRatio = false;
    Chart.defaults.plugins.legend.labels.boxWidth = 10;
    Chart.defaults.plugins.legend.labels.boxHeight = 10;
    Chart.defaults.plugins.tooltip.backgroundColor = "rgba(15, 23, 42, 0.92)";
    Chart.defaults.plugins.tooltip.padding = 8;
    Chart.defaults.plugins.tooltip.cornerRadius = 8;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) Chart.defaults.animation = false;
    else Chart.defaults.animation.duration = 450;
    ready.done = true;
  }
  return Chart;
}

function mount(key, canvas, config) {
  const Chart = ready();
  if (!Chart || !canvas) return null;
  if (charts[key]) {
    charts[key].destroy();
    delete charts[key];
  }
  charts[key] = new Chart(canvas, config);
  return charts[key];
}

export function destroyAll() {
  for (const k of Object.keys(charts)) {
    charts[k].destroy();
    delete charts[k];
  }
}

const kwhTick = (v) => fmt.num(v);

export function monthlyChart(canvas, energy, crosscheck) {
  const datasets = [
    {
      type: "bar",
      label: "SolarScope (P50)",
      data: energy.monthly_kwh,
      backgroundColor: C.amberSoft,
      hoverBackgroundColor: C.amber,
      borderRadius: 4,
      order: 2,
    },
  ];
  if (crosscheck && Array.isArray(crosscheck.monthly_kwh)) {
    datasets.push({
      type: "line",
      label: "PVGIS cross-check",
      data: crosscheck.monthly_kwh,
      borderColor: C.navy,
      backgroundColor: "#ffffff",
      pointBorderColor: C.navy,
      pointBorderWidth: 2,
      pointRadius: 3.5,
      pointHoverRadius: 5,
      borderWidth: 1.5,
      borderDash: [4, 3],
      tension: 0.3,
      order: 1,
    });
  }
  return mount("monthly", canvas, {
    data: { labels: MONTHS, datasets },
    options: {
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { position: "bottom" },
        tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmt.kwh(c.parsed.y)}` } },
      },
      scales: {
        x: { grid: { display: false } },
        y: { beginAtZero: true, grid: { color: C.grid }, ticks: { callback: kwhTick }, title: { display: true, text: "kWh" } },
      },
    },
  });
}

export function hourlyChart(canvas, profile) {
  const labels = profile.map((_, h) => `${String(h).padStart(2, "0")}:00`);
  return mount("hourly", canvas, {
    type: "line",
    data: {
      labels,
      datasets: [
        {
          label: "Average AC output",
          data: profile,
          borderColor: C.amber,
          borderWidth: 2,
          pointRadius: 0,
          pointHoverRadius: 4,
          fill: true,
          backgroundColor: (ctx) => {
            const { chart } = ctx;
            const { ctx: g, chartArea } = chart;
            if (!chartArea) return "rgba(245,158,11,0.2)";
            const grad = g.createLinearGradient(0, chartArea.top, 0, chartArea.bottom);
            grad.addColorStop(0, "rgba(245, 158, 11, 0.38)");
            grad.addColorStop(1, "rgba(245, 158, 11, 0.02)");
            return grad;
          },
          tension: 0.35,
        },
      ],
    },
    options: {
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: { callbacks: { label: (c) => `${fmt.num(c.parsed.y, 2)} kW` } },
      },
      scales: {
        x: { grid: { display: false }, ticks: { maxTicksLimit: 8 } },
        y: { beginAtZero: true, grid: { color: C.grid }, title: { display: true, text: "kW" } },
      },
    },
  });
}

// vertical marker line at the payback year (tiny inline plugin, no annotation dependency)
const paybackMarker = {
  id: "paybackMarker",
  afterDatasetsDraw(chart, _args, opts) {
    const x = opts && opts.year;
    if (!Number.isFinite(x)) return;
    const { ctx, chartArea, scales } = chart;
    const px = scales.x.getPixelForValue(x);
    if (px < chartArea.left || px > chartArea.right) return;
    ctx.save();
    ctx.strokeStyle = C.green;
    ctx.setLineDash([4, 4]);
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(px, chartArea.top);
    ctx.lineTo(px, chartArea.bottom);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = C.green;
    ctx.font = "600 11px Inter, system-ui, sans-serif";
    const label = `Payback ${fmt.num(x, 1)} yr`;
    const w = ctx.measureText(label).width;
    const lx = px + 6 + w > chartArea.right ? px - 6 - w : px + 6;
    ctx.fillText(label, lx, chartArea.top + 12);
    ctx.restore();
  },
};

export function cashflowChart(canvas, finance) {
  const pts = [{ x: 0, y: -finance.net_capex }].concat(finance.years.map((y) => ({ x: y.year, y: y.cumulative })));
  return mount("cashflow", canvas, {
    type: "line",
    data: {
      datasets: [
        {
          label: "Cumulative cash flow",
          data: pts,
          borderColor: C.blue,
          borderWidth: 2,
          pointRadius: 0,
          pointHoverRadius: 4,
          tension: 0.15,
          fill: { target: { value: 0 }, above: "rgba(22, 163, 74, 0.14)", below: "rgba(220, 38, 38, 0.10)" },
        },
      ],
    },
    plugins: [paybackMarker],
    options: {
      interaction: { mode: "nearest", axis: "x", intersect: false },
      plugins: {
        legend: { display: false },
        paybackMarker: { year: finance.simple_payback_years },
        tooltip: {
          callbacks: {
            title: (items) => `Year ${items[0].parsed.x}`,
            label: (c) => `Cumulative: ${fmt.money(c.parsed.y, { compact: true })}`,
          },
        },
      },
      scales: {
        x: { type: "linear", min: 0, max: finance.years.length, grid: { display: false }, ticks: { stepSize: 5 }, title: { display: true, text: "Year" } },
        y: {
          grid: { color: (ctx) => (ctx.tick && ctx.tick.value === 0 ? "#0f172a" : C.grid), lineWidth: (ctx) => (ctx.tick && ctx.tick.value === 0 ? 1.4 : 1) },
          ticks: { callback: (v) => fmt.money(v, { compact: true }) },
        },
      },
    },
  });
}

export function tornadoChart(canvas, sensitivity) {
  if (!Array.isArray(sensitivity) || !sensitivity.length) return null;
  const rows = [...sensitivity].sort(
    (a, b) => Math.abs(b.npv_high - b.npv_low) - Math.abs(a.npv_high - a.npv_low),
  );
  const base = rows[0].npv_base;
  const labels = rows.map((r) => `${r.parameter} ±${Math.round(r.change * 100)}%`);
  return mount("tornado", canvas, {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Input lowered",
          data: rows.map((r) => [base, r.npv_low]),
          backgroundColor: "rgba(220, 38, 38, 0.75)",
          borderRadius: 3,
          barPercentage: 0.9,
          categoryPercentage: 0.75,
        },
        {
          label: "Input raised",
          data: rows.map((r) => [base, r.npv_high]),
          backgroundColor: "rgba(37, 99, 235, 0.78)",
          borderRadius: 3,
          barPercentage: 0.9,
          categoryPercentage: 0.75,
        },
      ],
    },
    options: {
      indexAxis: "y",
      plugins: {
        legend: { position: "bottom" },
        tooltip: {
          callbacks: {
            label: (c) => {
              const v = c.raw[1];
              return `${c.dataset.label}: NPV ${fmt.money(v, { compact: true })} (${v >= base ? "+" : ""}${fmt.money(v - base, { compact: true })})`;
            },
          },
        },
      },
      scales: {
        x: {
          stacked: false,
          grid: { color: (ctx) => (ctx.tick && Math.abs(ctx.tick.value - base) < 1e-6 ? "#0f172a" : C.grid) },
          ticks: { callback: (v) => fmt.money(v, { compact: true }), maxTicksLimit: 6 },
          title: { display: true, text: "Net present value" },
        },
        y: { stacked: true, grid: { display: false } },
      },
    },
  });
}
