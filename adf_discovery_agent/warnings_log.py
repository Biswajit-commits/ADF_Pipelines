"""Collects scan warnings so a single bad object never stops the scan."""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass

log = logging.getLogger("adf_discovery_agent")

WARNING_COLUMNS = ["object_type", "object_name", "pipeline_name", "message"]


@dataclass(frozen=True)
class ScanWarning:
    """One row of warnings.csv."""

    object_type: str
    object_name: str
    pipeline_name: str
    message: str


class WarningsLog:
    """Ordered, de-duplicated collection of scan warnings."""

    def __init__(self) -> None:
        self._items: list[ScanWarning] = []
        self._seen: set[ScanWarning] = set()

    def add(self, object_type: str, object_name: str, message: str, pipeline_name: str = "") -> None:
        """Record a warning (exact duplicates are ignored) and log it."""
        w = ScanWarning(object_type, str(object_name), str(pipeline_name or ""), message)
        if w in self._seen:
            return
        self._seen.add(w)
        self._items.append(w)
        log.warning("%s %s: %s", object_type, object_name, message)

    @property
    def items(self) -> list[ScanWarning]:
        """All warnings in the order they were raised."""
        return list(self._items)

    def rows(self) -> list[dict[str, str]]:
        """Warnings as dictionaries keyed by WARNING_COLUMNS."""
        return [asdict(w) for w in self._items]

    def __len__(self) -> int:
        return len(self._items)
