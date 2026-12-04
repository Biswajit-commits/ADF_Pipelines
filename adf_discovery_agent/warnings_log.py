"""Collects scan warnings for warnings.csv.

Purpose
    Provides one shared place where every module records problems found during a scan,
    such as unparseable files, missing references or unknown activity types.

How it fits in
    __main__.run_scan() creates a single WarningsLog and passes it to the loader, resolver,
    inventory, fingerprint and config table modules. At the end, its rows are written to
    warnings.csv and summarised in all reports.

Design note
    The agent must never stop because of one bad object, so problems are recorded here
    instead of raising exceptions.
"""

from __future__ import annotations

import logging
from collections import Counter

log = logging.getLogger("adf_discovery_agent")


class WarningsLog:
    """Ordered, de-duplicated collection of scan warnings.

    Each warning is stored as a dict with the warnings.csv columns:
    object_type, object_name, pipeline_name and message.

    Warnings keep the order in which they were first raised, so warnings.csv reads
    in the same order as the scan.
    """

    def __init__(self) -> None:
        """Create an empty warnings log."""
        self.rows: list[dict[str, str]] = []

        # Keys of warnings already recorded; used to suppress exact duplicates.
        self._seen: set[tuple[str, str, str, str]] = set()

    def add(self, object_type: str, object_name: str, message: str, pipeline_name: str = "") -> None:
        """Record a warning once and also write it to the log.

        Args:
            object_type: Kind of object the warning is about (pipeline, activity, dataset,
                linkedService, trigger, integrationRuntime, dataflow or file).
            object_name: Name of the object, or a file path for file-level problems.
            message: Plain-language description of the problem.
            pipeline_name: Owning pipeline when the warning concerns an activity.

        Side effects:
            Appends to ``rows`` and emits a WARNING log message. A warning with exactly the
            same four values is ignored, because the same missing reference can be met many
            times during one scan.
        """
        key = (object_type, object_name, pipeline_name, message)
        if key in self._seen:
            return
        self._seen.add(key)
        self.rows.append({"object_type": object_type, "object_name": object_name,
                          "pipeline_name": pipeline_name, "message": message})
        log.warning("%s %s: %s", object_type, object_name, message)

    def by_type(self) -> Counter:
        """Return the number of warnings per object_type.

        Returns:
            A Counter mapping object_type to its warning count.
        """
        return Counter(r["object_type"] for r in self.rows)

    def __len__(self) -> int:
        """Return the total number of recorded warnings."""
        return len(self.rows)
