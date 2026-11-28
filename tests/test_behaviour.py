"""Behavioural tests: the scheduler must actually deliver its claimed value.

These run a fuller replay than the unit tests and assert the *comparison*
outcomes that motivated the design: faster detection of newly affected racks
under a spreading fault, while the worst blind spot stays bounded.
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from inspection_scheduler.fault import FaultConfig
from inspection_scheduler.fleet import Fleet
from inspection_scheduler.replay import compare


def _comparison(budget: int, rounds: int, seed: int):
    fleet = Fleet(sites=4, rows=5, racks_per_row=5, hosts_per_rack=8)  # 100 racks
    config = FaultConfig(
        start_round=10,
        seed_rack=fleet.rack_index(0, 1, 1),
        seed_hosts=3,
        max_spread_rounds=30,
    )
    return compare(fleet=fleet, budget=budget, rounds=rounds,
                   fault_config=config, seed=seed)


class TestDetectionAdvantage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = _comparison(budget=12, rounds=120, seed=3)

    def test_both_policies_see_every_affected_rack_over_horizon(self):
        for result in (self.c.adaptive, self.c.census):
            self.assertEqual(result.detected_racks, result.affected_racks,
                             msg=f"{result.policy} missed affected racks")
            self.assertEqual(result.undetected_racks, [])

    def test_adaptive_median_detection_is_faster(self):
        self.assertLessEqual(
            self.c.adaptive.median_detection_delay,
            self.c.census.median_detection_delay,
            msg="adaptive recheck should not be slower than hold-census at the median",
        )
        # and most first sightings should come from the recheck itself
        self.assertGreater(
            self.c.adaptive.detections_by_recheck,
            self.c.adaptive.detected_racks // 2,
            msg="the recheck is supposed to be where newly affected racks are caught",
        )

    def test_census_never_uses_recheck(self):
        self.assertEqual(self.c.census.recheck_observations, 0)
        self.assertEqual(self.c.census.bursts_started, 0)

    def test_budget_transfer_is_bounded(self):
        # Recheck must stay a slice: well under half of all observations.
        self.assertLess(self.c.adaptive.recheck_fraction, 0.40)
        self.assertGreater(self.c.adaptive.recheck_fraction, 0.0)

    def test_adaptive_gap_stays_bounded_relative_to_cycle(self):
        # The worst blind spot may grow, but should stay near a small multiple
        # of the census cycle rather than degrading without limit.
        cycle = self.c.adaptive.calm_cycle
        self.assertLessEqual(self.c.adaptive.gap.worst_gap, 2 * cycle,
                             msg=f"worst gap {self.c.adaptive.gap.worst_gap} "
                                 f"exceeded 2x cycle ({cycle})")

    def test_every_rack_has_a_reported_gap(self):
        for result in (self.c.adaptive, self.c.census):
            self.assertEqual(len(result.gap.max_gap), self.c.fleet.total_racks)


class TestScarceBudgetStillFindsFaults(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 180 racks, 16 inspections/round -> a 12-round calm cycle
        cls.c = _comparison_big()

    def test_adaptive_median_faster_at_scale(self):
        self.assertLess(
            self.c.adaptive.median_detection_delay,
            self.c.census.median_detection_delay,
        )

    def test_no_rack_left_unreported(self):
        self.assertEqual(len(self.c.census.gap.max_gap), self.c.fleet.total_racks)


def _comparison_big():
    fleet = Fleet(sites=5, rows=6, racks_per_row=6, hosts_per_rack=10)  # 180
    config = FaultConfig(
        start_round=10,
        seed_rack=fleet.rack_index(0, 1, 1),
        seed_hosts=4,
        max_spread_rounds=40,
    )
    return compare(fleet=fleet, budget=16, rounds=140, fault_config=config, seed=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
