"""The OS tax (SPEC v3, M51): the cost of governance, measured.

An agent OS must justify its overhead against a bare agent loop on the
same hardware. This module measures the three recurring taxes —
  journal append (fsync mode and window mode),
  monitor decision,
  record bytes on disk (flash wear is bytes written)
— and returns them as a dict. Numbers, not prose; the committed baseline
lives in EDGE-EVALUATION.md and the gate is a regression threshold, same
discipline as the M7 cost-curve gate.

Timing on a dev host is indicative, not authoritative; the edge numbers
come from running this on the target SoC.
"""

import statistics
import time

from ledger import Ledger
from monitor import decide
from protocol import RUN_STARTED


def measure(n: int = 200, window_ms: float = 50.0) -> dict:
    import os
    import tempfile
    tmp = tempfile.TemporaryDirectory()
    results = {}
    try:
        # append tax, both durability modes
        for mode, dur in (("fsync", "fsync"), ("window", "window")):
            path = os.path.join(tmp.name, f"{mode}.jsonl")
            led = Ledger(path, durability=dur, window_ms=window_ms).open()
            start = time.perf_counter()
            for i in range(n):
                led.append(RUN_STARTED,
                           {"run_id": f"tax-{i}", "goal": "measure",
                            "capabilities": {"allow_commands": ["echo"]}})
            elapsed = time.perf_counter() - start
            led.flush()
            led.close()
            with open(path, "rb") as f:
                bytes_written = len(f.read())
            results[f"append_us_{mode}"] = round(elapsed / n * 1e6, 2)
            results[f"record_bytes_{mode}"] = round(bytes_written / n, 1)
            results[f"appends_per_s_{mode}"] = round(n / elapsed, 1)
        # decision tax: a representative intent, median over n
        intent = {"kind": "run_command", "argv": ["echo", "hi"]}
        caps = {"allow_commands": ["echo"], "allow_read_paths": ["/tmp"],
                "allow_domains": ["example.com"]}
        times = []
        for _ in range(n):
            t0 = time.perf_counter()
            decide(intent, caps)
            times.append(time.perf_counter() - t0)
        results["decision_us"] = round(
            statistics.median(times) * 1e6, 3)
        results["samples"] = n
        return results
    finally:
        tmp.cleanup()
