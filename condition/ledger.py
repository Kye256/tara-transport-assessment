"""What rating costs: an append-only JSON-lines file, and a US dollar cap checked before money is spent."""

from __future__ import annotations

import fcntl
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class CapExceeded(RuntimeError):
    """Reserving a run's ceiling would take committed spending past the cap."""


class Ledger:
    """Reservations and actual costs, one JSON object a line, never rewritten.

    A run is reserved at its cost ceiling before it is sent and settled at its actual cost when its
    results are in. ``committed_usd`` counts each run once: the actual cost when known, else the
    reservation.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def entries(self) -> list[dict[str, Any]]:
        """Every entry, oldest first. An absent file is an empty ledger."""
        if not self.path.exists():
            return []
        with open(self.path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def committed_usd(self) -> float:
        """What the runs in the ledger cost or may still cost, in US dollars."""
        reserved: dict[str, float] = {}
        actual: dict[str, float] = {}
        for e in self.entries():
            (actual if e["kind"] == "actual" else reserved)[e["run_id"]] = float(e["usd"])
        return sum(actual.get(run_id, usd) for run_id, usd in reserved.items()) + sum(
            usd for run_id, usd in actual.items() if run_id not in reserved)

    @contextmanager
    def _alone(self) -> Iterator[None]:
        """Hold the ledger, so that two runs started together take turns to check the cap and write."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)  # let go when the file closes, also if the run is killed
            yield

    def _append(self, kind: str, run_id: str, usd: float, **more: Any) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"kind": kind, "run_id": run_id, "usd": round(float(usd), 6),
                 "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), **more}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    def reserve(self, run_id: str, ceiling_usd: float, cap_usd: float, **more: Any) -> None:
        """Reserve a run's ceiling. Raises CapExceeded, writing nothing, if it would pass the cap.

        Raises ValueError for a run id the ledger has already seen, so no run is reserved twice.
        """
        with self._alone():
            if any(e["run_id"] == run_id for e in self.entries()):
                raise ValueError(f"run {run_id} is already in {self.path}; choose another run id")
            committed = self.committed_usd()
            if committed + ceiling_usd > cap_usd:
                raise CapExceeded(f"run {run_id} could cost up to ${ceiling_usd:.2f}; ${committed:.2f} is already "
                                  f"committed in {self.path}; together that passes the cap of ${cap_usd:.2f}")
            self._append("reserved", run_id, ceiling_usd, cap_usd=cap_usd, **more)

    def settle(self, run_id: str, actual_usd: float, **more: Any) -> None:
        """Record what a run actually cost; from now on it counts instead of the reservation."""
        self._append("actual", run_id, actual_usd, **more)
