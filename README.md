# Budgeted rack inspection scheduler

Inspection costs a fixed local test budget per round. As the fleet grows you
cannot keep scanning every host at the old frequency, so this package
schedules which hosts get inspected each round.

- **Calm conditions** — a tiered rack rotation (`site → row → rack → host`)
  covers every rack in a predictable number of rounds, spreads budget across
  sites instead of exhausting one, and rotates through hosts *inside* each
  rack so no host is permanently skipped.
- **Suspicious readings** — a *temporary* budget transfer: part of the round
  budget is redirected to the alarming rack plus its lattice neighbours for a
  bounded burst, then handed back. Bursts are capped and followed by a forced
  calm hold, so the census always recovers its full budget.
- **Replay benchmark** — a fault spreads from a small seed group along the
  rack topology; two policies run against the identical fault wave:
  **encrypted recheck** (adaptive) vs **hold census** (never divert).
  The report measures how long each takes to see newly affected racks and
  prints each rack's longest unobserved stretch.

## Quick start

```bash
# default comparison report
python3 -m inspection_scheduler.cli

# scarce budget at scale, write artifacts
python3 -m inspection_scheduler.cli --budget 12 --rounds 120 --seed 3 \
    --sites 4 --rows 5 --racks-per-row 5 \
    --markdown reports/default.md --json reports/default.json

# fixed budget vs growing fleet
python3 -m inspection_scheduler.analysis --budget 12 --rounds 160

# tests (standard library only; pytest is not installed here)
python3 -m unittest discover -s tests -v
```

## How the scheduler spends the round budget

| mode | who gets the budget | why |
|---|---|---|
| `calm` | every observation on the census, racks chosen least-recently-observed first, tiered rotation as tie-break | guarantees a full sweep every `ceil(racks / budget)` rounds; when the budget shrinks the shortfall is shared evenly instead of drifting with a cursor |
| `recheck` | `recheck_share` of the budget to the suspect neighbourhood, the rest keeps the census turning | pins down live evidence, then probes the **frontier** (healthy neighbours of alarming racks) where the fault is about to appear |

A burst opens on a suspicious reading and closes on the earliest of:

1. `recheck_rounds` rounds without a **novel** alarm (re-confirming a known
   suspect does not extend it),
2. a hard cap of `max_recheck_streak` rounds,
3. then a forced `calm_hold` of full-budget census rounds.

With the defaults (`recheck_rounds=3`, streak cap 6, hold 3) recheck can
occupy at most 6 of every 9 rounds; the census always gets its budget back.

## What the replay reports

**Detection delay** — per rack that the fault reached, rounds from
*r-rack became affected* to *a host on it was inspected*:

- `median / p95 / max` of that delay;
- `detections_by_recheck` — how many first sightings happened during a burst;
- a stricter `host_*` variant that only counts when the **infected host
  itself** is read (rack visits don't always hit the faulty machine).

**Blind spots** — per rack, the longest run of rounds with no observation at
all, including the opening stretch before the first-ever visit, and an
explicit table `rack (site,row,col) | adaptive gap | census gap | Δ`.

## Example result (100 racks, budget 12 / round, cycle 9 rounds)

| metric | encrypted recheck | hold census |
|---|---:|---:|
| racks detected / affected | 25/25 | 25/25 |
| median detection delay | **4** | 6 |
| max detection delay | **7** | 8 |
| longest unobserved gap | 10 | **8** |

Detection is faster because the burst visits the fault frontier every round
instead of waiting for the rotation to come back around. The blind spot grows
a little because part of the budget is diverted — that is the explicit,
bounded price. Full tables: `reports/default.md`,
`reports/default.json`; scaling: `reports/scaling.md`.

## Layout

| file | contents |
|---|---|
| `fleet.py` | site→row→rack→host geometry, lattice neighbours, tiered rotation |
| `scheduler.py` | `Scheduler` (calm/recheck modes, burst state machine) and `GapTracker` |
| `fault.py` | spreading-failure model (small seed group → neighbouring racks) |
| `replay.py` | round loop, detection/gap measurement, `compare()` |
| `cli.py` | argument parsing and Markdown/JSON report |
| `analysis.py` | fixed budget vs growing fleet matrix |
| `tests/test_all.py` | unit tests for geometry, scheduler modes, gap accounting, fault model, replay, CLI |
| `tests/test_behaviour.py` | end-to-end replay assertions: faster detection, bounded transfer, bounded blind spot |

## Assumptions and limits

- **Perfect sensor.** A reading on an infected host is always flagged
  suspicious. Detection therefore measures *when the host was inspected*, not
  any classification delay; the strict `host_*` metric also prices the
  chance a rack visit reads a healthy host instead.
- **Fault spread is synthetic.** Grid-neighbour diffusion with per-step
  probabilities, deterministic per seed. It produces a realistic wave of
  newly affected racks, not a physical failure model.
- **Fixed budget, monotone trade.** The comparison shows the trade at a
  given budget, not an optimum. Raising `recheck_share` buys faster detection
  and a larger worst gap; the cap and hold keep the latter bounded.
