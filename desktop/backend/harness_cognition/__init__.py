"""L6-F Cognition, Multi-Objective Review, Co-Creation Design Locks & Benchmark package.

Task 1A exports (`design_locks.py` public symbols only; Task 3 will consolidate all L6-F exports).
"""
from __future__ import annotations

from desktop.backend.harness_cognition.design_locks import (
    ALLOWED_DIFF_KINDS,
    ALLOWED_LOCK_KINDS,
    DESIGN_LOCKS_REV,
    HumanDesignLockStore,
    PlannerPreferenceStore,
    compute_human_edit_diff,
    rebalance_unlocked_parcels_around_locks,
)

__all__ = [
    "ALLOWED_DIFF_KINDS",
    "ALLOWED_LOCK_KINDS",
    "DESIGN_LOCKS_REV",
    "HumanDesignLockStore",
    "PlannerPreferenceStore",
    "compute_human_edit_diff",
    "rebalance_unlocked_parcels_around_locks",
]
