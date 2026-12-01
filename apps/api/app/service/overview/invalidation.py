"""Process-local invalidation signal for the overview aggregation cache.

The overview cache is a short-lived, process-local optimization: writes that
change its inputs bump one generation counter instead of reaching into the
service. A reader compares the generation it cached under and drops every entry
when they differ, so the next read observes the write without any cross-module
subscription bookkeeping.
"""

from __future__ import annotations


class TargetOverviewInvalidator:
    """One monotonically increasing generation shared by writers and the cache."""

    def __init__(self) -> None:
        """Start at generation zero with no invalidations."""
        self._generation = 0

    @property
    def generation(self) -> int:
        """Return the current generation; it only moves forward."""
        return self._generation

    def bump(self) -> None:
        """Record that an input write happened and cached results are stale."""
        self._generation += 1
