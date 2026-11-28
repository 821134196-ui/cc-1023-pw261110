"""Replay harness: run a policy against the synthetic fault wave.

Per round:

1. ask the scheduler for a plan;
2. advance the fault model;
3. classify each planned observation -- a reading is suspicious iff it lands
   on an infected host (perfect sensor: detection means "looked at it");
4. commit the readings;
5. update coverage accounting.

Both policies run against the same seed and fault configuration, so the
fault wave is identical and only scheduling differs.

Detection is measured two ways because they answer different questions:

``detection_delays``
    Per affected rack: rounds from the fault reaching the rack to the first
    inspection of *any host on it* afterwards.  "How long until the rack is
    noticed at all."
``host_detection_delays``
    Same, but a rack only counts as noticed when the *infected host
    specifically* is inspected.  This is the strict sensor-coverage bound:
    visiting a rack does not guarantee reading the faulty host.
"""

from __future__ import annotations

import bisect
import statistics
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .fault import FaultConfig, FaultModel
from .fleet import Fleet
from .scheduler import CALM, RECHECK, GapReport, GapTracker, Scheduler


@dataclass
class PolicyResult:
    policy: str
    rounds: int
    budget: int
    calm_cycle: int

    # -- rack-level detection (fault reached rack -> any host on rack read)
    affected_racks: int
    detected_racks: int
    undetected_racks: List[int]
    detection_delays: List[int]
    median_detection_delay: float
    p95_detection_delay: int
    max_detection_delay: int
    # how many of those first detections landed on a recheck observation
    detections_by_recheck: int

    # -- strict host-level detection (infected host itself read)
    host_detected_racks: int
    host_median_detection_delay: float
    host_p95_detection_delay: int
    host_max_detection_delay: int

    # -- timing anchors
    round_first_affected: Optional[int]
    round_first_detected: Optional[int]

    # -- coverage
    gap: GapReport

    # -- budget accounting
    total_observations: int
    recheck_observations: int
    recheck_rounds: int
    bursts_started: int
    mode_rounds: Dict[str, int]

    @property
    def recheck_fraction(self) -> float:
        return self.recheck_observations / max(1, self.total_observations)


def run_policy(
    fleet: Fleet,
    budget: int,
    rounds: int,
    fault_config: FaultConfig,
    policy: str,
    seed: int = 0,
    recheck_share: float = 0.5,
    recheck_rounds: int = 3,
    max_recheck_streak: Optional[int] = None,
    calm_hold: Optional[int] = None,
) -> PolicyResult:
    if rounds <= 0:
        raise ValueError("rounds must be > 0")

    scheduler = Scheduler(
        fleet=fleet,
        budget=budget,
        recheck_share=recheck_share,
        recheck_rounds=recheck_rounds,
        max_recheck_streak=max_recheck_streak,
        calm_hold=calm_hold,
        policy=policy,
    )
    fault = FaultModel(fleet, fault_config, seed=seed)
    gaps = GapTracker(fleet)

    # (round, mode) per rack, and (round) per (rack, host) read
    rack_timeline: Dict[int, List[Tuple[int, str]]] = {r: [] for r in fleet.rack_ids()}
    host_timeline: Dict[Tuple[int, int], List[int]] = {}

    round_first_affected: Optional[int] = None
    round_first_detected: Optional[int] = None
    mode_rounds: Dict[str, int] = {CALM: 0, RECHECK: 0}
    recheck_rounds_seen = 0

    for t in range(rounds):
        plan = scheduler.plan(t)
        newly_affected = fault.step(t)
        if newly_affected and round_first_affected is None:
            round_first_affected = t

        committed = scheduler.apply_readings(
            plan, lambda rack, host, r: fault.is_infected(rack, host)
        )

        mode_rounds[committed.mode] += 1
        if committed.mode == RECHECK:
            recheck_rounds_seen += 1

        for obs in committed.observations:
            rack_timeline[obs.rack].append((t, committed.mode))
            host_timeline.setdefault((obs.rack, obs.host), []).append(t)
            gaps.record(t, obs.rack)

        if round_first_detected is None and any(o.suspicious for o in committed.observations):
            round_first_detected = t

        gaps.advance(t)

    # -- post-hoc detection analysis -------------------------------------

    affected = fault.infected_racks()
    rack_delays: List[int] = []
    undetected: List[int] = []
    by_recheck = 0
    host_delays: List[int] = []
    host_undetected: List[int] = []

    for rack in affected:
        infected_at = fault.rack_first_infected(rack)
        assert infected_at is not None

        seen = _first_rack_at_or_after(rack_timeline[rack], infected_at)
        if seen is None:
            undetected.append(rack)
        else:
            seen_round, seen_mode = seen
            rack_delays.append(seen_round - infected_at)
            if seen_mode == RECHECK:
                by_recheck += 1

        earliest: Optional[int] = None
        for (r, host), at in fault.host_infected_at.items():
            if r != rack:
                continue
            reads = _first_round_at_or_after(host_timeline.get((rack, host), []), at)
            if reads is not None:
                earliest = reads if earliest is None else min(earliest, reads)
        if earliest is None:
            host_undetected.append(rack)
        else:
            host_delays.append(earliest - infected_at)

    return PolicyResult(
        policy=policy,
        rounds=rounds,
        budget=budget,
        calm_cycle=scheduler.calm_cycle,
        affected_racks=len(affected),
        detected_racks=len(affected) - len(undetected),
        undetected_racks=undetected,
        detection_delays=rack_delays,
        median_detection_delay=statistics.median(rack_delays) if rack_delays else float("nan"),
        p95_detection_delay=_p95(rack_delays),
        max_detection_delay=max(rack_delays) if rack_delays else -1,
        detections_by_recheck=by_recheck,
        host_detected_racks=len(affected) - len(host_undetected),
        host_median_detection_delay=statistics.median(host_delays) if host_delays else float("nan"),
        host_p95_detection_delay=_p95(host_delays),
        host_max_detection_delay=max(host_delays) if host_delays else -1,
        round_first_affected=round_first_affected,
        round_first_detected=round_first_detected,
        gap=gaps.report(),
        total_observations=scheduler.observations_spent,
        recheck_observations=scheduler.rechecks_spent,
        recheck_rounds=recheck_rounds_seen,
        bursts_started=scheduler.bursts_started,
        mode_rounds=mode_rounds,
    )


