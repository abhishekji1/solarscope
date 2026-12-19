# Assumptions, data sources and licence record

All defaults are editable in the UI and API. They are indicative, not quotes.

## Data sources (licence record)

| Source | Used for | Licence / terms | Notes |
|---|---|---|---|
| OpenStreetMap via Overpass API (private.coffee, overpass-api.de, mail.ru mirrors) | building footprints | ODbL 1.0; attribution "© OpenStreetMap contributors" | fair-use public servers, so results are cached for 24 h and footprint lookups are rate-limited |
| OpenStreetMap via Nominatim | address search | ODbL; Nominatim usage policy (≤ 1 request/s, identifying User-Agent, no autocomplete) | the backend throttles requests globally |
| OpenFreeMap vector tiles (OpenMapTiles schema, OSM data) | street basemap and click-to-select buildings | OSM data under ODbL; OpenFreeMap is free with attribution | client-side |
| Esri World Imagery | satellite basemap for tracing roofs | Esri terms of use; attribution required | display only: no imagery is downloaded, stored or analysed |
| PVGIS v5.3 (EU JRC) | TMY weather (primary) and PVcalc cross-check | free, public; cite "PVGIS © European Union, 2001–2026" | the API does not allow CORS, so calls go through the backend |
| NASA POWER | hourly weather fallback | public domain (NASA); acknowledge "NASA POWER Project" | |
| pvlib-python | physical PV model | BSD-3 | |
| OR-Tools | CP-SAT layout optimisation | Apache-2.0 | |

**Not used, and why:**
- **Google Open Buildings and Overture buildings:** bulk GeoParquet with no point-query API. Overture's
  PMTiles are published "for inspection only, not production".
- **Google Solar API:** paid, needs a key, and its terms restrict caching.
- **Inria, SpaceNet and DeepSolar imagery datasets:** they only matter for the deferred segmentation
  work; see `training/README.md`.

## Default technical assumptions

| Parameter | Default | Rationale |
|---|---|---|
| Module | 550 W, 2278 × 1134 mm | common 2026 mono PERC / TOPCon size; presets for 400–600 W and a compact 335 W |
| Module gap / row gap | 0.02 m / automatic (winter-solstice 09–15 h rule) | |
| Edge setback | 0.6 m | typical fire-access and wind-edge clearance; check local codes |
| Obstacle clearance | 0.3 m | |
| Rack tilt (flat roof) | 12° (UI default ≈ latitude, capped at 20°) | trades yield against row spacing and wind load |
| Parapet | 0 m (demo uses 0.9 m) | Indian RCC roofs often have 0.9–1.0 m parapets |
| System losses | 14 % | PVWatts-style aggregate |
| DC model | Huld, PVGIS c-Si coefficients (PVWatts linear, −0.34 %/°C, optional) | |
| Inverter | 96.5 % efficiency, DC/AC 1.15 | |
| Max acceptable beam shading per module | 35 % | |

## Default financial assumptions (INR preset)

| Parameter | Default | Source / note |
|---|---|---|
| Installed cost | ₹55,000 / kWp | 2026 Indian residential quotes range from about ₹40,000 to ₹65,000/kW before subsidy (installer and vendor guides, e.g. [bluebirdsolar.com](https://bluebirdsolar.com/blogs/all/solar-panel-cost-in-india), [greentechlead.com](https://greentechlead.com/solar/solar-panel-installation-cost-in-india-2026-3-kw-5-kw-and-10-kw-prices-subsidy-savings-and-payback-56076)) |
| Central subsidy | PM Surya Ghar: ₹30k/kW for the first 2 kW + ₹18k for the 3rd kW, cap ₹78k | [JBVNL CFA structure](https://jbvnl.co.in/SOLAR/CFA_structure%20for%20PM%20Suryaghar.pdf), [PIB](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2024/aug/doc202487368301.pdf); special-category states ₹33k / ₹19.8k ([SolarQuarter, 2026-09](https://solarquarter.com/2026/09/01/pm-surya-ghar-scheme-mnre-details-rooftop-solar-subsidy-guidelines-for-residential-consumers/)). Always confirm on pmsuryaghar.gov.in |
| Import / export tariff | ₹7.5 / ₹3.0 per kWh | illustrative; slabs vary by state DISCOM |
| Metering | net metering, 4,800 kWh/yr consumption | |
| Tariff escalation | 3 %/yr | |
| O&M | 1 % of capex/yr, escalating 5 %/yr | |
| Inverter replacement | year 12, ₹6,000/kWp | |
| Degradation | 0.5 %/yr (LID is already in the 14 % system losses) | |
| Discount rate | 8 % | |
| Grid emission factor | 0.71 kg CO₂/kWh | approximately the Indian grid average; editable |

The USD and EUR presets are generic starting points, with no incentives applied.

## Known limitations

- Roof geometry from OSM or a trace is not surveyed. The report says so, and the uncertainty band widens.
- Obstacle heights are user-entered, and there is no DSM. Shadows from neighbouring buildings and trees
  count only if the user draws them.
- The pitch of a pitched roof is user-entered. Multi-plane roofs need one site per plane.
- On the free Hugging Face Space the SQLite database is on ephemeral disk, so saved site links can expire
  when the Space restarts.
- Not a structural (load, wind) or electrical (string sizing) design.
