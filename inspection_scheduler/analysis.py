"""Fleet-growth analysis: what a fixed inspection budget does as hosts grow.

The premise of the scheduler is that one sweep costs a fixed local-test
budget, so a growing fleet cannot be fully scanned at the old frequency.
This script makes that premise concrete: hold the budget fixed, grow the
fleet, and report the sweep cycle and the worst blind spot for each policy.

Every row is averaged over several fault seeds (the fault wave is stochastic;
the scheduler's calm behaviour is not).  Medians of detection delays are
averaged across seeds so a single lucky wave does not produce a
non-monotone row.

Usage::

    python -m inspection_scheduler.analysis
    python -m inspection_scheduler.analysis --budget 16 --rounds 160 --seeds 5
"""

from __future__ import annotations

import argparse
import os
import statistics
from typing import List

from .fault import FaultConfig
from .fleet import Fleet
from .replay import Comparison, compare

# (sites, rows, racks_per_row, hosts_per_rack)
FLEET_SHAPES = [
    (2, 3, 3, 8),      # 18 racks
    (3, 4, 4, 8),      # 48 racks
    (4, 5, 5, 8),      # 100 racks
    (5, 6, 6, 10),     # 180 racks
    (6, 8, 8, 10),     # 384 racks
]


def run_matrix(
    budget: int, rounds: int, seeds: int, share: float
) -> List[dict]:
    rows: List[dict] = []
    for sites, rows_per_site, racks_per_row, hosts_per_rack in FLEET_SHAPES:
        fleet = Fleet(sites, rows_per_site, racks_per_row, hosts_per_rack)
        runs = []
        for seed in range(1, seeds + 1):
            config = FaultConfig(
                start_round=10,
                seed_rack=fleet.rack_index(
                    0, min(1, rows_per_site - 1), min(1, racks_per_row - 1)
                ),
                seed_hosts=min(3, hosts_per_rack),
                max_spread_rounds=40,
            )
            runs.append(
                compare(
                    fleet=fleet,
                    budget=budget,
                    rounds=rounds,
                    fault_config=config,
                    seed=seed,
                    recheck_share=share,
                )
            )
        rows.append({"fleet": fleet, "calm_cycle": runs[0].census.calm_cycle,
                     "adaptive": _aggregate([r.adaptive for r in runs]),
                     "census": _aggregate([r.census for r in runs])})
    return rows


def _aggregate(results) -> dict:
    return {
        "median_detection_delay": _mean(r.median_detection_delay for r in results),
        "p95_detection_delay": statistics.mean(r.p95_detection_delay for r in results),
        "worst_gap": statistics.mean(r.gap.worst_gap for r in results),
        "mean_gap": statistics.mean(r.gap.mean_gap for r in results),
        "recheck_fraction": statistics.mean(r.recheck_fraction for r in results),
        "detections_by_recheck": statistics.mean(r.detections_by_recheck for r in results),
        "detected": sum(r.detected_racks for r in results),
        "affected": sum(r.affected_racks for r in results),
    }


def _mean(values) -> float:
    values = [v for v in values if v == v]
    return statistics.mean(values) if values else float("nan")


def render(rows: List[dict], budget: int) -> str:
    lines: List[str] = []
    lines.append(f"# Scaling with a fixed budget of {budget} inspections/round")
    lines.append("")
    lines.append(
        "Same budget, same fault shape, growing fleet; each row averaged over "
        "the same set of seeds. `cycle` is the number of rounds a full calm "
        "rack sweep takes: `ceil(racks / budget)`."
    )
    lines.append("")
    lines.append(
        "| racks | hosts | cycle | policy | median detect | mean p95 detect "
        "| mean worst gap | mean gap | recheck % |"
    )
    lines.append("|---|---:|---:|---|---:|---:|---:|---:|---:|")
    for row in rows:
        fleet = row["fleet"]
        for key, name in (("adaptive", "encrypted recheck"), ("census", "hold census")):
            r = row[key]
            lines.append(
                f"| {fleet.total_racks} | {fleet.total_hosts} | {row['calm_cycle']} | "
                f"{name} | {_fmt(r['median_detection_delay'])} | "
                f"{r['p95_detection_delay']:.1f} | {r['worst_gap']:.1f} | "
                f"{r['mean_gap']:.2f} | {100 * r['recheck_fraction']:.1f}% |"
            )
    lines.append("")
    lines.append("## Reading the table")
    lines.append("")
    lines.append(
        "- The cycle grows linearly with rack count at a fixed budget. That is "
        "the physical limit: the same test budget cannot cover a larger fleet "
        "at the old frequency."
    )
    lines.append(
        "- Hold-census blind spots grow in lockstep with the cycle. Encrypted "
        "recheck keeps the sweep turning during a burst but spends a slice of "
        "the budget on suspects, so its worst rack gap is a little larger — "
        "the explicit price of faster detection."
    )
    lines.append(
        "- Detection advantage comes from the recheck visiting the fault "
        "frontier every round instead of waiting for the rotation to come back "
        "around. It matters most exactly where the cycle is long."
    )
    lines.append("")
    return "\n".join(lines)


def _fmt(x: float) -> str:
    return "n/a" if x != x else f"{x:g}"


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="inspection-scaling")
    parser.add_argument("--budget", type=int, default=12)
    parser.add_argument("--rounds", type=int, default=160)
    parser.add_argument("--seeds", type=int, default=5,
                        help="number of fault seeds to average per fleet size")
    parser.add_argument("--recheck-share", type=float, default=0.5)
    parser.add_argument("--markdown", default=None)
    args = parser.parse_args(argv)

    if args.seeds <= 0:
        parser.error("--seeds must be > 0")
    rows = run_matrix(args.budget, args.rounds, args.seeds, args.recheck_share)
    text = render(rows, args.budget)
    print(text)
    if args.markdown:
        directory = os.path.dirname(os.path.abspath(args.markdown))
        os.makedirs(directory, exist_ok=True)
        with open(args.markdown, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
