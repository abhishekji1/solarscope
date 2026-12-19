# Methodology

SolarScope follows the blueprint pipeline: **location → building polygon → roof & obstacles → usable area →
panel layout → energy → finance → report**. Per the blueprint's go/no-go decision, obstacles come from
the user (drawn with heights) rather than from automated image detection.

## 1. Geometry

- Roof and obstacle polygons arrive as GeoJSON (WGS84). Each site is projected to a local
  **azimuthal-equidistant** plane centred on the roof (`pyproj`), where x points east and y north, in metres.
  Distortion over a single roof is negligible. A round trip on a 14 × 10 m rectangle reproduces 140 m² to 0.1 %.
- Invalid polygons with up to 300 vertices are repaired with `make_valid(method="structure")`, which is
  near-linear. Outlines that turn out to be several separate shapes (a bow-tie, multi-part input) are
  rejected, not silently cut down to one part.
- Limits:
  - roof: 2,000 vertices, 4–20,000 m², and no antimeridian crossing;
  - obstacles: up to 60, each ≤ 256 vertices on input and simplified to ≤ 64 vertices for shadow
    casting;
  - every obstacle must touch the roof.
- Only validated coordinates are stored.
- **Usable area** = roof shrunk by the edge setback (mitred joins keep corners square), minus the union of
  each obstacle buffered by its clearance, minus keep-out zones. Access corridors can be drawn as keep-outs.
- A **parapet** is modelled as a 0.23 m thick ring along the roof edge, with the given height. It shades
  but does not exclude area beyond the setback.

## 2. Shading without a DSM

For each obstacle (a polygon P with height h above the roof) and each sun position (elevation α,
azimuth A), the exact shadow on the roof plane is the union of P, P translated by the shadow vector
`−h/tan α · (sin A, cos A)`, and one quadrilateral swept by each edge. This is correct for non-convex
obstacles and for rings such as parapets.

The sun positions are the 21st of each month, every 30–60 minutes, above 3° elevation. Each is weighted
by clear-sky beam irradiance on the module plane (Ineichen). Each module's **annual beam-shading
fraction** is the weighted share of five sample points per module that fall in shadow. The same
computation on a 0.5 m grid produces the shade heat-map.

Energy impact: the module's beam irradiance is reduced by that fraction. Diffuse light is unaffected,
which is conservative for low obstacles. Modules losing more than `max_shade` (default 35 %) of beam light
are dropped from the layout.

Simplifications, documented in the report:
- the roof is treated as horizontal when casting shadows;
- module height above the roof is ignored;
- there are no inter-building or tree shadows unless the user draws them;
- terrain horizon comes from PVGIS (`usehorizon=1`).

## 3. Layout optimisation

The usable polygon is rotated so that rows run along x and modules face the chosen azimuth. Each module's
footprint is `along-row × slant·cos(tilt)`.

- **Row gap.** For a flush mount it is 0.05 m. For tilted racks on flat roofs, the gap is the smallest
  one that avoids row-to-row shading from 09:00 to 15:00 solar time on the winter solstice:
  `gap = max_t H·cos(A_t − γ)/tan α_t`, with `H = slant·sin(tilt)`.
- **Azimuth.** Equator-facing, aligned to the dominant roof edge (minimum rotated rectangle), or both
  (`auto`). In `auto` mode both are evaluated, and the layout with the higher clear-sky,
  shading-adjusted energy index wins. Pitched roofs use the face's own pitch and azimuth.
- **Algorithms:**
  - `grid`: one grid anchored at the bounding-box corner (naive baseline).
  - `offset`: 8 × 8 search over x/y grid offsets.
  - `row_shift`: for each of 6 row offsets, every row independently picks the best of 8 horizontal
    shifts. Once the row pitch is fixed, rows are independent.
  - `cpsat` (OR-Tools CP-SAT): every candidate sits on a lattice of step (pitch_x/8, pitch_y/6). The
    pitch-inflated footprint covers exactly 8 × 6 lattice cells, so two candidates conflict if and only if
    they share a cell. The model is one at-most-one constraint per cell, which is compact and exact on the
    lattice. The objective is `Σ (1000 + 200·(1 − shade·beam_share))`: module count first, unshaded energy
    second. The model is warm-started from the row-shift solution and limited to 2.5 s.
    - **On tilted racks all rows share one y-offset**, solved as one model per row offset. Staggered rows
      would shade each other and break the row-gap rule.
    - Flush mounts may place modules freely.
  - `auto`: row-shift, then CP-SAT. The layout with the highest energy index is kept. On a tie (same
    count, energy within 0.5 %) the more regular row layout wins.
  - A layout request has a hard 10 s budget. If the budget runs out, CP-SAT is skipped and the heuristic
    is kept, and the response says so.
