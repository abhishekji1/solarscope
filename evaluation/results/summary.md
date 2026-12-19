## Layout benchmark (azimuth rule: equator)
40 seeded synthetic roofs (seed 7), 550 W modules, 12° racks, 0.6 m setback, 0.3 m obstacle clearance, Coimbatore sun.

| Method | Modules (mean) | vs naive grid | Utilisation | Mean shade loss | Runtime median (ms) | Feasible |
|---|---|---|---|---|---|---|
| Area-factor estimate (usable × 0.7 ÷ module) | 22.3 | +73.7 % | – | not modelled | – | not a layout |
| grid | 12.8 | +0.0 % | 29.8 % | 0.99 % | 21 | 40/40 |
| offset | 16.1 | +25.7 % | 41.3 % | 1.46 % | 39 | 40/40 |
| row_shift | 17.7 | +38.2 % | 45.5 % | 1.64 % | 52 | 40/40 |
| cpsat | 17.9 | +39.6 % | 46.1 % | 1.37 % | 323 | 40/40 |

CP-SAT vs row-shift: more modules on 7/40 roofs, equal on 33. CP-SAT solves: 79/80 proven optimal on the lattice. Area-factor estimate error vs CP-SAT layout: mean +61.3 %, range -5 … +300 %.

## Energy model vs PVGIS PVcalc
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
