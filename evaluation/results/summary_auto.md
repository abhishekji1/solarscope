## Layout benchmark (azimuth rule: auto)
40 seeded synthetic roofs (seed 7), 550 W modules, 12° racks, 0.6 m setback, 0.3 m obstacle clearance, Coimbatore sun.

| Method | Modules (mean) | vs naive grid | Utilisation | Mean shade loss | Runtime median (ms) | Feasible |
|---|---|---|---|---|---|---|
| Area-factor estimate (usable × 0.7 ÷ module) | 22.3 | +65.0 % | – | not modelled | – | not a layout |
| grid | 13.5 | +0.0 % | 32.5 % | 0.92 % | 89 | 40/40 |
| offset | 18.8 | +39.4 % | 49.7 % | 1.08 % | 81 | 40/40 |
| row_shift | 18.7 | +38.7 % | 49.3 % | 1.06 % | 122 | 40/40 |
| cpsat | 18.9 | +39.8 % | 49.9 % | 1.07 % | 651 | 40/40 |

CP-SAT vs row-shift: more modules on 5/40 roofs, equal on 35. CP-SAT solves: 154/156 proven optimal on the lattice. Area-factor estimate error vs CP-SAT layout: mean +42.6 %, range -5 … +200 %.
