# Project ledger (tier L)

| ID | Task | Owner | Depends | Status | Evidence |
|---|---|---|---|---|---|
| T1 | Blueprint intake → docs/REQUIREMENTS.md | chief of staff | – | complete | docs/REQUIREMENTS.md |
| T2 | Hosting probe (HF free tiers) | chief of staff | – | complete | cpu-basic → 402; Gradio SDK + ZeroGPU + gr.Server serves custom FastAPI/SPA (probe 2026-12-19); ZeroGPU needs one @spaces.GPU fn |
| T3 | Geometry, usable area, shading | backend | T1 | complete | tests/test_geometry_layout.py |
| T4 | Layout optimiser (grid/offset/row-shift/CP-SAT) | backend | T3 | complete | benchmark 80/80 feasible |
| T5 | Energy model + weather tiers + PVGIS cross-check | backend | T1 | complete | 10-city mean abs diff 1.3 % vs PVGIS |
| T6 | Finance + sensitivity | backend | – | complete | tests/test_energy_finance.py |
| T7 | API, persistence, guards, report | backend | T3–T6 | complete | tests/test_api.py |
| T8 | Frontend SPA (MapLibre, Terra Draw, Chart.js) | frontend subagent | T7 | complete | Playwright e2e: demo, draw, restore, mobile, misc; 0 console errors |
| T9 | Evaluation | research | T4, T5 | complete | docs/EVALUATION.md |
| T10 | Independent review | reviewer subagent | T7, T8 | complete | 17 findings; fixed 1–16 (see Review log); tests 69 pass |
| T11 | Deploy HF Space + GitHub repo + CI/CD | devops | T8, T10 | complete | repo github.com/abhishekji1/solarscope (public); Space abhi-shek-k-k/solarscope (public, zero-a10g); CI run 50509292230 green (test, container, deploy-hf); live /api/health build = bbe936d; live UI e2e passed |

## Decisions
- D1 Hosting: HF Space (Gradio SDK, zero-a10g, free) under account `abhi-shek-k-k`. The CLI account's two ZeroGPU slots are in use, and Docker/cpu-basic needs PRO. AWS session expired; Dockerfile kept for EC2.
- D2 Footprints: OSM (Overpass + vector-tile click) instead of Google Open Buildings (no point-query API); Overture PMTiles not for production.
- D3 Shading: analytic extruded-prism shadows from user heights (no DSM), per the blueprint go/no-go.
- D4 Persistence: SQLite with the same logical schema instead of PostGIS (free single container); swappable SiteStore.
- D5 Visibility: public GitHub repo and public Space (owner asked for a public repo and hosting).

## Review log (independent reviewer subagent, 2026-12-19)
| # | Finding | Severity | Resolution |
|---|---|---|---|
| 1 | make_valid CPU blow-up on self-intersecting input | high | structure method, repair only ≤ 300 vertices, reject multi-part outlines; regression test |
| 2 | shadow casting slow (192 s adversarial layout) | high | convex fast path, obstacle simplification ≤ 64 vertices, parapet simplification, shadow reuse, 10 s budget, 5 s CPU-slot wait → 10 s |
| 3 | chunked body bypass, raw geometry stored | high | streaming ASGI body cap; only validated coordinates stored; MAX_SITES 3000 |
| 4 | XFF spoofing + O(n) limiter | med-high | right-most trusted hop (TRUSTED_PROXY_HOPS), LRU-bounded limiter with periodic sweep |
| 5 | fallback weather cached forever | medium | low-confidence entries expire after 10 min |
| 6 | 4xx retried, CPU slot held during I/O | medium | no retry on 4xx, no trailing sleep, prefetch outside CPU slots |
| 7 | payback reported when never recovered | medium | final-crossing rule; None if ends negative |
| 8 | currency switch inherits INR defaults | medium | server applies currency preset to unsent fields |
| 9 | zero consumption over-valued | medium | taken literally (all export) |
| 10 | CP-SAT staggered rack rows | medium | rack rows share one y-offset; ties prefer regular layouts |
| 11 | tilt-0 flat roofs ignored azimuth mode | medium | only pitched roofs force the face azimuth |
| 12 | OSM relations lost courtyards | medium | ring assembly with linemerge/polygonize, inner rings subtracted |
| 13 | estimate stored against a newer layout | low-med | layout id + compare-and-set (409) |
| 14 | Gradio API bypassed guards; reads skipped access code | low-med | guards added to quick_estimate; access code on GET site/report |
| 15 | Nominatim lock held during HTTP; Overpass sequential 25 s timeouts | low | slot reservation outside the lock; 14 s per mirror, 30 s overall |
| 16 | inverter cap, LID double count, PVGIS loss mismatch, NASA timestamps, north-facing gap, IRR range | low | all fixed; Huld DC model adopted after the like-for-like comparison exposed a +5 % PVWatts bias |
| 17 | CI root check needs frontend | info | frontend present |