- All layouts are checked to contain no overlaps and no modules outside the usable area (tests and
  benchmark).

## 4. Energy model (pvlib)

| Step | Model |
|---|---|
| Weather | PVGIS TMY v5.3, then NASA POWER hourly (last full year), then offline clear-sky × 0.75 (flagged low confidence); cached per 0.01° cell |
| Sun position | NREL SPA (pvlib) |
| Transposition | Perez 1990, with extraterrestrial DNI and relative airmass |
| Incidence losses | Fresnel/physical IAM on beam |
| Cell temperature | Faiman (u0 = 25, u1 = 6.84 for racks; 20 / 4.5 for flush mounts) |
| DC | **Huld** (PVGIS c-Si coefficients, `pvlib.pvarray.huld`), which models the efficiency drop at low irradiance and the temperature effect. The linear PVWatts DC model (γ = −0.34 %/°C) is available as `dc_model="pvwatts"`; it ran about 5 % above PVGIS in every climate tested (see EVALUATION.md) |
| Shading | obstacle beam loss (section 2) |
| System losses | 14 % default (soiling, wiring, mismatch, LID, availability), editable |
| AC | PVWatts inverter, 96.5 % nominal efficiency. AC nameplate = kWp ÷ 1.15 (DC/AC ratio); pvlib's `pdc0` is set to the inverter's DC input limit, nameplate ÷ efficiency |

**Cross-check.** PVGIS PVcalc runs on the same kWp, tilt and azimuth. Its loss is set to
`1 − (1 − losses) × η_inverter`, because PVGIS's loss figure includes the inverter. The two models share
the DC model but differ in weather, transposition, temperature and incidence losses. PVGIS has no
obstacle shading, so SolarScope should come out lower when obstacles exist.

**Uncertainty (1σ, relative, combined in quadrature):**
- inter-annual weather: 4.5 %;
- irradiance data: 4 % for PVGIS, 6 % for NASA POWER, 15 % for clear-sky;
- model chain: 3 %;
- roof geometry: 6 % from an OSM footprint, 4 % drawn, 2 % from manual dimensions, 1 % surveyed;
- shading simplification: 3 % with obstacles, 1 % without.

P75 and P90 assume a normal distribution. These σ values are engineering judgements, not fitted
statistics, so they are labelled as assumptions.

## 5. Finance

25-year annual cash flow (lifetime editable):
- **System cost:** gross capex, less the central subsidy and an optional state subsidy (capped).
- **Value of generation:** net metering offsets consumption at the import tariff, with any surplus paid
  at the export tariff. Net billing values only the self-consumed share at the import tariff. Gross
  metering sells everything at the export tariff.
- **Tariffs:** escalate annually.
- **Costs:** O&M as a % of capex, with escalation, plus an inverter replacement in year 12.
- **Degradation:** 0.5 % per year. Light-induced degradation (LID) is already in the system losses, so
  there is no extra first-year step by default.
- **Outputs:**
  - simple and discounted payback: the year cumulative cash *finally* turns positive. A later dip (such
    as the inverter replacement) resets it, and it is "not reached" if the cash flow ends negative;
  - NPV and IRR (bisection);
  - LCOE (discounted cost ÷ discounted kWh);
  - lifetime savings, and CO₂ avoided (grid factor, editable).
- **Consumption:** taken literally. 0 kWh means every kWh is exported.
- **Currency presets:** fields a client does not send take the currency's preset, so a USD request
  never inherits the INR subsidy.
- **Sensitivity:** one-at-a-time tornado: yield ±10 %; tariffs, capex and discount rate ±20 %.
- **P90 finance:** the same model run on P90 energy.

PM Surya Ghar (India, residential) is the default subsidy:
- ₹30,000/kW for the first 2 kW, plus ₹18,000 for the third kW, capped at ₹78,000;
- special-category states: ₹33,000 and ₹19,800.

See `ASSUMPTIONS.md` for sources and the caveats.
