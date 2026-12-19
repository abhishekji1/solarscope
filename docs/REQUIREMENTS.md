# Requirements traceability

Source: `Blueprint/SolarScope_Blueprint.docx` (sections 1–7). Status as of 2026-12-19.
Legend: **done** = implemented and tested · **partial** = implemented with a documented simplification ·
**deferred** = blocked by the blueprint's own go/no-go (imagery/DSM) · **changed** = alternative chosen, with reason.

| # | Blueprint requirement | Status | Where / evidence |
|---|---|---|---|
| 1.1 | Address or map selection → building polygon | done | `osm.geocode` (Nominatim), click-to-select on OSM vector tiles, `/api/buildings` (Overpass, 3 mirrors) |
| 1.2 | Roof/obstacle analysis → usable area | done | `layout.usable_area`: mitred setback, buffered obstacles, keep-outs; parapet ring |
| 1.3 | Panel layout | done | `layout.optimise_layout`: grid / offset / row-shift / OR-Tools CP-SAT |
| 1.4 | Energy model | done | `energy.simulate`: pvlib Perez + Faiman + PVWatts, PVGIS TMY weather |
| 1.5 | Financial scenarios | done | `finance.evaluate`, `finance.sensitivity`; live sliders via `/api/finance` |
| 1.6 | Manual roof measurements and obstacles where imagery is unavailable | done | draw / edit polygon, length × width × rotation (`/api/rectangle`), obstacle list with heights |
| 1.7 | Preliminary estimates, not certification | done | disclaimer in UI, report and API docs |
| 2 | Google Open Buildings footprints | changed | OSM footprints first (global, ODbL, live API). Open Buildings / Overture are bulk GeoParquet (no point query); Overture PMTiles are "inspection only". Listed as future source in `docs/ASSUMPTIONS.md` |
| 2 | NASA POWER, PVGIS weather | done | PVGIS TMY primary, NASA POWER fallback, offline clear-sky last resort |
| 2 | Google Solar API as optional reference | deferred | needs key, billing and terms review; PVGIS PVcalc used as the independent reference instead |
| 3 | Roof segmentation (U-Net/SegFormer), obstacle detection (YOLO-seg) | deferred | blueprint go/no-go: needs licensed high-res imagery + labels. Plan in `training/README.md` |
| 3 | Geometry: Shapely clipping, setbacks, access corridors | done | setbacks + clearances + user keep-out zones (corridors drawn as keep-outs) |
| 3 | Shading: solar position + DSM ray casting if height data exists | partial | no DSM available: exact extruded-prism shadows from user-entered obstacle heights at 12 × 24 sun positions/yr; terrain horizon via PVGIS `usehorizon` |
| 3 | Layout: rectangle packing baseline; OR-Tools optimisation | done | baselines + CP-SAT lattice model with at-most-one cell constraints (proven optimal on the lattice) |
| 3 | Energy: pvlib physical model; XGBoost residual only with measured generation | done / deferred | physical model done; no metered data → no residual model (as the blueprint requires) |
| 3 | Usable area from union of exclusions; non-overlapping rectangles; orientation & access | done | tests `test_layouts_are_feasible`, benchmark feasibility 100 % |
| 3 | Irradiance, tilt, azimuth, temperature, inverter, losses | done | `SystemSpec` |
| 3 | Finance: self-consumption, export tariffs, capex, maintenance, subsidies, degradation; expose all assumptions | done | `FinanceInputs`; every field editable and printed in the report |
| 4 | Segmentation IoU/Dice/AP | deferred | no model trained |
| 4 | Geometry: area MAE vs measured dimensions | partial | projection round-trip tested to 0.1 %; no surveyed ground truth available |
| 4 | Layout: feasibility, utilisation, energy objective, runtime | done | `evaluation/benchmark.py`, `docs/EVALUATION.md` |
| 4 | Energy MAE/RMSE vs meter data | partial | no meter data; model-to-model comparison vs PVGIS PVcalc across 10 cities (annual + monthly MAE/RMSE) |
| 4 | Compare simple usable-area factor vs obstacle-aware layout; greedy vs optimisation | done | `docs/EVALUATION.md` |
| 4 | Sensitivity to tilt, shading, tariffs, weather | done | tornado (yield, tariffs, capex, discount rate), P50/P75/P90 |
| 4 | Do not present uncertain roof dimensions as surveyed | done | geometry source recorded; uncertainty grows for footprint-derived roofs; report wording |
| 6 | Frontend: editable roof polygon, panel layout, monthly chart, tariff & cost sliders, payback, report | done | `frontend/` |
| 6 | PostGIS, MapLibre, FastAPI, S3 | changed | MapLibre + FastAPI done; SQLite (same logical schema) instead of PostGIS and no S3 because no model weights/uploads exist yet — keeps the deployment free. Swappable `SiteStore` |
| 7 | API: POST /sites, /sites/{id}/layout, /sites/{id}/estimate, GET /sites/{id}/report | done | under `/api/…`, see `docs/API.md` |
| 7 | Store roof geometry, exclusions, panel specs, irradiance source, tariff assumptions | done | site record JSON |
| 7 | Repo layout frontend/ backend/ training/ tests/ docs/ deployment/ | done | this repository |
| 7 | Kaggle notebooks for training | deferred | no training in scope after go/no-go |
| 7 | AWS: IAM, private S3, EC2, Nginx TLS, secrets, backups, upload limits | changed | hosted on a free Hugging Face Space (HTTPS by HF). Dockerfile provided for EC2/any host. Upload/body limits, rate limits, outbound budget implemented |
| 7 | CI/CD: lint, unit tests, API integration tests, model smoke test, deploy, health check, rollback | done | `.github/workflows/ci.yml`; rollback = redeploy previous commit (Space git history) |
| 7 | Acceptance: reproducible evaluation, usable demo, documented limitations, measured latency, error handling, model card, dataset licence record | done | `docs/EVALUATION.md`, live Space, `docs/MODEL_CARD.md`, `docs/ASSUMPTIONS.md` |
| Go/no-go | Proceed with footprint-based estimates; defer automated obstacles and shading until imagery/elevation available | followed | user-assisted obstacles + analytic shading shipped |
