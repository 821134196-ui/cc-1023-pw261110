"""Budgeted inspection scheduler for a growing multi-rack fleet.

See :mod:`inspection_scheduler.scheduler` for the scheduling policy,
:mod:`inspection_scheduler.replay` for the fault-spread comparison, and
:mod:`inspection_scheduler.cli` for the runnable report.
"""

from .fault import FaultConfig, FaultModel
from .fleet import Fleet
from .replay import Comparison, PolicyResult, compare, run_policy
from .scheduler import (
    CALM,
    RECHECK,
    GapReport,
    GapTracker,
    Observation,
    Plan,
    RackLedger,
    Scheduler,
)

__all__ = [
    "CALM",
    "RECHECK",
    "Comparison",
    "FaultConfig",
    "FaultModel",
    "Fleet",
    "GapReport",
    "GapTracker",
    "Observation",
    "Plan",
    "PolicyResult",
    "RackLedger",
    "Scheduler",
    "compare",
    "run_policy",
]

__version__ = "1.0.0"
