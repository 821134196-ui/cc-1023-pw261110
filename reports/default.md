# Inspection scheduler replay — seed 3

Fleet 100 racks / 800 hosts (4 sites × 5 rows × 5 racks × 8 hosts). Budget **12** inspections/round, **120** rounds. A full calm sweep takes `ceil(100/12)` = **9** rounds.

Fault: 25 racks affected; first reached round 10, first read round 16.

## Policy comparison

| metric | encrypted recheck (adaptive) | hold census |
|---|---:|---:|
| recheck share of budget | 25.0% | 0.0% |
| rounds run in recheck mode | 60 | 0 |
| recheck bursts opened | 10 | 0 |
| racks detected (rack visited) | 25/25 | 25/25 |
|   of which first seen by a recheck | 20 | — |
| median detection delay (rounds) | 4 | 6 |
| p95 detection delay | 6 | 8 |
| max detection delay | 7 | 8 |
| racks with infected host read | 25/25 | 25/25 |
| median host-level detection | 5 | 6 |
| p95 host-level detection | 7 | 8 |
| **longest unobserved gap (worst rack)** | **10** | **8** |
| mean per-rack gap | 8.86 | 7.88 |
| p95 per-rack gap | 10 | 8 |

## Longest time each rack went unobserved

Gap = consecutive rounds with zero inspections on that rack; includes the opening stretch before a rack's first-ever visit.

