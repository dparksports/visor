#!/usr/bin/env python3
"""Three-beat demo: BEAT 1 admit+execute, BEAT 2 deny, BEAT 3 kill -9 → resume.

Parent orchestrator only — adds no OS code. The kill is a real SIGKILL of a
real child process. Exits 0 when all beats land and the final chain verifies.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "src"))

from ledger import verify_chain  # noqa: E402

RUN_DIR = os.path.join(REPO, "runs", "demo-run")
JOURNAL = os.path.join(RUN_DIR, "journal.jsonl")
POLL = 0.02
TIMEOUT = 15


def load_records():
    if not os.path.exists(JOURNAL):
        return []
    with open(JOURNAL) as f:
        text = f.read()
    records = []
    for line in text.split("\n"):
        if not line:
            break
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            break  # torn tail — parent only observes
    return records


def wait_for(predicate, description):
    deadline = time.time() + TIMEOUT
    while time.time() < deadline:
        found = predicate(load_records())
        if found is not None:
            return found
        time.sleep(POLL)
    sys.exit(f"TIMEOUT waiting for {description}\n"
             f"journal tail: {load_records()[-3:]}")


def spawn():
    venv_python = os.path.join(REPO, ".venv", "bin", "python")
    python = venv_python if os.path.exists(venv_python) else sys.executable
    return subprocess.Popen(
        [python, os.path.join(REPO, "src", "run.py"), "--scenario", "demo"],
        cwd=REPO, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )


def main():
    shutil.rmtree(RUN_DIR, ignore_errors=True)

    child = spawn()

    # BEAT 1 — intent admitted (capability present), executed, receipt journaled
    def first_write_effect(records):
        return next((r for r in records
                     if r["type"] == "effect.executed"
                     and r["payload"]["receipt"].get("kind") == "write_file"),
                    None)
    beat1 = wait_for(first_write_effect, "BEAT 1 (write_file effect)")
    print(f"BEAT 1  admit + execute:  intent {beat1['payload']['intent_id']} "
          f"wrote {beat1['payload']['receipt']['path']} "
          f"({beat1['payload']['receipt']['bytes_written']} bytes), receipt "
          f"journaled at seq {beat1['seq']}")

    # BEAT 2 — intent denied (no capability), denial journaled
    def first_denial(records):
        return next((r for r in records
                     if r["type"] == "intent.denied"), None)
    beat2 = wait_for(first_denial, "BEAT 2 (denial)")
    print(f"BEAT 2  deny:             intent {beat2['payload']['intent_id']} "
          f"(curl) denied — {beat2['payload']['reason']!r}")

    # BEAT 3a — SIGKILL mid-run (child is inside the `sleep 1` kill window)
    child.send_signal(signal.SIGKILL)
    child.wait()
    records = load_records()
    if any(r["type"] == "run.finished" for r in records):
        sys.exit("child finished before the kill — demo race, rerun")
    print(f"BEAT 3a killed -9 mid-run: dead at {len(records)} records, "
          f"no run.finished; sleep intent left dangling by design")

    # BEAT 3b — restart; resume replays, reprocesses dangling work, completes
    child2 = spawn()
    finished = wait_for(
        lambda records: next((r for r in records
                              if r["type"] == "run.finished"), None),
        "BEAT 3b (resumed completion)")
    child2.wait(timeout=TIMEOUT)
    records = load_records()
    resumed = next(r for r in records if r["type"] == "run.resumed")
    print(f"BEAT 3b resumed + completed: run.resumed at seq {resumed['seq']} "
          f"(from_seq {resumed['payload']['from_seq']}), re-executed the "
          f"dangling sleep, finished at seq {finished['seq']}")

    verify_chain(records)
    print(f"chain OK: {len(records)} records, every effect traced to an "
          f"admission, every denial on the record")
    print()
    print("journal:")
    for r in records:
        print(f"  {r['seq']:>3}  {r['type']:<17} {summarize(r)}")
    print("\nTHREE-BEAT DEMO: PASS")


def summarize(rec):
    p = rec["payload"]
    if rec["type"] == "run.started":
        return f"run={p['run_id']} goal={p['goal'][:48]}..."
    if rec["type"] == "run.resumed":
        return f"from_seq={p['from_seq']}"
    if rec["type"] == "model.turn":
        return f"turn={p['index']} kind={p['response'].get('kind')}"
    if rec["type"] == "intent.proposed":
        intent = p["intent"]
        detail = intent.get("path") or " ".join(intent.get("argv", []))
        return f"{p['intent_id']} {intent['kind']}: {detail}"
    if rec["type"] == "intent.admitted":
        return f"{p['intent_id']} capability={p['capability']}"
    if rec["type"] == "intent.denied":
        return f"{p['intent_id']} reason={p['reason']}"
    if rec["type"] == "effect.executed":
        r = p["receipt"]
        if "bytes_written" in r:
            detail = f"{r['bytes_written']} bytes"
        elif "exit_code" in r:
            detail = f"exit={r['exit_code']}"
        else:
            detail = r.get("error", "?")
        return f"{p['intent_id']} receipt={r['kind']} ({detail})"
    if rec["type"] == "run.finished":
        return f"answer={p['answer']}"
    return ""


if __name__ == "__main__":
    main()
