# HTTP API

Base path `/api`. Interactive OpenAPI docs at `/docs` (local server and Space). Example payloads from
real calls are in [`docs/samples/`](samples/). Errors look like `{"detail": "..."}`, with these status codes:

| Status | Meaning |
|---|---|
| 422 | validation or geometry error |
| 404 | unknown site |
| 409 | no layout yet |
| 413 | request body over 600 kB |
| 429 | rate limited (has a `Retry-After` header) |
| 502 | upstream service (OSM, PVGIS) unavailable |
| 503 | busy |

| Method & path | Purpose |
|---|---|
| `GET /api/health` | status, version, deployed build ID |
| `GET /api/config` | module presets, currency and financial defaults |
| `GET /api/geocode?q=` | address search (Nominatim, throttled to 1 request/s server-wide) |
| `GET /api/buildings?lat=&lon=&radius=60` | OSM building footprints near a point, nearest first (GeoJSON) |
| `GET /api/rectangle?lat=&lon=&length_m=&width_m=&rotation_deg=` | rectangle roof from manual dimensions |
| `POST /api/sites` | create a site: roof (GeoJSON polygon, type, pitch, face azimuth, parapet) and obstacles (polygon, height, kind) |
| `GET /api/sites/{id}` | the full site record: inputs, last layout, last estimate |
| `POST /api/sites/{id}/layout` | compute the usable area, optimised layout, per-module shading and shade map. Can also update the roof and obstacles. Invalidates the previous estimate |
| `POST /api/sites/{id}/estimate` | energy (pvlib), uncertainty, PVGIS cross-check, finance, sensitivity |
| `POST /api/finance` | stateless finance recompute for `{kwp, annual_kwh, finance}` (used by the UI sliders) |
| `POST /api/quick-estimate` | energy only, for `{lat, lon, kwp, tilt_deg, azimuth_deg}` |
| `GET /api/sites/{id}/report` | printable HTML report (`?format=json` for the raw record) |

On the Hugging Face Space, `quick_estimate` is also exposed as a Gradio API endpoint:

```python
from gradio_client import Client
Client("abhi-shek-k-k/solarscope").predict(11.0168, 76.9558, 3.0, 12.0, 180.0, api_name="/quick_estimate")
```

## Minimal flow (curl)

```bash
B=http://127.0.0.1:8000
SITE=$(curl -s -X POST $B/api/sites -H 'content-type: application/json' -d @docs/samples/create_site_request.json | python -c "import sys,json;print(json.load(sys.stdin)['id'])")
curl -s -X POST $B/api/sites/$SITE/layout   -H 'content-type: application/json' -d @docs/samples/layout_request.json   | python -m json.tool | head -40
curl -s -X POST $B/api/sites/$SITE/estimate -H 'content-type: application/json' -d @docs/samples/estimate_request.json | python -m json.tool | head -40
open $B/api/sites/$SITE/report
```

## Limits (public deployment)

| Limit | Value |
|---|---|
| Sites, layouts | 120 per hour per IP each |
| Estimates | 60 per hour per IP |
| Lookups (geocode, buildings) | 120 per hour per IP |
| Finance recomputes | 1,200 per hour per IP |
| Outbound weather/PVGIS calls | 4,000 per day in total; past this, estimates use cached or offline weather |
| CPU-heavy jobs | 2 at a time |
| Roof | ≤ 20,000 m² |
| Polygon | ≤ 2,000 vertices |
| Obstacles | ≤ 60 |
| Optional shared access code | `APP_ACCESS_CODE` env var; the client sends `X-Access-Code` |

All limits are configurable with environment variables: `RL_*`, `OUTBOUND_DAILY_BUDGET`, `CPU_SLOTS`.
