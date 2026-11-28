"""Budgeted, hierarchical inspection scheduler.

The scarce resource is a fixed number of host-level inspections per round
(``budget``), which does not scale with the fleet.  The fleet is
site -> row -> rack -> host; a rack counts as *observed* in a round if at
least one host on it was inspected.

Policies
--------
``census``   (baseline, "hold census")
    Spend the whole budget on a tiered rack rotation, every round, forever.
    Every rack is swept once per ``calm_cycle = ceil(total_racks / budget)``
    rounds.  No budget is ever diverted.

``adaptive`` (the scheduler under test, "encrypted recheck")
    Calm rounds are the same census.  A suspicious reading opens a
    *recheck burst*: for the next ``recheck_rounds`` rounds, ``recheck_share``
    of the budget is redirected to the alarming rack plus its lattice
    neighbours, while the rest keeps the census turning.  The burst is
    *temporary* by construction:

    * it extends only on a **novel** alarm (a rack that had not alarmed within
      the previous ``recheck_rounds`` rounds); re-confirming a known suspect
      does not extend it;
    * total burst length is hard-capped at ``max_recheck_streak`` rounds;
    * after a burst ends there is a ``calm_hold``-round cooldown during which
      no new burst can open (suspicious readings are still recorded and
      seed the next burst's targets).

    With the defaults (``recheck_rounds=3``, ``max_recheck_streak=6``,
    ``calm_hold=3``) recheck occupies at most 6 of every 9 rounds, so the
    census always gets its full budget back.

Definitions
-----------
round
    One planning interval, 0-based.
observation
    One host inspected in one round.
blind spot / gap
    Number of consecutive rounds a rack had no observation.  A rack's
    ``max_gap`` is the longest such stretch over the horizon; the opening
    stretch before a rack's first-ever observation counts, and a rack never
    observed has gap ``rounds``.  This is the "longest time unobserved"
    number reported per rack.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Set, Tuple

from .fleet import Fleet

CALM = "calm"
RECHECK = "recheck"


@dataclass(frozen=True)
class Observation:
    round_index: int
    rack: int
    host: int
    suspicious: bool = False


@dataclass(frozen=True)
class Plan:
    round_index: int
    mode: str
    observations: Tuple[Observation, ...]
    recheck_count: int = 0
    reason: str = ""

    @property
    def racks_touched(self) -> Set[int]:
        return {o.rack for o in self.observations}


@dataclass
class RackLedger:
    rack: int
    observations: int = 0
    last_observed: Optional[int] = None
    last_suspicious: Optional[int] = None
    recheck_visits: int = 0


class Scheduler:
    """Deterministic, budgeted, hierarchical scheduler.

    Parameters
    ----------
    fleet:
        Fleet geometry.
    budget:
        Host inspections allowed per round; must be > 0.
    recheck_share:
        Fraction of the round budget diverted during a recheck burst
        (adaptive only).  Must be in (0, 1].  For ``budget > 1`` at least one
        observation always stays on the census; with ``budget == 1`` the
        single observation goes to the recheck.
    recheck_rounds:
        Base burst length in rounds; must be > 0.
    max_recheck_streak:
        Hard cap on consecutive recheck rounds.  Defaults to
        ``2 * recheck_rounds``.
    calm_hold:
        Forced calm rounds after any burst.  Defaults to ``recheck_rounds``.
    policy:
        ``"adaptive"`` or ``"census"``.
    """

    def __init__(
        self,
        fleet: Fleet,
        budget: int,
        recheck_share: float = 0.5,
        recheck_rounds: int = 3,
        max_recheck_streak: Optional[int] = None,
        calm_hold: Optional[int] = None,
        policy: str = "adaptive",
    ) -> None:
        if budget <= 0:
            raise ValueError("budget must be > 0")
        if not (0.0 < recheck_share <= 1.0):
            raise ValueError("recheck_share must be in (0, 1]")
        if recheck_rounds <= 0:
            raise ValueError("recheck_rounds must be > 0")
        if max_recheck_streak is None:
            max_recheck_streak = 2 * recheck_rounds
        if max_recheck_streak < recheck_rounds:
            raise ValueError("max_recheck_streak must be >= recheck_rounds")
        if calm_hold is None:
            calm_hold = recheck_rounds
        if calm_hold < 0:
            raise ValueError("calm_hold must be >= 0")
        if policy not in ("adaptive", "census"):
            raise ValueError("policy must be 'adaptive' or 'census'")

        self.fleet = fleet
        self.budget = budget
        self.recheck_share = recheck_share
        self.recheck_rounds = recheck_rounds
        self.max_recheck_streak = max_recheck_streak
        self.calm_hold = calm_hold
        self.policy = policy

        self.rotation = fleet.tiered_rotation()
        self._rotation_rank = {rack: i for i, rack in enumerate(self.rotation)}
        self.calm_cycle = max(1, math.ceil(fleet.total_racks / budget))

        self._ledger: Dict[int, RackLedger] = {
            r: RackLedger(rack=r) for r in fleet.rack_ids()
        }
        self._host_cursor: Dict[int, int] = {r: 0 for r in fleet.rack_ids()}

        # burst state (adaptive only)
        self._window_until: Optional[int] = None      # exclusive
        self._burst_start: Optional[int] = None
        self._cooldown_until: int = 0
        self._alarm_history: Dict[int, List[int]] = {}

        # cumulative accounting
        self.observations_spent = 0
        self.rechecks_spent = 0
        self.bursts_started = 0

    # -- read-only views --------------------------------------------------

    def ledger(self, rack: int) -> RackLedger:
        return self._ledger[rack]

    def ledgers(self) -> Dict[int, RackLedger]:
        return self._ledger

    @property
    def in_recheck(self) -> bool:
        return self._window_until is not None

    @property
    def suspect_racks(self) -> List[int]:
        if self._window_until is None:
            return []
        return sorted(self._fresh_targets(self._window_until))

    def reset(self) -> None:
        for led in self._ledger.values():
            led.observations = 0
            led.last_observed = None
            led.last_suspicious = None
            led.recheck_visits = 0
        for rack in self._host_cursor:
            self._host_cursor[rack] = 0
        self._window_until = None
        self._burst_start = None
        self._cooldown_until = 0
        self._alarm_history = {}
        self.observations_spent = 0
        self.rechecks_spent = 0
        self.bursts_started = 0

    # -- planning ---------------------------------------------------------

    def plan(self, round_index: int) -> Plan:
        if round_index < 0:
            raise ValueError("round_index must be >= 0")
        if self.policy == "census":
            return self._plan_calm(round_index)

        if round_index < self._cooldown_until:
            # Forced calm after a burst: the census gets its budget back.
            if self._window_until is not None:
                self._close_burst(round_index)
            return self._plan_calm(round_index)

        if self._window_until is not None and round_index < self._window_until:
            targets = self._fresh_targets(round_index)
            if targets:
                return self._plan_recheck(round_index, targets)
            self._close_burst(round_index)
            return self._plan_calm(round_index)

        if self._window_until is not None:
            self._close_burst(round_index)
        return self._plan_calm(round_index)

    def _plan_calm(self, round_index: int, reserved: Optional[Dict[int, int]] = None) -> Plan:
        observations = self._sweep(round_index, self.budget, reserved or {})
        return Plan(
            round_index=round_index,
            mode=CALM,
            observations=tuple(observations),
            reason=f"census sweep over {len({o.rack for o in observations})} racks",
        )

    def _sweep(
        self, round_index: int, budget: int, reserved: Dict[int, int]
    ) -> List[Observation]:
        """Spend ``budget`` observations on the census.

        Racks are chosen least-recently-observed-first, with the tiered
        rotation order as the tie-break.  This makes the sweep an
        urgent-first census rather than a blind pointer: when a recheck burst
        cuts the sweep budget, the shortfall is shared evenly over the fleet
        and the worst blind spot stays close to ``total_racks / sweep_budget``
        instead of drifting with an arbitrary cursor phase.

        ``reserved`` maps rack -> round for observations already planned this
        round (e.g. the recheck share); those racks count as freshly observed
        and go to the back of the queue.
        """
        if budget <= 0:
            return []
        total = self.fleet.total_racks
        rank = self._rotation_rank

        def last_of(rack: int) -> int:
            led = self._ledger[rack].last_observed
            base = -1 if led is None else led
            return max(base, reserved.get(rack, -1))

        heap = [(last_of(r), rank[r], r) for r in range(total)]
        heapq.heapify(heap)
        out: List[Observation] = []
        for _ in range(budget):
            _, _, rack = heapq.heappop(heap)
            out.append(self._observe_host(round_index, rack))
            # Re-arm at the current round so a second pass follows the rotation.
            heapq.heappush(heap, (round_index, rank[rack], rack))
        return out

    def _observe_host(self, round_index: int, rack: int) -> Observation:
        host = self._host_cursor[rack] % self.fleet.hosts_per_rack
        self._host_cursor[rack] = (host + 1) % self.fleet.hosts_per_rack
        self.observations_spent += 1
        return Observation(round_index=round_index, rack=rack, host=host)

    def _plan_recheck(self, round_index: int, targets: List[int]) -> Plan:
        if self.budget > 1:
            requested = math.ceil(self.budget * self.recheck_share)
            recheck_budget = min(max(1, requested), self.budget - 1)
        else:
            recheck_budget = 1
        sweep_budget = self.budget - recheck_budget

        # Priority: (1) racks alarming this round -- pin down live evidence;
        # (2) the *frontier* -- healthy neighbours of alarmed racks that have
        # not alarmed yet, which is where the fault is about to appear;
        # (3) the remaining suspect neighbourhood, oldest-unobserved first.
        # Step (2) is what lets an intensified recheck beat a rotating census
        # at finding newly affected racks.
        alarm_now = {
            r for r, led in self._ledger.items()
            if led.last_suspicious == round_index
        }
        alarms = {
            r for r, led in self._ledger.items()
            if led.last_suspicious is not None
            and round_index - led.last_suspicious <= self.recheck_rounds
        }
        frontier: Set[int] = set()
        for rack in alarms:
            frontier.update(self.fleet.neighbour_racks(rack))
        frontier -= alarms

        def priority(rack: int) -> Tuple[int, int, int]:
            led = self._ledger[rack]
            if rack in alarm_now:
                band = 0
            elif rack in frontier:
                band = 1
            else:
                band = 2
            return (
                band,
                -1 if led.last_observed is None else led.last_observed,
                led.recheck_visits,
            )

        ordered = sorted(targets, key=priority)
        recheck_obs: List[Observation] = []
        reserved: Dict[int, int] = {}
        for i in range(recheck_budget):
            rack = ordered[i % len(ordered)]
            recheck_obs.append(self._observe_host(round_index, rack))
            self._ledger[rack].recheck_visits += 1
            reserved[rack] = round_index
        self.rechecks_spent += len(recheck_obs)

        sweep_obs = self._sweep(round_index, sweep_budget, reserved)
        return Plan(
            round_index=round_index,
            mode=RECHECK,
            observations=tuple(recheck_obs + sweep_obs),
            recheck_count=len(recheck_obs),
            reason=(
                f"burst on {len(targets)} suspect racks: "
                f"{len(recheck_obs)} recheck + {len(sweep_obs)} census"
            ),
        )

    # -- feedback ---------------------------------------------------------

    def observe(self, plan: Plan) -> None:
        """Commit a plan whose observations have already been classified."""
        for obs in plan.observations:
            led = self._ledger[obs.rack]
            led.observations += 1
            led.last_observed = plan.round_index
            if obs.suspicious:
                led.last_suspicious = plan.round_index

        if self.policy != "adaptive":
            return

        t = plan.round_index
        suspicious: Set[int] = {o.rack for o in plan.observations if o.suspicious}
        if not suspicious:
            return

        novel = self._novel_alarms(suspicious, t)

        if t < self._cooldown_until:
            return  # forced calm; alarms only seed the next burst's targets

        if self._window_until is None:
            self._burst_start = t + 1
            self._window_until = t + 1 + self.recheck_rounds
            self.bursts_started += 1
            return

        if novel and self._window_until is not None and self._burst_start is not None:
            cap = self._burst_start + self.max_recheck_streak
            self._window_until = min(
                max(self._window_until, t + 1 + self.recheck_rounds), cap
            )

    def apply_readings(
        self, plan: Plan, is_suspicious: Callable[[int, int, int], bool]
    ) -> Plan:
        """Classify observations with ``is_suspicious(rack, host, round)``,
        commit them, and return the annotated plan."""
        annotated = tuple(
            Observation(o.round_index, o.rack, o.host,
                        bool(is_suspicious(o.rack, o.host, o.round_index)))
            for o in plan.observations
        )
        committed = Plan(plan.round_index, plan.mode, annotated,
                         plan.recheck_count, plan.reason)
        self.observe(committed)
        return committed

    # -- burst internals ---------------------------------------------------

    def _fresh_targets(self, round_index: int) -> List[int]:
        """Alarming racks observed within the freshness window, plus their
        lattice neighbours."""
        out: Set[int] = set()
        for rack, led in self._ledger.items():
            if led.last_suspicious is None:
                continue
            if round_index - led.last_suspicious <= self.recheck_rounds:
                out.add(rack)
                out.update(self.fleet.neighbour_racks(rack))
        return sorted(out)

    def _novel_alarms(self, suspicious: Set[int], t: int) -> Set[int]:
        """Racks alarming now that had not alarmed in the last recheck_rounds."""
        novel: Set[int] = set()
        for rack in suspicious:
            history = self._alarm_history.setdefault(rack, [])
            recent = [r for r in history if t - r <= self.recheck_rounds]
            if not recent:
                novel.add(rack)
            history.append(t)
            # keep the history bounded
            del history[:-64]
        return novel

    def _close_burst(self, round_index: int) -> None:
        self._window_until = None
        self._burst_start = None
        self._cooldown_until = max(self._cooldown_until, round_index + self.calm_hold)


# ---------------------------------------------------------------------------
# Coverage accounting
# ---------------------------------------------------------------------------

@dataclass
class GapReport:
    """Per-rack blind-spot statistics.

    ``max_gap[r]`` is the longest consecutive stretch, in rounds, with no
    observation of rack ``r`` anywhere in the replay horizon.
    """

    rounds: int
    max_gap: Dict[int, int]
    mean_gap: float
    p95_gap: int
    worst_racks: List[int]

    @property
    def worst_gap(self) -> int:
        return max(self.max_gap.values(), default=0)


class GapTracker:
    """Streaming per-rack blind-spot tracker.

    ``record(t, rack)`` for every observed rack in round ``t``; ``advance(t)``
    exactly once per finished round.
    """

    def __init__(self, fleet: Fleet) -> None:
        self.fleet = fleet
        self._last: Dict[int, Optional[int]] = {r: None for r in fleet.rack_ids()}
        self._max_gap: Dict[int, int] = {r: 0 for r in fleet.rack_ids()}
        self.rounds_seen = 0

    def record(self, round_index: int, rack: int) -> None:
        if rack not in self._last:
            raise ValueError(f"rack {rack} not in fleet")
        prev = self._last[rack]
        gap = round_index if prev is None else round_index - prev - 1
        self._max_gap[rack] = max(self._max_gap[rack], gap)
        self._last[rack] = round_index

    def advance(self, round_index: int) -> None:
        if round_index != self.rounds_seen:
            raise ValueError("rounds must advance one at a time")
        for rack, prev in self._last.items():
            gap = round_index + 1 if prev is None else round_index - prev
            self._max_gap[rack] = max(self._max_gap[rack], gap)
        self.rounds_seen += 1

    def report(self) -> GapReport:
        values = sorted(self._max_gap.values())
        n = len(values)
        p95 = values[max(0, math.ceil(0.95 * n) - 1)] if n else 0
        worst = values[-1] if n else 0
        worst_racks = sorted(r for r, g in self._max_gap.items() if g == worst)
        return GapReport(
            rounds=self.rounds_seen,
            max_gap=dict(self._max_gap),
            mean_gap=(sum(values) / n) if n else 0.0,
            p95_gap=p95,
            worst_racks=worst_racks,
        )
