"""Doctor and stats (M8-4): the operator's complete view. Read-only."""

import json
import os
import shutil

from ledger import ChainError, verify_chain


def _load(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def run_doctor(runs_dir: str) -> list:
    """Returns a list of failure strings; empty = healthy. Read-only."""
    failures = []
    journals = []
    for root, dirs, files in os.walk(runs_dir):
        dirs[:] = [d for d in dirs if d not in ("workspace", "artifacts",
                                                "artifact-store")]
        for name in files:
            if name.endswith(".jsonl") and ("journal" in name or
                                            "registry" in name):
                journals.append(os.path.join(root, name))
    for path in sorted(journals):
        try:
            with open(path) as f:
                records = [json.loads(line) for line in f if line.strip()]
            verify_chain(records)
            print(f"PASS {path} ({len(records)} records)")
        except ChainError as e:
            failures.append(f"{path}: {e}")
            print(f"FAIL {path}: {e}")
        except json.JSONDecodeError as e:
            failures.append(f"{path}: unparseable line ({e})")
            print(f"FAIL {path}: unparseable line")
    adir = os.path.join(runs_dir, "approvals")
    if os.path.isdir(adir):
        for name in sorted(os.listdir(adir)):
            path = os.path.join(adir, name)
            try:
                with open(path) as f:
                    json.load(f)
            except Exception as e:  # noqa: BLE001
                failures.append(f"{path}: unparseable ask file ({e})")
                print(f"FAIL {path}: unparseable ask file")
    if os.path.isdir(runs_dir):
        free = shutil.disk_usage(runs_dir).free
        print(f"disk free: {free / (1024 * 1024):.1f} MB")
    return failures


def namespace_stats(runs_dir: str) -> list:
    """Per-journal sizes/counts plus run/token/claim totals. Read-only."""
    lines = []
    total_records = total_bytes = 0
    outcomes = {}
    tokens_in = tokens_out = 0
    claims = {"verified": 0, "rejected": 0, "quarantined": 0}
    cached_turns = model_turns = 0
    for root, dirs, files in os.walk(runs_dir):
        dirs[:] = [d for d in dirs if d not in ("workspace", "artifacts",
                                                "artifact-store")]
        for name in sorted(files):
            if not name.endswith(".jsonl"):
                continue
            path = os.path.join(root, name)
            size = os.path.getsize(path)
            total_bytes += size
            records = _load(path)
            total_records += len(records)
            rel = os.path.relpath(path, runs_dir)
            lines.append(f"{rel}: {len(records)} records, {size} bytes")
            for rec in records:
                p = rec.get("payload", {})
                if rec["type"] == "sched.completed":
                    outcomes[p.get("outcome", "?")] = \
                        outcomes.get(p.get("outcome", "?"), 0) + 1
                    tokens_in += int(p.get("tokens_in") or 0)
                    tokens_out += int(p.get("tokens_out") or 0)
                if rec["type"] == "claim.verdict":
                    v = p.get("verdict", "?")
                    claims[v] = claims.get(v, 0) + 1
                if rec["type"] == "model.turn":
                    model_turns += 1
                    if p.get("cached"):
                        cached_turns += 1
    lines.append(f"journals: {total_records} records, {total_bytes} bytes")
    lines.append(f"runs by outcome: {json.dumps(outcomes, sort_keys=True)}")
    lines.append(f"tokens: in={tokens_in} out={tokens_out}")
    lines.append(f"claims by verdict: {json.dumps(claims, sort_keys=True)}")
    if model_turns:
        lines.append(f"cache hits: {cached_turns}/{model_turns} model turns")
    return lines


def _load(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]
