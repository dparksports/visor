"""The benchmark harness (M7-5): standard tasks, naive vs optimized, with a
regression gate against a committed baseline. Deterministic end to end.
"""

import json
import os

from learning import cost_curve
from profiler import prefix_share, profile_journal


def check_regression(latest: dict, baseline: dict, tolerance: float = 0.1):
    """Fail when any task's optimized token cost regresses vs baseline by
    more than the tolerance (relative)."""
    regressions = []
    for task, base in baseline.items():
        cur = latest.get(task)
        if cur is None:
            continue
        if cur > base * (1 + tolerance):
            regressions.append(f"{task}: {cur} > {base} (+{tolerance:.0%})")
    if regressions:
        raise AssertionError("cost regression: " + "; ".join(regressions))


def save_baseline(report: dict, path: str) -> None:
    baseline = {task: data["optimized_tokens"]
                for task, data in report.items()}
    with open(path, "w") as f:
        json.dump(baseline, f, indent=1, sort_keys=True)
