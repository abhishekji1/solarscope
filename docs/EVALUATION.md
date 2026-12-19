# Evaluation

All numbers below come from `evaluation/benchmark.py` and can be regenerated:

```bash
python evaluation/benchmark.py --roofs 40 --seed 7 --energy      # equator-facing rows + live PVGIS comparison
python evaluation/benchmark.py --roofs 40 --seed 7 --azimuth auto  # optimiser may align rows with the roof
```

Raw per-roof and per-city results are in `evaluation/results/*.json`. The run was on 2026-12-19
(Windows 11, Python 3.14, OR-Tools 9.15, pvlib 0.16.1). Runtimes are single-request wall-clock times on a
laptop CPU.

**What this is and is not.** The layout benchmark uses synthetic roofs, so it measures how the algorithms
behave, not real-world accuracy. The energy table compares two models with each other; it is not
validated against metered generation. No meter data was available, and the blueprint's hybrid
(XGBoost residual) model stays deferred until there is some.

### Layout benchmark (azimuth rule: equator)
40 seeded synthetic roofs (seed 7), 550 W modules, 12° racks, 0.6 m setback, 0.3 m obstacle clearance, Coimbatore sun.

| Method | Modules (mean) | vs naive grid | Utilisation | Mean shade loss | Runtime median (ms) | Feasible |
|---|---|---|---|---|---|---|
| Area-factor estimate (usable × 0.7 ÷ module) | 22.3 | +73.7 % | – | not modelled | – | not a layout |
| grid | 12.8 | +0.0 % | 29.8 % | 0.99 % | 21 | 40/40 |
| offset | 16.1 | +25.7 % | 41.3 % | 1.46 % | 39 | 40/40 |
| row_shift | 17.7 | +38.2 % | 45.5 % | 1.64 % | 52 | 40/40 |
| cpsat | 17.9 | +39.6 % | 46.1 % | 1.37 % | 323 | 40/40 |

CP-SAT vs row-shift: more modules on 7/40 roofs, equal on 33. CP-SAT solves: 79/80 proven optimal on the lattice. Area-factor estimate error vs CP-SAT layout: mean +61.3 %, range -5 … +300 %.

### Energy model vs PVGIS PVcalc
5 kWp, equator-facing, 14 % system losses.

| City | Tilt | PVGIS kWh/yr | SolarScope (Huld DC, default) | Diff | Monthly MAE (kWh) | PVWatts DC variant | Diff |
|---|---|---|---|---|---|---|---|
| Coimbatore | 11° | 7,043 | 7,056 | +0.2 % | 16.2 | 7,356 | +4.4 % |
| Chennai | 13° | 7,208 | 7,301 | +1.3 % | 17.6 | 7,593 | +5.3 % |
| Delhi | 29° | 7,796 | 7,872 | +1.0 % | 16.9 | 8,187 | +5.0 % |
| Mumbai | 19° | 7,327 | 7,446 | +1.6 % | 14.3 | 7,744 | +5.7 % |
| Bengaluru | 13° | unavailable | 7,506 | – | – | – | – |
| Jaipur | 27° | 7,889 | 8,045 | +2.0 % | 21.2 | 8,368 | +6.1 % |
| Berlin | 30° | 5,022 | 5,002 | -0.4 % | 20.5 | 5,201 | +3.6 % |
| Madrid | 30° | 7,770 | 7,910 | +1.8 % | 24.5 | 8,171 | +5.2 % |
| Nairobi | 1° | 7,331 | 7,361 | +0.4 % | 22.5 | 7,626 | +4.0 % |
| Sydney | 30° | 7,534 | 7,654 | +1.6 % | 23.1 | 7,838 | +4.0 % |

Huld (default): mean absolute annual difference 1.1 % (range -0.4 … +2.0 %). PVWatts DC: 4.8 % (range +3.6 … +6.1 %). n = 9. Losses compared like-for-like (PVGIS loss = 1 − 0.86 × 0.965).

### Layout benchmark (azimuth rule: auto)
40 seeded synthetic roofs (seed 7), 550 W modules, 12° racks, 0.6 m setback, 0.3 m obstacle clearance, Coimbatore sun.

