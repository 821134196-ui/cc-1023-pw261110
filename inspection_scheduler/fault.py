"""Synthetic failure model for the replay benchmark.

A fault starts as a small group of machines on a single rack and spreads
along the rack lattice: horizontally through the shared row (power/network)
and vertically through site infrastructure.  Spreading is host-level, so a
rack is "affected" as soon as any one of its hosts is faulty.

The model is deliberately simple and deterministic-per-seed: it exists to
produce a reproducible wave of newly affected racks, not to be a physically
faithful failure simulator.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

from .fleet import Fleet

HostRef = Tuple[int, int]  # (rack, host)


@dataclass
class FaultConfig:
    start_round: int = 10
    seed_rack: int = 0
    seed_hosts: int = 3
    # per-step probability that one infected host infects another host on the
    # same rack / a host on an orthogonally adjacent rack
    p_local: float = 0.30
    p_rack: float = 0.22
    # spreading stops after this many rounds (fault saturates)
    max_spread_rounds: int = 30

    def __post_init__(self) -> None:
        if not (0.0 <= self.p_local <= 1.0):
            raise ValueError("p_local must be in [0, 1]")
        if not (0.0 <= self.p_rack <= 1.0):
            raise ValueError("p_rack must be in [0, 1]")
        if self.seed_hosts <= 0:
            raise ValueError("seed_hosts must be > 0")
        if self.start_round < 0:
            raise ValueError("start_round must be >= 0")


class FaultModel:
    """Host-level infection that spreads outward from a seed rack."""

    def __init__(self, fleet: Fleet, config: FaultConfig, seed: int = 0) -> None:
        self.fleet = fleet
        self.config = config
        self.rng = random.Random(seed)
        if not (0 <= config.seed_rack < fleet.total_racks):
            raise ValueError(f"seed_rack {config.seed_rack} out of range")
        if config.seed_hosts > fleet.hosts_per_rack:
            raise ValueError("seed_hosts exceeds hosts_per_rack")

        self._infected: Set[HostRef] = set()
        self.host_infected_at: Dict[HostRef, int] = {}
        self.rack_infected_at: Dict[int, int] = {}
        self._seeded = False
        self._spread_until = config.start_round + config.max_spread_rounds

    # -- queries ----------------------------------------------------------

    def is_infected(self, rack: int, host: int) -> bool:
        return (rack, host) in self._infected

    def infected_racks(self) -> List[int]:
        return sorted(self.rack_infected_at)

    def rack_first_infected(self, rack: int) -> Optional[int]:
        return self.rack_infected_at.get(rack)

    # -- evolution -----------------------------------------------------

    def step(self, round_index: int) -> List[int]:
        """Advance the fault to ``round_index``.

        Returns the racks that became affected in this step (possibly empty).
        """
        newly_affected: List[int] = []
        if round_index < self.config.start_round:
            return newly_affected

        if not self._seeded:
            self._seeded = True
            hosts = self.rng.sample(
                range(self.fleet.hosts_per_rack), self.config.seed_hosts
            )
            for host in hosts:
                self._infect(self.config.seed_rack, host, round_index, newly_affected)
            return newly_affected  # seed only takes effect this round

        if round_index >= self._spread_until:
            return newly_affected

        # Snapshot so a host infected this round only spreads next round.
        sources = list(self._infected)
        for rack, host in sources:
            for other in range(self.fleet.hosts_per_rack):
                if other != host and (rack, other) not in self._infected:
                    if self.rng.random() < self.config.p_local:
                        self._infect(rack, other, round_index, newly_affected)
            for nrack in self.fleet.neighbour_racks(rack):
                candidates = [
                    h
                    for h in range(self.fleet.hosts_per_rack)
                    if (nrack, h) not in self._infected
                ]
                if not candidates:
                    continue
                if self.rng.random() < self.config.p_rack:
                    self._infect(nrack, self.rng.choice(candidates), round_index, newly_affected)
        return sorted(set(newly_affected))

    def _infect(
        self, rack: int, host: int, round_index: int, newly_affected: List[int]
    ) -> None:
        if (rack, host) in self._infected:
            return
        self._infected.add((rack, host))
        self.host_infected_at[(rack, host)] = round_index
        if rack not in self.rack_infected_at:
            self.rack_infected_at[rack] = round_index
            newly_affected.append(rack)

    # -- convenience ------------------------------------------------------

    def seed_rack_id(self) -> int:
        return self.config.seed_rack
