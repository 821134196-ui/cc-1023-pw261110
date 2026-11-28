"""Tests for the inspection scheduler.

Run with ``python3 -m unittest discover -s tests -v`` (pytest is not installed
in this environment; the suite uses only the standard library).
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from inspection_scheduler.cli import build_parser, main, render_markdown, run
from inspection_scheduler.fault import FaultConfig, FaultModel
from inspection_scheduler.fleet import Fleet
from inspection_scheduler.replay import compare, run_policy
from inspection_scheduler.scheduler import (
    CALM,
    RECHECK,
    GapTracker,
    Scheduler,
)


SMALL = Fleet(sites=2, rows=2, racks_per_row=2, hosts_per_rack=4)  # 8 racks


def _calm_fault() -> FaultConfig:
    # starts after the horizon: nothing suspicious ever fires
    return FaultConfig(start_round=10_000, seed_rack=0)


class TestFleet(unittest.TestCase):
    def test_counts(self):
        f = Fleet()
        self.assertEqual(f.total_racks, 48)
        self.assertEqual(f.total_hosts, 384)

    def test_geometry_round_trip(self):
        f = Fleet()
        for rack in f.rack_ids():
            self.assertEqual(f.rack_index(*f.coords(rack)), rack)

    def test_invalid_dimensions(self):
        with self.assertRaises(ValueError):
            Fleet(sites=0)

    def test_neighbours_do_not_cross_sites(self):
        f = Fleet(sites=2, rows=3, racks_per_row=3)
        for rack in f.rack_ids():
            for n in f.neighbour_racks(rack):
                self.assertEqual(f.site_of(n), f.site_of(rack))
                # orthogonal adjacency only
                dr = abs(f.row_of(n) - f.row_of(rack))
                dc = abs(f.col_of(n) - f.col_of(rack))
                self.assertEqual(dr + dc, 1)

    def test_tiered_rotation_is_a_permutation(self):
        f = Fleet(sites=3, rows=4, racks_per_row=4)
        rotation = f.tiered_rotation()
        self.assertEqual(sorted(rotation), f.rack_ids())
        # consecutive entries sit in different sites
        for a, b in zip(rotation, rotation[1:]):
            self.assertNotEqual(f.site_of(a), f.site_of(b))


class TestSchedulerCalm(unittest.TestCase):
    def test_budget_is_never_exceeded(self):
        for policy in ("calm" if False else "adaptive", "census"):
            s = Scheduler(SMALL, budget=3, policy=policy)
            for t in range(20):
                plan = s.plan(t)
                self.assertLessEqual(len(plan.observations), 3, msg=f"{policy} t={t}")
                s.observe(plan)

    def test_every_rack_swept_within_calm_cycle(self):
        s = Scheduler(SMALL, budget=3, policy="census")
        seen = {}
        for t in range(s.calm_cycle):
            plan = s.plan(t)
            for r in plan.racks_touched:
                seen.setdefault(r, t)
            s.observe(plan)
        self.assertEqual(sorted(seen), SMALL.rack_ids(),
                         msg="one calm cycle must cover every rack")

    def test_census_is_identical_regardless_of_adaptive_params(self):
        # The census baseline must not be silently influenced by recheck knobs.
        a = Scheduler(SMALL, budget=3, recheck_share=0.1, policy="census")
        b = Scheduler(SMALL, budget=3, recheck_share=0.9, policy="census")
        plans_a = [a.plan(t) for t in range(10)]
        plans_b = [b.plan(t) for t in range(10)]
        for pa, pb in zip(plans_a, plans_b):
            self.assertEqual(pa.observations, pb.observations)

    def test_hosts_rotate_inside_a_rack(self):
        # With budget == rack count every round touches every rack once, so
        # successive rounds must walk through all hosts of a rack.
        s = Scheduler(SMALL, budget=SMALL.total_racks, policy="census")
        hosts = set()
        for t in range(SMALL.hosts_per_rack):
            plan = s.plan(t)
            for obs in plan.observations:
                if obs.rack == 0:
                    hosts.add(obs.host)
            s.observe(plan)
        self.assertEqual(len(hosts), SMALL.hosts_per_rack)

    def test_budget_must_be_positive(self):
        with self.assertRaises(ValueError):
            Scheduler(SMALL, budget=0)

    def test_recheck_share_bounds(self):
        with self.assertRaises(ValueError):
            Scheduler(SMALL, budget=4, recheck_share=0.0)
        with self.assertRaises(ValueError):
            Scheduler(SMALL, budget=4, recheck_share=1.5)

    def test_unknown_policy_rejected(self):
        with self.assertRaises(ValueError):
            Scheduler(SMALL, budget=4, policy="nope")


class TestAdaptiveBurst(unittest.TestCase):
    def _triggering_scheduler(self, **kwargs):
        s = Scheduler(SMALL, budget=4, policy="adaptive", **kwargs)
        return s

    def test_suspicion_opens_burst_and_diverts_budget(self):
        s = self._triggering_scheduler(recheck_rounds=2)
        plan = s.plan(0)
        # mark the only rack we read as suspicious
        obs = plan.observations
        first_rack = obs[0].rack
        annotated = dataclasses.replace(
            plan,
            observations=tuple(
                dataclasses.replace(o, suspicious=(o.rack == first_rack)) for o in obs
            ),
        )
        s.observe(annotated)
        self.assertTrue(s.in_recheck)

        next_plan = s.plan(1)
        self.assertEqual(next_plan.mode, RECHECK)
        self.assertGreater(next_plan.recheck_count, 0)
        self.assertLess(next_plan.recheck_count, 4,
                        msg="a partial transfer must leave budget for the census")
        self.assertEqual(len(next_plan.observations), 4)

    def test_burst_targets_alarming_rack_and_neighbours(self):
        s = self._triggering_scheduler(recheck_rounds=2)
        plan = s.plan(0)
        rack = plan.observations[0].rack
        annotated = dataclasses.replace(
            plan,
            observations=tuple(
                dataclasses.replace(o, suspicious=(o.rack == rack)) for o in plan.observations
            ),
        )
        s.observe(annotated)
        expected = {rack} | set(SMALL.neighbour_racks(rack))
        recheck_plan = s.plan(1)
        rechecked = {o.rack for o in recheck_plan.observations[:recheck_plan.recheck_count]}
        self.assertLessEqual(rechecked, expected)
        self.assertGreater(len(rechecked), 0)

    def test_burst_expires_without_fresh_suspicion(self):
        s = self._triggering_scheduler(recheck_rounds=2, calm_hold=0)
        plan = s.plan(0)
        rack = plan.observations[0].rack
        s.observe(dataclasses.replace(
            plan,
            observations=tuple(
                dataclasses.replace(o, suspicious=(o.rack == rack)) for o in plan.observations
            ),
        ))
        # rounds 1 and 2 recheck; from round 3 the burst must be over
        self.assertEqual(s.plan(1).mode, RECHECK)
        self.assertEqual(s.plan(2).mode, RECHECK)
        self.assertEqual(s.plan(3).mode, CALM)
        self.assertFalse(s.in_recheck)

    def test_burst_length_is_hard_capped(self):
        # One burst may not run longer than ``max_recheck_streak`` rounds,
        # even when the same rack keeps alarming.  After the cap, further
        # alarms may open a *new* burst (that is intended), but no single
        # uninterrupted recheck run may exceed the cap.
        s = self._triggering_scheduler(recheck_rounds=2, calm_hold=0)
        cap = s.max_recheck_streak
        rack = s.plan(0).observations[0].rack
        longest_run = 0
        current_run = 0
        for t in range(0, 3 * cap + 4):
            p = s.plan(t)
            # re-alarm the same rack every round regardless of whether it was
            # actually sampled, so the burst has continuous evidence
            s.observe(dataclasses.replace(
                p, observations=tuple(
                    dataclasses.replace(o, suspicious=(o.rack == rack))
                    for o in p.observations)))
            if p.mode == RECHECK:
                current_run += 1
                longest_run = max(longest_run, current_run)
            else:
                current_run = 0
        self.assertLessEqual(longest_run, cap,
                             msg=f"a single burst ran {longest_run} rounds, cap={cap}")

    def test_forced_calm_hold_restores_full_census_budget(self):
        s = self._triggering_scheduler(recheck_rounds=1, calm_hold=2)
        p = s.plan(0)
        rack = p.observations[0].rack
        s.observe(dataclasses.replace(
            p, observations=tuple(
                dataclasses.replace(o, suspicious=(o.rack == rack)) for o in p.observations)))
        self.assertEqual(s.plan(1).mode, RECHECK)
        # after the 1-round burst, two forced calm rounds with the full budget
        for t in (2, 3):
            cp = s.plan(t)
            self.assertEqual(cp.mode, CALM)
            self.assertEqual(len(cp.observations), 4)
            s.observe(cp)
        self.assertEqual(s.plan(4).mode, CALM)  # cooldown over, no alarm -> calm

    def test_no_burst_without_suspicion(self):
        s = Scheduler(SMALL, budget=4, policy="adaptive")
        for t in range(30):
            p = s.plan(t)
            self.assertEqual(p.mode, CALM)
            s.observe(p)
        self.assertEqual(s.rechecks_spent, 0)
        self.assertEqual(s.bursts_started, 0)

    def test_reset_clears_burst_state(self):
        s = self._triggering_scheduler()
        p = s.plan(0)
        rack = p.observations[0].rack
        s.observe(dataclasses.replace(
            p, observations=tuple(
                dataclasses.replace(o, suspicious=(o.rack == rack)) for o in p.observations)))
        self.assertTrue(s.in_recheck)
        s.reset()
        self.assertFalse(s.in_recheck)
        self.assertEqual(s.rechecks_spent, 0)
        self.assertEqual(s.plan(0).mode, CALM)


class TestGapTracker(unittest.TestCase):
    def test_never_observed_rack_has_full_horizon_gap(self):
        g = GapTracker(Fleet(sites=1, rows=1, racks_per_row=2, hosts_per_rack=2))
        for t in range(5):
            g.record(t, 0)
            g.advance(t)
        self.assertEqual(g.report().max_gap[1], 5)

    def test_gap_counts_consecutive_rounds_without_observation(self):
        g = GapTracker(Fleet(sites=1, rows=1, racks_per_row=1, hosts_per_rack=2))
        # rack 0 observed in rounds 0..4 then not in 5,6,7 then again at 8
        for t in range(9):
            if t != 5 and t != 6 and t != 7:
                g.record(t, 0)
            g.advance(t)
        self.assertEqual(g.report().max_gap[0], 3)

    def test_opening_stretch_counts(self):
        g = GapTracker(Fleet(sites=1, rows=1, racks_per_row=1, hosts_per_rack=2))
        for t in range(6):
            if t >= 4:
                g.record(t, 0)
            g.advance(t)
        self.assertEqual(g.report().max_gap[0], 4)

    def test_advance_must_be_sequential(self):
        g = GapTracker(Fleet(sites=1, rows=1, racks_per_row=1, hosts_per_rack=1))
        with self.assertRaises(ValueError):
            g.advance(3)


class TestFaultModel(unittest.TestCase):
    def test_start_round_respected(self):
        f = FaultModel(SMALL, FaultConfig(start_round=5, seed_rack=0), seed=0)
        for t in range(5):
            self.assertEqual(f.step(t), [])
        self.assertTrue(f.step(5))
        self.assertTrue(f.infected_racks())

    def test_spread_is_monotone(self):
        f = FaultModel(SMALL, FaultConfig(start_round=1, seed_rack=0, max_spread_rounds=20), seed=2)
        previous = set()
        for t in range(1, 21):
            f.step(t)
            current = set(f.infected_racks())
            self.assertTrue(previous <= current, msg="affected racks may never un-infect")
            previous = current

    def test_first_infection_rounds_are_recorded(self):
        f = FaultModel(SMALL, FaultConfig(start_round=3, seed_rack=2), seed=0)
        for t in range(3, 15):
            f.step(t)
        for rack in f.infected_racks():
            self.assertGreaterEqual(f.rack_first_infected(rack), 3)

    def test_same_seed_same_spread(self):
        cfg = FaultConfig(start_round=1, seed_rack=0, max_spread_rounds=10)
        a = FaultModel(SMALL, cfg, seed=42)
        b = FaultModel(SMALL, cfg, seed=42)
        for t in range(1, 11):
            a.step(t)
            b.step(t)
        self.assertEqual(sorted(a.host_infected_at), sorted(b.host_infected_at))

    def test_bad_config_rejected(self):
        with self.assertRaises(ValueError):
            FaultModel(SMALL, FaultConfig(seed_rack=-1))
        with self.assertRaises(ValueError):
            FaultConfig(seed_hosts=0)
        with self.assertRaises(ValueError):
            FaultConfig(p_local=1.5)


class TestReplay(unittest.TestCase):
    def _cfg(self):
        return FaultConfig(start_round=4, seed_rack=SMALL.rack_index(0, 0, 0),
                           max_spread_rounds=12)

    def test_observation_count_equals_budget_each_round(self):
        r = run_policy(SMALL, budget=3, rounds=20, fault_config=self._cfg(),
                       policy="adaptive", seed=0)
        self.assertEqual(r.total_observations, 3 * 20)

    def test_deterministic_given_seed(self):
        args = dict(budget=3, rounds=25, fault_config=self._cfg(), seed=5)
        a = run_policy(SMALL, policy="adaptive", **args)
        b = run_policy(SMALL, policy="adaptive", **args)
        self.assertEqual(a.detection_delays, b.detection_delays)
        self.assertEqual(a.gap.max_gap, b.gap.max_gap)
        self.assertEqual(a.recheck_observations, b.recheck_observations)

    def test_census_never_diverts(self):
        r = run_policy(SMALL, budget=3, rounds=20, fault_config=self._cfg(),
                       policy="census", seed=0)
        self.assertEqual(r.recheck_observations, 0)
        self.assertEqual(r.recheck_rounds, 0)

    def test_compare_returns_both_policies(self):
        c = compare(SMALL, budget=3, rounds=20, fault_config=self._cfg(), seed=0)
        self.assertEqual(c.adaptive.policy, "adaptive")
        self.assertEqual(c.census.policy, "census")
        self.assertEqual(c.adaptive.affected_racks, c.census.affected_racks,
                         msg="same seed must yield the same fault wave")
        summary = c.summary()
        self.assertIn("max_gap_per_rack", summary["adaptive"])
        self.assertEqual(len(summary["adaptive"]["max_gap_per_rack"]), SMALL.total_racks)

    def test_every_rack_reports_a_gap(self):
        c = compare(SMALL, budget=3, rounds=20, fault_config=self._cfg(), seed=0)
        for policy_result in (c.adaptive, c.census):
            self.assertEqual(set(policy_result.gap.max_gap), set(SMALL.rack_ids()))
            for gap in policy_result.gap.max_gap.values():
                self.assertGreaterEqual(gap, 0)

    def test_round_zero_parameters_rejected(self):
        with self.assertRaises(ValueError):
            run_policy(SMALL, budget=3, rounds=0, fault_config=self._cfg(),
                       policy="adaptive")


class TestCli(unittest.TestCase):
    def test_parser_defaults(self):
        args = build_parser().parse_args([])
        self.assertEqual(args.budget, 16)
        self.assertEqual(args.rounds, 80)

    def test_run_builds_comparison(self):
        args = build_parser().parse_args(
            ["--sites", "2", "--rows", "2", "--racks-per-row", "2",
             "--hosts-per-rack", "3", "--budget", "3", "--rounds", "20",
             "--seed", "1"]
        )
        c = run(args)
        self.assertEqual(c.fleet.total_racks, 8)

    def test_markdown_has_all_racks_and_their_gaps(self):
        args = build_parser().parse_args(
            ["--sites", "2", "--rows", "2", "--racks-per-row", "2",
             "--hosts-per-rack", "3", "--budget", "3", "--rounds", "25",
             "--seed", "1"]
        )
        c = run(args)
        markdown = render_markdown(c)
        self.assertIn("longest unobserved gap", markdown)
        for rack in c.fleet.rack_ids():
            self.assertIn(f"| {rack} (", markdown)
        self.assertIn("Verdict", markdown)

    def test_json_and_markdown_files_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            json_path = os.path.join(tmp, "out", "run.json")
            md_path = os.path.join(tmp, "out", "run.md")
            code = main([
                "--sites", "2", "--rows", "2", "--racks-per-row", "2",
                "--hosts-per-rack", "3", "--budget", "3", "--rounds", "20",
                "--seed", "1", "--quiet",
                "--json", json_path, "--markdown", md_path,
            ])
            self.assertEqual(code, 0)
            with open(json_path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(data["fleet"]["total_racks"], 8)
            self.assertIn("adaptive", data)
            self.assertIn("census", data)
            with open(md_path, encoding="utf-8") as fh:
                self.assertIn("Policy comparison", fh.read())

    def test_bad_arguments_exit_nonzero(self):
        with self.assertRaises(SystemExit) as ctx:
            main(["--budget", "0"])
        self.assertNotEqual(ctx.exception.code, 0)


class TestSchedulerInvariants(unittest.TestCase):
    """Invariants that must hold for every policy, fleet size and budget."""

    def test_recheck_never_replaces_census_completely(self):
        for budget in (2, 3, 5, 8, 16):
            for share in (0.1, 0.5, 0.9):
                s = Scheduler(SMALL, budget=budget, policy="adaptive",
                              recheck_share=share, recheck_rounds=2)
                p = s.plan(0)
                rack = p.observations[0].rack
                s.observe(dataclasses.replace(
                    p, observations=tuple(
                        dataclasses.replace(o, suspicious=o.rack == rack)
                        for o in p.observations)))
                rp = s.plan(1)
                if budget > 1:
                    self.assertGreater(
                        len(rp.observations) - rp.recheck_count, 0,
                        msg=f"budget={budget} share={share} starved the census")

    def test_total_observations_per_round_is_exactly_budget(self):
        for policy in ("adaptive", "census"):
            s = Scheduler(SMALL, budget=5, policy=policy, recheck_rounds=1, calm_hold=1)
            for t in range(40):
                p = s.plan(t)
                self.assertEqual(len(p.observations), 5)
                # fire an alarm at round 3 to exercise the burst path
                s.observe(dataclasses.replace(
                    p, observations=tuple(
                        dataclasses.replace(o, suspicious=(t == 3 and o.rack == 0))
                        for o in p.observations)))

    def test_gap_bound_grows_only_with_shrinking_sweep(self):
        # The worst gap under adaptation must stay within the bound of a
        # census running at the reduced sweep budget.
        s = Scheduler(SMALL, budget=4, policy="adaptive", recheck_share=0.5, recheck_rounds=2)
        gaps = GapTracker(SMALL)
        # force a permanent alarm so every round is a recheck round
        for t in range(30):
            p = s.plan(t)
            s.observe(dataclasses.replace(
                p, observations=tuple(dataclasses.replace(o, suspicious=o.rack == 0)
                                      for o in p.observations)))
            for obs in p.observations:
                gaps.record(t, obs.rack)
            gaps.advance(t)
        # sweep budget is 2 of 4 -> at most ceil(8/2)=4 rounds blind
        self.assertLessEqual(gaps.report().max_gap[7], 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
