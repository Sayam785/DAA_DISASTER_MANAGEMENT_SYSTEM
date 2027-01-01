"""Max-heap Priority Queue (via tuple negation over heapq) with lazy deletion."""

from __future__ import annotations

import heapq
from datetime import datetime
from typing import Any


class DisasterPriorityQueue:
    """Orders active disasters by: Emergency flag > Severity (1-10) > Older report timestamp > ID."""

    def __init__(self) -> None:
        self._heap: list[list[Any]] = []
        self._entry_finder: dict[int, list[Any]] = {}
        self._REMOVED = "<REMOVED>"

    @staticmethod
    def _sort_key(disaster: dict[str, Any]) -> tuple[int, int, float, int]:
        ts = disaster.get("timestamp_epoch")
        if ts is None:
            raw = disaster.get("timestamp")
            if isinstance(raw, datetime):
                ts = raw.timestamp()
            elif isinstance(raw, str):
                try:
                    ts = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").timestamp()
                except ValueError:
                    ts = 0.0
            else:
                ts = 0.0
        emg = 1 if disaster.get("is_emergency") else 0
        return (-emg, -int(disaster.get("severity", 1)), float(ts), int(disaster["id"]))

    def push(self, disaster: dict[str, Any]) -> None:
        did = int(disaster["id"])
        if did in self._entry_finder:
            self.remove(did)
        entry = [*self._sort_key(disaster), disaster]
        self._entry_finder[did] = entry
        heapq.heappush(self._heap, entry)

    def remove(self, disaster_id: int) -> None:
        entry = self._entry_finder.pop(int(disaster_id), None)
        if entry is not None:
            entry[-1] = self._REMOVED

    def pop(self) -> dict[str, Any]:
        while self._heap:
            *_, item = heapq.heappop(self._heap)
            if item != self._REMOVED:
                self._entry_finder.pop(int(item["id"]), None)
                return item
        raise IndexError("Priority queue is empty.")

    def peek(self) -> dict[str, Any] | None:
        for entry in self._heap:
            if entry[-1] != self._REMOVED:
                return entry[-1]
        return None

    def get_ordered_list(self) -> list[dict[str, Any]]:
        """Return active disasters ordered by heap extraction without mutating internal heap."""
        active = [entry for entry in self._heap if entry[-1] != self._REMOVED]
        active.sort(key=lambda e: tuple(e[:4]))
        return [entry[-1] for entry in active]

    def size(self) -> int:
        return len(self._entry_finder)

    def __len__(self) -> int:
        return self.size()