def _first_rack_at_or_after(
    timeline: List[Tuple[int, str]], not_before: int
) -> Optional[Tuple[int, str]]:
    for round_index, mode in timeline:
        if round_index >= not_before:
            return round_index, mode
    return None


def _first_round_at_or_after(timeline: List[int], not_before: int) -> Optional[int]:
    idx = bisect.bisect_left(timeline, not_before)  # timeline is sorted
    return timeline[idx] if idx < len(timeline) else None


def _p95(values: List[int]) -> int:
    if not values:
        return -1
    ordered = sorted(values)
    return ordered[int(round(0.95 * (len(ordered) - 1)))]


@dataclass
class Comparison:
    fleet: Fleet
    budget: int
    rounds: int
    seed: int
    adaptive: PolicyResult
    census: PolicyResult

    def summary(self) -> dict:
        return {
            "fleet": self.fleet.describe(),
            "budget": self.budget,
            "rounds": self.rounds,
            "seed": self.seed,
            "adaptive": result_dict(self.adaptive),
            "census": result_dict(self.census),
        }


def result_dict(r: PolicyResult) -> dict:
    return {
        "policy": r.policy,
        "calm_cycle": r.calm_cycle,
        "affected_racks": r.affected_racks,
        "detected_racks": r.detected_racks,
        "undetected_racks": r.undetected_racks,
        "median_detection_delay": _num(r.median_detection_delay),
        "p95_detection_delay": r.p95_detection_delay,
        "max_detection_delay": r.max_detection_delay,
        "detections_by_recheck": r.detections_by_recheck,
        "host_detected_racks": r.host_detected_racks,
        "host_median_detection_delay": _num(r.host_median_detection_delay),
        "host_p95_detection_delay": r.host_p95_detection_delay,
        "host_max_detection_delay": r.host_max_detection_delay,
        "round_first_affected": r.round_first_affected,
        "round_first_detected": r.round_first_detected,
        "worst_gap": r.gap.worst_gap,
        "mean_gap": round(r.gap.mean_gap, 3),
        "p95_gap": r.gap.p95_gap,
        "worst_racks": r.gap.worst_racks,
        "recheck_observations": r.recheck_observations,
        "recheck_fraction": round(r.recheck_fraction, 3),
        "recheck_rounds": r.recheck_rounds,
        "bursts_started": r.bursts_started,
        "mode_rounds": r.mode_rounds,
        "max_gap_per_rack": r.gap.max_gap,
    }


def _num(value: float):
    return None if value != value else round(value, 2)  # NaN -> None


def compare(
    fleet: Fleet,
    budget: int,
    rounds: int,
    fault_config: FaultConfig,
    seed: int = 0,
    recheck_share: float = 0.5,
    recheck_rounds: int = 3,
    max_recheck_streak: Optional[int] = None,
    calm_hold: Optional[int] = None,
) -> Comparison:
    adaptive = run_policy(
        fleet, budget, rounds, fault_config, policy="adaptive", seed=seed,
        recheck_share=recheck_share, recheck_rounds=recheck_rounds,
        max_recheck_streak=max_recheck_streak, calm_hold=calm_hold,
    )
    census = run_policy(
        fleet, budget, rounds, fault_config, policy="census", seed=seed,
        recheck_share=recheck_share, recheck_rounds=recheck_rounds,
    )
    return Comparison(
        fleet=fleet, budget=budget, rounds=rounds, seed=seed,
        adaptive=adaptive, census=census,
    )
