"""CLI entry point: run the replay comparison and emit a report.

Usage examples::

    python -m inspection_scheduler.cli
    python -m inspection_scheduler.cli --budget 16 --rounds 120 --seed 3
    python -m inspection_scheduler.cli --json reports/run.json --markdown reports/run.md

The report answers exactly the three questions the scheduler exists for:

* does the tiered rotation cover every rack in calm conditions?
* under a spreading fault, how long does each policy take to notice newly
  affected racks (adaptive recheck vs. hold-census)?
* what is the longest stretch any single rack goes unobserved?
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List

from .fault import FaultConfig
from .fleet import Fleet
from .replay import Comparison, PolicyResult, compare
from .scheduler import RECHECK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="inspection-scheduler",
        description="Budgeted rack inspection scheduler: comparison replay",
    )
    sizes = parser.add_argument_group("fleet size")
    sizes.add_argument("--sites", type=int, default=3)
    sizes.add_argument("--rows", type=int, default=4)
    sizes.add_argument("--racks-per-row", type=int, default=4)
    sizes.add_argument("--hosts-per-rack", type=int, default=8)

    sim = parser.add_argument_group("simulation")
    sim.add_argument("--budget", type=int, default=16,
                     help="fixed host inspections per round")
    sim.add_argument("--rounds", type=int, default=80)
    sim.add_argument("--seed", type=int, default=1)
    sim.add_argument("--start-round", type=int, default=10)
    sim.add_argument("--seed-rack", default=None,
                     help="rack id for the fault seed; default: rack (0,1,1)")
    sim.add_argument("--seed-hosts", type=int, default=3)

    fault = parser.add_argument_group("fault spread")
    fault.add_argument("--p-local", type=float, default=0.30,
                       help="per-round host-to-host probability within a rack")
    fault.add_argument("--p-rack", type=float, default=0.22,
                       help="per-round probability of crossing to a neighbour rack")
    fault.add_argument("--spread-rounds", type=int, default=30,
                       help="how many rounds the fault keeps spreading")

    policy = parser.add_argument_group("adaptive policy")
    policy.add_argument("--recheck-share", type=float, default=0.5)
    policy.add_argument("--recheck-rounds", type=int, default=3)
    policy.add_argument("--max-streak", type=int, default=None)
    policy.add_argument("--calm-hold", type=int, default=None)

    out = parser.add_argument_group("output")
    out.add_argument("--json", dest="json_path", default=None)
    out.add_argument("--markdown", dest="markdown_path", default=None)
    out.add_argument("--quiet", action="store_true", help="suppress stdout report")
    return parser


def run(args: argparse.Namespace) -> Comparison:
    fleet = Fleet(
        sites=args.sites,
        rows=args.rows,
        racks_per_row=args.racks_per_row,
        hosts_per_rack=args.hosts_per_rack,
    )
    seed_rack = (
        args.seed_rack
        if args.seed_rack is not None
        else fleet.rack_index(0, min(1, fleet.rows - 1), min(1, fleet.racks_per_row - 1))
    )
    config = FaultConfig(
        start_round=args.start_round,
        seed_rack=int(seed_rack),
        seed_hosts=args.seed_hosts,
        p_local=args.p_local,
        p_rack=args.p_rack,
        max_spread_rounds=args.spread_rounds,
    )
    return compare(
        fleet=fleet,
        budget=args.budget,
        rounds=args.rounds,
        fault_config=config,
        seed=args.seed,
        recheck_share=args.recheck_share,
        recheck_rounds=args.recheck_rounds,
        max_recheck_streak=args.max_streak,
        calm_hold=args.calm_hold,
    )


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        comparison = run(args)
    except ValueError as exc:
        parser.error(str(exc))
        return 2  # unreachable; argparse.error exits

    if not args.quiet:
        sys.stdout.write(render_markdown(comparison))
        sys.stdout.write("\n")

    if args.json_path:
        _write(args.json_path, json.dumps(comparison.summary(), indent=2) + "\n")
    if args.markdown_path:
        _write(args.markdown_path, render_markdown(comparison) + "\n")
    return 0


def _write(path: str, content: str) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def render_markdown(c: Comparison) -> str:
    a, b = c.adaptive, c.census
    lines: List[str] = []
    lines.append(f"# Inspection scheduler replay — seed {c.seed}")
    lines.append("")
    lines.append(
        f"Fleet {c.fleet.total_racks} racks / {c.fleet.total_hosts} hosts "
        f"({c.fleet.sites} sites × {c.fleet.rows} rows × "
        f"{c.fleet.racks_per_row} racks × {c.fleet.hosts_per_rack} hosts). "
        f"Budget **{c.budget}** inspections/round, **{c.rounds}** rounds. "
        f"A full calm sweep takes `ceil({c.fleet.total_racks}/{c.budget})` = "
        f"**{a.calm_cycle}** rounds."
    )
    lines.append("")
    lines.append(
        f"Fault: {a.affected_racks} racks affected; first reached round "
        f"{a.round_first_affected}, first read round {a.round_first_detected}."
    )
    lines.append("")

    lines.append("## Policy comparison")
    lines.append("")
    lines.append("| metric | encrypted recheck (adaptive) | hold census |")
    lines.append("|---|---:|---:|")
    rows = [
        ("recheck share of budget", _pct(a.recheck_fraction), _pct(b.recheck_fraction)),
        ("rounds run in recheck mode", str(a.mode_rounds[RECHECK]), str(b.mode_rounds[RECHECK])),
        ("recheck bursts opened", str(a.bursts_started), "0"),
        ("racks detected (rack visited)", f"{a.detected_racks}/{a.affected_racks}", f"{b.detected_racks}/{b.affected_racks}"),
        ("  of which first seen by a recheck", str(a.detections_by_recheck), "—"),
        ("median detection delay (rounds)", _fmt(a.median_detection_delay), _fmt(b.median_detection_delay)),
        ("p95 detection delay", str(a.p95_detection_delay), str(b.p95_detection_delay)),
        ("max detection delay", str(a.max_detection_delay), str(b.max_detection_delay)),
        ("racks with infected host read", f"{a.host_detected_racks}/{a.affected_racks}", f"{b.host_detected_racks}/{b.affected_racks}"),
        ("median host-level detection", _fmt(a.host_median_detection_delay), _fmt(b.host_median_detection_delay)),
        ("p95 host-level detection", str(a.host_p95_detection_delay), str(b.host_p95_detection_delay)),
        ("**longest unobserved gap (worst rack)**", f"**{a.gap.worst_gap}**", f"**{b.gap.worst_gap}**"),
        ("mean per-rack gap", f"{a.gap.mean_gap:.2f}", f"{b.gap.mean_gap:.2f}"),
        ("p95 per-rack gap", str(a.gap.p95_gap), str(b.gap.p95_gap)),
    ]
    for label, left, right in rows:
        lines.append(f"| {label} | {left} | {right} |")
    lines.append("")

    lines.append("## Longest time each rack went unobserved")
    lines.append("")
    lines.append(
        "Gap = consecutive rounds with zero inspections on that rack; includes "
        "the opening stretch before a rack's first-ever visit."
    )
    lines.append("")
    lines.append("| rack (site,row,col) | adaptive max gap | census max gap | Δ (census − adaptive) |")
    lines.append("|---|---:|---:|---:|")
    for rack in c.fleet.rack_ids():
        ga = a.gap.max_gap[rack]
        gc = b.gap.max_gap[rack]
        site, row, col = c.fleet.coords(rack)
        delta = gc - ga
        lines.append(
            f"| {rack} ({site},{row},{col}) | {ga} | {gc} | {delta:+d} |"
        )
    lines.append("")

    lines.append("## Verdict")
    lines.append("")
    lines.extend(_verdict(a, b))
    lines.append("")
    return "\n".join(lines)


def _verdict(a: PolicyResult, b: PolicyResult) -> List[str]:
    out: List[str] = []
    if _lt(a.median_detection_delay, b.median_detection_delay):
        out.append(
            f"- **Adaptive recheck noticed affected racks sooner** "
            f"(median {_fmt(a.median_detection_delay)} vs {_fmt(b.median_detection_delay)} rounds); "
            f"{a.detections_by_recheck} of {a.detected_racks} racks were first seen during a recheck."
        )
    elif _lt(b.median_detection_delay, a.median_detection_delay):
        out.append(
            f"- Hold-census was faster at the median "
            f"({_fmt(b.median_detection_delay)} vs {_fmt(a.median_detection_delay)} rounds): "
            "the diverted budget cost more than it bought at this fault intensity."
        )
    else:
        out.append("- Both policies had the same median detection delay.")

    if _lt(a.host_median_detection_delay, b.host_median_detection_delay):
        out.append(
            f"- At the strict host level the recheck also won "
            f"({_fmt(a.host_median_detection_delay)} vs {_fmt(b.host_median_detection_delay)} rounds): "
            "revisiting a suspect rack cycles through its hosts instead of waiting a full sweep."
        )

    delta = a.gap.worst_gap - b.gap.worst_gap
    if delta <= 0:
        out.append(
            f"- Blind spot did not grow: worst rack gap {a.gap.worst_gap} vs "
            f"{b.gap.worst_gap} rounds, so the budget transfer stayed within the "
            "coverage budget."
        )
    else:
        out.append(
            f"- Cost: the worst rack blind spot grew by {delta} rounds "
            f"({a.gap.worst_gap} vs {b.gap.worst_gap}), which is the explicit price "
            "of the recheck share; it remains bounded because bursts are capped and "
            "followed by a forced calm hold."
        )
    return out


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def _fmt(x: float) -> str:
    return "n/a" if x != x else f"{x:g}"


def _lt(x: float, y: float) -> bool:
    return x == x and y == y and x < y


if __name__ == "__main__":
    raise SystemExit(main())
