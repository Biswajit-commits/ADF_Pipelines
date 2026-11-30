"""Collects scan warnings for warnings.csv."""

from __future__ import annotations

import logging
from collections import Counter

log = logging.getLogger("adf_discovery_agent")


class WarningsLog:
    """Ordered, de-duplicated collection of warnings."""

    def __init__(self) -> None:
        """Create an empty log."""
        self.rows: list[dict[str, str]] = []
        self._seen: set[tuple[str, str, str, str]] = set()

    def add(self, object_type: str, object_name: str, message: str, pipeline_name: str = "") -> None:
        """Record a warning once and log it."""
        key = (object_type, object_name, pipeline_name, message)
        if key in self._seen:
            return
        self._seen.add(key)
        self.rows.append({"object_type": object_type, "object_name": object_name,
                          "pipeline_name": pipeline_name, "message": message})
        log.warning("%s %s: %s", object_type, object_name, message)

    def by_type(self) -> Counter:
        """Return warning counts per object_type."""
        return Counter(r["object_type"] for r in self.rows)

    def __len__(self) -> int:
        """Number of warnings."""
        return len(self.rows)
