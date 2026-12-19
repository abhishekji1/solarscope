# ☀️ SolarScope: rooftop solar layout, energy and payback

**Live demo:** https://abhi-shek-k-k-solarscope.hf.space · **Docs:** [methodology](docs/METHODOLOGY.md) · [evaluation](docs/EVALUATION.md) · [API](docs/API.md)

SolarScope estimates what a rooftop can do with solar. Find a building on the map, trace or confirm its
roof, mark the water tanks, stair rooms and other obstacles, and SolarScope will:

- **optimise the panel layout** with OR-Tools CP-SAT, respecting setbacks, clearances and inter-row spacing;
- **cast the shadows** your obstacles and parapet throw over a whole year;
- **simulate energy** with pvlib on PVGIS weather, giving P50/P90 and a PVGIS cross-check;
- **work out the money**: subsidy (PM Surya Ghar by default), net metering, payback, NPV, IRR, LCOE and CO₂, with live sliders;
- **produce a printable report**, with every assumption shown.

![SolarScope layout view](docs/img/layout.png)

| Energy | Finance | Mobile |
|---|---|---|
| ![energy](docs/img/energy.png) | ![finance](docs/img/finance.png) | ![mobile](docs/img/mobile.png) |

> **Preliminary estimates only.** This is not a structural, electrical or shading survey. Roof
> geometry from maps is not surveyed, and obstacle heights are what you enter.

## Why it is more than an area calculator

The quick estimate most tools give is usable area × a packing factor ÷ panel area. On 40 benchmark
roofs that shortcut **overstated panel counts by 43–61 % on average**, and by up to 3× on small or
irregular roofs. SolarScope places real, non-overlapping modules instead, with rack rows spaced so they
don't shade each other:

| Method (40 seeded roofs, 12° racks) | Modules vs naive grid | Utilisation | Median runtime |
|---|---|---|---|
| Naive anchored grid | baseline | 30 % | 0.03 s |
| Grid offset search | +26 % | 41 % | 0.05 s |
| Row-shift heuristic | +38 % | 46 % | 0.06 s |
| **CP-SAT optimiser (inside the default "auto" mode)** | **+40 %** | **46 %** | 0.35 s |

CP-SAT never does worse than the heuristic, and it proves its layout optimal on the candidate lattice in
about 98 % of solves. The energy model, using the Huld DC model, agrees with PVGIS PVcalc to within
**1.1 % mean absolute annual difference** across nine climates, from Berlin to Nairobi. A linear PVWatts
DC model ran about 5 % high. Full results and caveats are in [docs/EVALUATION.md](docs/EVALUATION.md).

## How it works

```
address / map click ──► OSM footprint (vector tiles · Overpass) ──► editable roof polygon
                                                                       │ + obstacles with heights
        usable area = roof − setback − buffered obstacles − keep-outs ◄┘
                    │
                    ▼
   layout optimiser: grid · offset · row-shift · CP-SAT (lattice, at-most-one per cell)
                    │      rows spaced for no self-shading on the winter solstice, 09–15 h
                    ▼
   annual shading per module: exact extruded-prism shadows at ~150 sun positions (hourly, 21st of each month)
                    │
                    ▼
   pvlib: PVGIS TMY → Perez POA → Faiman temperature → Huld DC → PVWatts AC − losses − shading
                    │      + PVGIS PVcalc cross-check, P50/P75/P90
                    ▼
   finance: subsidy, net metering or net billing, escalation, O&M, degradation → payback, NPV, IRR, LCOE
```

The details, formulas and simplifications are in [docs/METHODOLOGY.md](docs/METHODOLOGY.md).

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cd backend && uvicorn solarscope.main:app --reload       # http://127.0.0.1:8000  (API docs at /docs)
```

To run the tests and the benchmark, go back to the repository root (`cd ..`) first:

```bash
pytest -q                                   # offline tests (weather falls back to a clear-sky model)
pytest -q -m live                           # tests that call PVGIS, NASA POWER and OSM
python evaluation/benchmark.py --roofs 40 --seed 7 --energy
```

Docker (any host, including AWS EC2):

```bash
docker build -t solarscope . && docker run -p 8000:8000 -v solarscope-data:/data solarscope
```

## Project layout

```
backend/solarscope/   geometry, layout optimiser, shading, energy, finance, OSM, API, report
frontend/             single-page app (MapLibre GL, Terra Draw, Chart.js), no build step
app.py                Hugging Face Space entry (Gradio Server mode, same API and frontend)
tests/                unit, API and integration tests (offline by default)
evaluation/           reproducible layout and energy benchmarks, plus results
training/             deferred roof and obstacle segmentation plan (blueprint go/no-go)
deployment/           HF Space deploy script and Space README
docs/                 methodology, evaluation, API, assumptions and licences, model card, requirements
```

## Deployment

- **Hugging Face Space:** Gradio SDK on free ZeroGPU hardware. `gr.Server` is a FastAPI app, so the Space
  serves exactly the same API and frontend as the local server. Every push to `main` goes through CI:
  lint, tests, a benchmark smoke test, a container smoke test, then deploys to the Space. The workflow then
  checks that `/api/health` reports the pushed commit and runs a real estimate against the live URL.
- **Docker / EC2:** use the `Dockerfile`. Mount `/data` to keep saved sites.

## Data and attribution

- Map data © OpenStreetMap contributors (ODbL), via Overpass, Nominatim and OpenFreeMap.
- Imagery © Esri, Maxar, Earthstar Geographics.
- Weather: PVGIS © European Union, and the NASA POWER Project.

The licence record is in [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md).

## Roadmap

These are deferred under the blueprint's go/no-go decision:
- automated roof and obstacle segmentation, which needs licensed ≤ 0.3 m imagery and labels (see
  [training/README.md](training/README.md));
- DSM-based shading;
- a hybrid energy model calibrated on meter data;
- PostGIS storage.

## License

MIT
