"""Metrics export (M12-0): Prometheus-format counters and gauges.

Read-only — scans the namespace and produces metrics from journal state.
No daemon, no port — the caller (CLI, server, or an external scraper)
invokes `export_metrics(runs_dir)` and gets the text.
"""

import json
import os

from ledger import verify_chain


def export_metrics(runs_dir: str) -> str:
    """Produce Prometheus-format metrics from the namespace."""
    lines = []
    runs = {}  # run_id -> latest outcome
    total_runs = 0
    total_effects = 0
    total_denials = 0
    total_claims = {"verified": 0, "rejected": 0, "quarantined": 0}
    total_model_turns = 0
    cached_turns = 0
    tokens_in = 0
    tokens_out = 0
    journal_count = 0
    journal_bytes = 0

    for root, dirs, files in os.walk(runs_dir):
        dirs[:] = [d for d in dirs
                   if d not in ("workspace", "artifacts", "artifact-store")]
        for name in sorted(files):
            if not name.endswith(".jsonl"):
                continue
            path = os.path.join(root, name)
            journal_count += 1
            journal_bytes += os.path.getsize(path)
            rel = os.path.relpath(path, runs_dir)
            try:
                with open(path) as f:
                    records = [json.loads(line)
                               for line in f if line.strip()]
            except (json.JSONDecodeError, OSError):
                continue
            for rec in records:
                rtype = rec["type"]
                p = rec.get("payload", {})
                if rtype == "run.started":
                    total_runs += 1
                elif rtype == "effect.executed":
                    total_effects += 1
                elif rtype == "intent.denied":
                    total_denials += 1
                elif rtype == "model.turn":
                    total_model_turns += 1
                    if p.get("cached"):
                        cached_turns += 1
                elif rtype == "claim.verdict":
                    v = p.get("verdict", "unknown")
                    if v in total_claims:
                        total_claims[v] += 1
                if rtype == "sched.completed":
                    runs[p.get("run_id", "?")] = p
                    tokens_in += int(p.get("tokens_in") or 0)
                    tokens_out += int(p.get("tokens_out") or 0)

    outcome_counts = {}
    for p in runs.values():
        o = p.get("outcome", "unknown")
        outcome_counts[o] = outcome_counts.get(o, 0) + 1

    def gauge(name, desc, value):
        """Emit a Prometheus gauge metric line."""
        lines.append(f"# HELP {name} {desc}")
        lines.append(f"# TYPE {name} gauge")
        lines.append(f"{name} {value}")

        """Emit a Prometheus counter metric line."""
    def counter(name, desc, value):
        lines.append(f"# HELP {name} {desc}")
        lines.append(f"# TYPE {name} counter")
        lines.append(f"{name} {value}")

    counter("harnessos_runs_total", "Total runs executed", total_runs)
    counter("harnessos_effects_total", "Total effects executed",
            total_effects)
    counter("harnessos_denials_total", "Total intents denied", total_denials)
    counter("harnessos_model_turns_total", "Total model turns",
            total_model_turns)
    counter("harnessos_cache_hits_total",
            "Model turns served from cache", cached_turns)
    counter("harnessos_tokens_input_total", "Total input tokens", tokens_in)
    counter("harnessos_tokens_output_total", "Total output tokens",
            tokens_out)
    counter("harnessos_claims_verified_total",
            "Claims verified", total_claims["verified"])
    counter("harnessos_claims_rejected_total",
            "Claims rejected", total_claims["rejected"])
    counter("harnessos_claims_quarantined_total",
            "Claims quarantined", total_claims["quarantined"])
    gauge("harnessos_journals", "Number of journal files", journal_count)
    gauge("harnessos_journal_bytes", "Total journal bytes", journal_bytes)

    for outcome, count in sorted(outcome_counts.items()):
        safe = outcome.replace("-", "_").replace(" ", "_")
        lines.append(f'harnessos_runs_by_outcome{{outcome="{safe}"}} {count}')

    return "\n".join(lines) + "\n"