| Method | Modules (mean) | vs naive grid | Utilisation | Mean shade loss | Runtime median (ms) | Feasible |
|---|---|---|---|---|---|---|
| Area-factor estimate (usable × 0.7 ÷ module) | 22.3 | +65.0 % | – | not modelled | – | not a layout |
| grid | 13.5 | +0.0 % | 32.5 % | 0.92 % | 89 | 40/40 |
| offset | 18.8 | +39.4 % | 49.7 % | 1.08 % | 81 | 40/40 |
| row_shift | 18.7 | +38.7 % | 49.3 % | 1.06 % | 122 | 40/40 |
| cpsat | 18.9 | +39.8 % | 49.9 % | 1.07 % | 651 | 40/40 |

CP-SAT vs row-shift: more modules on 5/40 roofs, equal on 35. CP-SAT solves: 154/156 proven optimal on the lattice. Area-factor estimate error vs CP-SAT layout: mean +42.6 %, range -5 … +200 %.

## Findings

1. **Naive "usable area × packing factor" estimates are unreliable.** Compared with a feasible, optimised
   layout, that shortcut overstated module counts by 43–61 % on average, and by up to 3× on small or
   irregular roofs. It ignores row spacing, module dimensions and roof shape. Obstacle-aware layouts are
   needed for credible kWp figures.
2. **Most of the gain comes from searching layouts at all.** Searching grid offsets (or shifting rows
   one at a time) adds 26–39 % over a naive anchored grid.
3. **CP-SAT adds a small, guaranteed improvement.** It places more modules than row-shift on 5–7 of 40
   roofs and never fewer, and it proves optimality on the lattice in about 98 % of solves. The plain
   offset search, which is not on the same lattice, found one more module than CP-SAT on 3 of 40
   auto-azimuth roofs.
4. **Rack rows are kept aligned.** CP-SAT is restricted to one shared row offset on tilted racks, because
   staggered rows would shade each other and break the winter-solstice row-gap rule. This was found in
   review. An earlier unconstrained version reported +8 % over row-shift, partly from such staggered rows.
   Free placement is still used for flush-mounted modules.
5. **Orientation matters.** Letting the optimiser align rows with rotated roofs (auto azimuth) raises
   utilisation from 46 % to 50 % with CP-SAT, and from 30 % to 33 % for the naive grid. It does so at a
   small irradiance cost, which the energy-weighted objective accounts for.
6. **The choice of DC model matters more than expected.** Compared like-for-like on losses, a linear
   PVWatts DC model ran 3.6–6.1 % above PVGIS in every climate. It ignores the efficiency drop at low
   irradiance. Switching to the Huld model (the c-Si model PVGIS itself uses, available in pvlib) brought
   the mean absolute difference down to 1.1 % (range −0.4 … +2.0 %), so Huld is the default. The
   comparison is therefore not fully independent: the DC model is shared, while the weather year, the
   transposition (Perez), the temperature model (Faiman) and the incidence-angle losses differ.
7. **Feasibility was 100 %.** Every layout from every method kept all modules inside the usable area with
   no overlaps, checked geometrically for every module pair.

## Measured latency (local, single request)

| Operation | Typical time |
|---|---|
| Layout, auto (row-shift + CP-SAT, two orientations, 1–2 azimuths) | 0.5–2.5 s (hard budget 10 s) |
| Adversarial layout (14,400 m² roof, 60 tall 200-vertex obstacles, 3 m parapet) | 10 s (was 192 s before the review fixes) |
| Energy estimate, first request in a ~1 km cell (PVGIS TMY download + PVcalc cross-check in parallel) | 3–5 s |
| Energy estimate, cached weather | 0.3–0.8 s |
| Finance recompute (slider) | < 50 ms |

## Not evaluated (needs data the project does not have)

- Segmentation IoU/Dice and obstacle AP: no model was trained (see `training/README.md`).
- Roof-area MAE against surveyed dimensions: there is no surveyed ground truth.
- Energy error against meter data, and finance error against real quotations.
