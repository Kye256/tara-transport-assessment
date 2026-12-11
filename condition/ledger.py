"""What rating has cost: one JSON line per event, and a cap that is checked before money is spent."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class CapExceeded(RuntimeError):
    """Spending the estimate would pass the cap."""


class Ledger:
    """An append-only file of reservations and actual costs, in US dollars."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def entries(self) -> list[dict]:
        """Every line of the ledger, oldest first."""
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def committed_usd(self) -> float:
        """Per run, the actual cost when known and the reserved ceiling when not, added up."""
        runs: dict[str, dict] = {}
        for e in self.entries():
            runs.setdefault(e["run_id"], {})[e["kind"]] = e["usd"]
        return sum(r["actual"] if "actual" in r else r.get("reserved", 0.0) for r in runs.values())

    def _write(self, kind: str, run_id: str, usd: float, **more) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": kind,
                 "run_id": run_id, "usd": round(float(usd), 6), **more}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    def reserve(self, run_id: str, ceiling_usd: float, cap_usd: float, **more) -> None:
        """Record the most a run can cost, or raise CapExceeded and record nothing."""
        if any(e["run_id"] == run_id for e in self.entries()):
            raise ValueError(f"run {run_id} is already in the ledger")
        already = self.committed_usd()
        if already + ceiling_usd > cap_usd + 1e-9:
            raise CapExceeded(f"run {run_id} could cost ${ceiling_usd:.2f}; ${already:.2f} is already committed; "
                              f"the cap is ${cap_usd:.2f}")
        self._write("reserved", run_id, ceiling_usd, cap_usd=cap_usd, **more)

    def settle(self, run_id: str, actual_usd: float, **more) -> None:
        """Record what a run did cost. It replaces the run's reservation in the total."""
        self._write("actual", run_id, actual_usd, **more)
