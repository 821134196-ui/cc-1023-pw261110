# Scaling with a fixed budget of 12 inspections/round

Same budget, same fault shape, growing fleet; each row averaged over the same set of seeds. `cycle` is the number of rounds a full calm rack sweep takes: `ceil(racks / budget)`.

| racks | hosts | cycle | policy | median detect | mean p95 detect | mean worst gap | mean gap | recheck % |
|---|---:|---:|---|---:|---:|---:|---:|---:|
| 18 | 144 | 2 | encrypted recheck | 0 | 0.8 | 1.2 | 0.90 | 20.6% |
| 18 | 144 | 2 | hold census | 0 | 1.0 | 1.0 | 0.67 | 0.0% |
| 48 | 384 | 4 | encrypted recheck | 0.9 | 2.6 | 5.2 | 4.15 | 20.8% |
| 48 | 384 | 4 | hold census | 1.5 | 3.0 | 3.0 | 3.00 | 0.0% |
| 100 | 800 | 9 | encrypted recheck | 3.2 | 6.0 | 10.0 | 8.94 | 26.2% |
| 100 | 800 | 9 | hold census | 5.2 | 7.6 | 8.0 | 7.88 | 0.0% |
| 180 | 1800 | 15 | encrypted recheck | 3.4 | 8.2 | 17.0 | 15.59 | 18.8% |
| 180 | 1800 | 15 | hold census | 7.4 | 10.8 | 14.0 | 14.00 | 0.0% |
| 384 | 3840 | 32 | encrypted recheck | 6.6 | 22.6 | 38.2 | 35.16 | 20.2% |
| 384 | 3840 | 32 | hold census | 18.2 | 30.6 | 31.0 | 31.00 | 0.0% |

## Reading the table

- The cycle grows linearly with rack count at a fixed budget. That is the physical limit: the same test budget cannot cover a larger fleet at the old frequency.
- Hold-census blind spots grow in lockstep with the cycle. Encrypted recheck keeps the sweep turning during a burst but spends a slice of the budget on suspects, so its worst rack gap is a little larger — the explicit price of faster detection.
- Detection advantage comes from the recheck visiting the fault frontier every round instead of waiting for the rotation to come back around. It matters most exactly where the cycle is long.

