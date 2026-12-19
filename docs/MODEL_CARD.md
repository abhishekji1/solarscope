# Model card: SolarScope estimator v0.1

SolarScope contains **no trained machine-learning model**. Its "model" is a deterministic pipeline:
analytic shading, combinatorial layout optimisation (OR-Tools CP-SAT) and a physical PV simulation
(pvlib). This card follows the usual model-card structure so the acceptance criteria in the blueprint
can be checked.

## Intended use
Preliminary rooftop-solar screening for homeowners and installers:
- how many modules fit;
- expected kWh, as P50 and P90;
- indicative payback.

## Out of scope
Structural certification, electrical design (string sizing, protection), permitting, and any guarantee of
yield or savings.

## Inputs
- Roof polygon: from OSM, a drawing, or manual dimensions.
- Obstacles, with heights.
- Module specification and mounting.
- Location: drives the weather (PVGIS TMY, then NASA POWER, then clear-sky).
- Tariffs, costs and subsidies.

## Outputs
- Module layout, with shading per module.
- Usable area.
- kWp; annual and monthly kWh; P50, P75 and P90.
- PVGIS cross-check.
- Cash flow, payback, NPV, IRR, LCOE and CO₂.
- Sensitivity.

## Evaluation (see `EVALUATION.md`)
- **Layout:** 100 % feasibility on 80 benchmark runs, and CP-SAT is proven optimal on its lattice in
  about 98 % of solves.
- **Energy:** a mean absolute annual difference of 1.1 % against PVGIS PVcalc across 9 climates, with the
  Huld DC model shared with PVGIS. This is a model-to-model comparison; no meter data was available.

## Known failure modes
- Wrong obstacle heights, or obstacles left out, distort the shading results.
- Footprints can be outdated or misaligned with imagery: the footprint is not the roof outline, and
  overhangs are missing.
- Pitched roofs entered as flat.
- Clear-sky fallback weather when PVGIS and NASA POWER are unreachable. The result is flagged
  low-confidence and σ widens to about 17 %.
- Tariff and subsidy defaults that are out of date.

## Ethical and safety considerations
- Results are labelled as preliminary everywhere.
- No personal data is collected beyond the roof geometry the user enters. Sites are stored under random
  IDs with no accounts.
- Abuse limits protect the free shared services the app depends on (Nominatim, Overpass and PVGIS).

## Versioning
Application version in `backend/solarscope/__init__.py`. The deployed build ID is exposed at
`/api/health`.
