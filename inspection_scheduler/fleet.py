"""Fleet geometry and hierarchical topology.

The fleet is a four-level hierarchy::

    site -> row -> rack -> host

Everything else in the package works off this geometry.  Racks are the unit
of coverage accounting; hosts are the unit of budget consumption.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, List, Tuple


@dataclass(frozen=True)
class Fleet:
    """Immutable fleet geometry.

    Defaults model a mid-sized fleet: 3 sites x 4 rows x 4 racks x 8 hosts
    = 48 racks / 384 hosts.
    """

    sites: int = 3
    rows: int = 4
    racks_per_row: int = 4
    hosts_per_rack: int = 8

    def __post_init__(self) -> None:
        for name in ("sites", "rows", "racks_per_row", "hosts_per_rack"):
            value = getattr(self, name)
            if value <= 0:
                raise ValueError(f"Fleet.{name} must be positive, got {value}")

    # -- basic counts -----------------------------------------------------

    @property
    def total_racks(self) -> int:
        return self.sites * self.rows * self.racks_per_row

    @property
    def total_hosts(self) -> int:
        return self.total_racks * self.hosts_per_rack

    # -- coordinate helpers ----------------------------------------------

    def rack_index(self, site: int, row: int, col: int) -> int:
        if not (0 <= site < self.sites):
            raise ValueError(f"site {site} out of range")
        if not (0 <= row < self.rows):
            raise ValueError(f"row {row} out of range")
        if not (0 <= col < self.racks_per_row):
            raise ValueError(f"col {col} out of range")
        return (site * self.rows + row) * self.racks_per_row + col

    def coords(self, rack: int) -> Tuple[int, int, int]:
        if not (0 <= rack < self.total_racks):
            raise ValueError(f"rack {rack} out of range")
        site, rem = divmod(rack, self.rows * self.racks_per_row)
        row, col = divmod(rem, self.racks_per_row)
        return site, row, col

    def site_of(self, rack: int) -> int:
        return self.coords(rack)[0]

    def row_of(self, rack: int) -> int:
        return self.coords(rack)[1]

    def col_of(self, rack: int) -> int:
        return self.coords(rack)[2]

    def rack_ids(self) -> List[int]:
        return list(range(self.total_racks))

    def racks_in_site(self, site: int) -> List[int]:
        if not (0 <= site < self.sites):
            raise ValueError(f"site {site} out of range")
        start = site * self.rows * self.racks_per_row
        return list(range(start, start + self.rows * self.racks_per_row))

    # -- topology ---------------------------------------------------------

    def neighbour_racks(self, rack: int) -> List[int]:
        """Orthogonal lattice neighbours of ``rack`` inside its site.

        A rack sits on a (row, col) grid within a site.  Faults are assumed to
        propagate through shared row power/network (horizontal) and through
        shared site infrastructure (vertical), so the neighbourhood is the
        four orthogonal neighbours.  Edges do not cross site boundaries.
        """
        site, row, col = self.coords(rack)
        out: List[int] = []
        for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            rr, cc = row + dr, col + dc
            if 0 <= rr < self.rows and 0 <= cc < self.racks_per_row:
                out.append(self.rack_index(site, rr, cc))
        return out

    def tiered_rotation(self) -> List[int]:
        """A rack permutation that interleaves tiers.

        Consecutive entries are in *different sites*; every ``sites`` entries
        move to a different row.  Taking a contiguous run of ``k`` entries
        therefore touches many sites/rows instead of exhausting one site first,
        which is what makes partial sweeps at a reduced budget still
        geographically balanced.
        """
        order: List[int] = []
        per_site = self.rows * self.racks_per_row
        for k in range(per_site):
            row = k % self.rows
            col = k // self.rows
            for site in range(self.sites):
                order.append(self.rack_index(site, row, col))
        return order

    def describe(self) -> dict:
        return {
            "sites": self.sites,
            "rows": self.rows,
            "racks_per_row": self.racks_per_row,
            "hosts_per_rack": self.hosts_per_rack,
            "total_racks": self.total_racks,
            "total_hosts": self.total_hosts,
        }

    def __iter__(self) -> Iterator[Tuple[int, int, int]]:
        for site in range(self.sites):
            for row in range(self.rows):
                for col in range(self.racks_per_row):
                    yield site, row, col