| rack (site,row,col) | adaptive max gap | census max gap | Δ (census − adaptive) |
|---|---:|---:|---:|
| 0 (0,0,0) | 7 | 7 | +0 |
| 1 (0,0,1) | 8 | 8 | +0 |
| 2 (0,0,2) | 8 | 8 | +0 |
| 3 (0,0,3) | 8 | 8 | +0 |
| 4 (0,0,4) | 9 | 8 | -1 |
| 5 (0,1,0) | 7 | 7 | +0 |
| 6 (0,1,1) | 7 | 8 | +1 |
| 7 (0,1,2) | 8 | 8 | +0 |
| 8 (0,1,3) | 8 | 8 | +0 |
| 9 (0,1,4) | 9 | 8 | -1 |
| 10 (0,2,0) | 8 | 8 | +0 |
| 11 (0,2,1) | 8 | 8 | +0 |
| 12 (0,2,2) | 8 | 8 | +0 |
| 13 (0,2,3) | 9 | 8 | -1 |
| 14 (0,2,4) | 9 | 8 | -1 |
| 15 (0,3,0) | 8 | 7 | -1 |
| 16 (0,3,1) | 8 | 8 | +0 |
| 17 (0,3,2) | 8 | 8 | +0 |
| 18 (0,3,3) | 9 | 8 | -1 |
| 19 (0,3,4) | 9 | 8 | -1 |
| 20 (0,4,0) | 8 | 8 | +0 |
| 21 (0,4,1) | 8 | 8 | +0 |
| 22 (0,4,2) | 8 | 8 | +0 |
| 23 (0,4,3) | 8 | 8 | +0 |
| 24 (0,4,4) | 8 | 8 | +0 |
| 25 (1,0,0) | 8 | 7 | -1 |
| 26 (1,0,1) | 9 | 8 | -1 |
| 27 (1,0,2) | 9 | 8 | -1 |
| 28 (1,0,3) | 9 | 8 | -1 |
| 29 (1,0,4) | 9 | 8 | -1 |
| 30 (1,1,0) | 9 | 7 | -2 |
| 31 (1,1,1) | 9 | 8 | -1 |
| 32 (1,1,2) | 9 | 8 | -1 |
| 33 (1,1,3) | 9 | 8 | -1 |
| 34 (1,1,4) | 9 | 8 | -1 |
| 35 (1,2,0) | 9 | 8 | -1 |
| 36 (1,2,1) | 9 | 8 | -1 |
| 37 (1,2,2) | 9 | 8 | -1 |
| 38 (1,2,3) | 9 | 8 | -1 |
| 39 (1,2,4) | 9 | 8 | -1 |
| 40 (1,3,0) | 9 | 7 | -2 |
| 41 (1,3,1) | 9 | 8 | -1 |
| 42 (1,3,2) | 10 | 8 | -2 |
| 43 (1,3,3) | 9 | 8 | -1 |
| 44 (1,3,4) | 9 | 8 | -1 |
| 45 (1,4,0) | 9 | 8 | -1 |
| 46 (1,4,1) | 9 | 8 | -1 |
| 47 (1,4,2) | 9 | 8 | -1 |
| 48 (1,4,3) | 9 | 8 | -1 |
| 49 (1,4,4) | 9 | 8 | -1 |
| 50 (2,0,0) | 9 | 7 | -2 |
| 51 (2,0,1) | 9 | 8 | -1 |
| 52 (2,0,2) | 10 | 8 | -2 |
| 53 (2,0,3) | 9 | 8 | -1 |
| 54 (2,0,4) | 9 | 8 | -1 |
| 55 (2,1,0) | 9 | 7 | -2 |
| 56 (2,1,1) | 9 | 8 | -1 |
| 57 (2,1,2) | 9 | 8 | -1 |
| 58 (2,1,3) | 10 | 8 | -2 |
| 59 (2,1,4) | 9 | 8 | -1 |
| 60 (2,2,0) | 9 | 8 | -1 |
| 61 (2,2,1) | 9 | 8 | -1 |
| 62 (2,2,2) | 10 | 8 | -2 |
| 63 (2,2,3) | 9 | 8 | -1 |
| 64 (2,2,4) | 9 | 8 | -1 |
| 65 (2,3,0) | 9 | 7 | -2 |
| 66 (2,3,1) | 9 | 8 | -1 |
| 67 (2,3,2) | 10 | 8 | -2 |
| 68 (2,3,3) | 9 | 8 | -1 |
| 69 (2,3,4) | 9 | 8 | -1 |
| 70 (2,4,0) | 9 | 8 | -1 |
| 71 (2,4,1) | 9 | 8 | -1 |
| 72 (2,4,2) | 9 | 8 | -1 |
| 73 (2,4,3) | 9 | 8 | -1 |
| 74 (2,4,4) | 9 | 8 | -1 |
| 75 (3,0,0) | 9 | 7 | -2 |
| 76 (3,0,1) | 9 | 8 | -1 |
| 77 (3,0,2) | 10 | 8 | -2 |
| 78 (3,0,3) | 9 | 8 | -1 |
| 79 (3,0,4) | 9 | 8 | -1 |
| 80 (3,1,0) | 9 | 7 | -2 |
| 81 (3,1,1) | 9 | 8 | -1 |
| 82 (3,1,2) | 9 | 8 | -1 |
| 83 (3,1,3) | 10 | 8 | -2 |
| 84 (3,1,4) | 9 | 8 | -1 |
| 85 (3,2,0) | 9 | 8 | -1 |
| 86 (3,2,1) | 9 | 8 | -1 |
| 87 (3,2,2) | 10 | 8 | -2 |
| 88 (3,2,3) | 9 | 8 | -1 |
| 89 (3,2,4) | 9 | 8 | -1 |
| 90 (3,3,0) | 9 | 7 | -2 |
| 91 (3,3,1) | 9 | 8 | -1 |
| 92 (3,3,2) | 10 | 8 | -2 |
| 93 (3,3,3) | 9 | 8 | -1 |
| 94 (3,3,4) | 9 | 8 | -1 |
| 95 (3,4,0) | 9 | 8 | -1 |
| 96 (3,4,1) | 9 | 8 | -1 |
| 97 (3,4,2) | 9 | 8 | -1 |
| 98 (3,4,3) | 9 | 8 | -1 |
| 99 (3,4,4) | 9 | 8 | -1 |

## Verdict

- **Adaptive recheck noticed affected racks sooner** (median 4 vs 6 rounds); 20 of 25 racks were first seen during a recheck.
- At the strict host level the recheck also won (5 vs 6 rounds): revisiting a suspect rack cycles through its hosts instead of waiting a full sweep.
- Cost: the worst rack blind spot grew by 2 rounds (10 vs 8), which is the explicit price of the recheck share; it remains bounded because bursts are capped and followed by a forced calm hold.

