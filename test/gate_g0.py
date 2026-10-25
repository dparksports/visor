#!/usr/bin/env python3
"""Gate G0 assertions — the exit criterion as code.

Reads build/metrics.json (produced by scripts/boot_test.py) and enforces the
budgets that make the boot leg worth having. Exit 0/1/2 per the house
contract; CI gates on this, not on boot_test alone (a slow-but-passing boot
is a regression).
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
METRICS = os.path.join(ROOT, "build", "metrics.json")

# Budgets (v1.1): tighten over time, never loosen without a PROGRESS.md entry.
# 8 s (was 5 s): shared-runner WHPX jitter observed at 5.06 s with the rig
# steady at ~1.0 s — the budget exists to catch product regressions, not
# runner noise. Rig/ubuntu numbers are the trendline to watch.
BOOT_MARKER_BUDGET_S = 8.0     # kernel-to-marker; rig does 1.0 (hardened)
IN_USE_BUDGET_MB = 120.0       # (total - available) at marker; rig: ~31


def main() -> int:
    if not os.path.exists(METRICS):
        print("gate_g0: metrics.json missing — run boot_test.py first",
              file=sys.stderr)
        return 2
    with open(METRICS) as f:
        m = json.load(f)

    failures = []
    if not m.get("boot_ok"):
        failures.append("boot_ok is false")
    if not m.get("poweroff_seen"):
        failures.append("poweroff not clean")
    up = m.get("uptime_s")
    if up is None:
        failures.append("uptime not parsed")
    elif up > BOOT_MARKER_BUDGET_S:
        failures.append(f"uptime {up}s > {BOOT_MARKER_BUDGET_S}s budget")
    total = m.get("mem_total_kb")
    avail = m.get("mem_available_kb")
    if total and avail:
        in_use_mb = (total - avail) / 1024
        if in_use_mb > IN_USE_BUDGET_MB:
            failures.append(
                f"in-use {in_use_mb:.1f} MiB > {IN_USE_BUDGET_MB} MiB budget")
        else:
            print(f"gate_g0: in-use {in_use_mb:.1f} MiB (budget "
                  f"{IN_USE_BUDGET_MB} MiB)")
    else:
        failures.append("memory fields missing")

    if failures:
        for f_ in failures:
            print(f"gate_g0: FAIL — {f_}", file=sys.stderr)
        return 2
    print("GATE G0: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
