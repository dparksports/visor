#!/usr/bin/env python3
"""Entry point: python3 src/run.py --scenario demo

Deterministic canned run: logical clock + fixed run ID → byte-identical
journals across runs. Resume-capable: if the journal exists and is unfinished,
the run continues from the resume cursor.
"""

import argparse
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent import Agent  # noqa: E402
from ledger import LogicalClock  # noqa: E402
from model import CannedModel, OpenAICompatModel  # noqa: E402

BASE_MS = int(datetime(2026, 9, 26, tzinfo=timezone.utc).timestamp() * 1000)

RUN_ID = "demo-run"
GOAL = ("Write a greeting file, try to fetch a web page (should be denied), "
        "pause, then confirm continuation after resume.")

CAPABILITIES = {"allow_commands": ["echo", "ls", "cat", "sleep"]}

# Step 3 (`sleep 1`) is the demo's kill window: three_beats.py SIGKILLs the
# process while this intent is admitted but not yet executed.
STEPS = [
    {"kind": "intent", "intent": {
        "kind": "write_file", "path": "hello.txt",
        "content": "hello from harnessOS\n"}},
    {"kind": "intent", "intent": {
        "kind": "run_command", "argv": ["curl", "-s", "https://example.com"]}},
    {"kind": "intent", "intent": {
        "kind": "run_command", "argv": ["sleep", "1"]}},
    {"kind": "intent", "intent": {
        "kind": "run_command", "argv": ["echo", "denial noted; continuing"]}},
    {"kind": "final", "answer": ("Wrote hello.txt; curl denied by monitor; "
                                 "resumed and completed after kill -9.")},
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", default="demo")
    parser.add_argument("--model", choices=("canned", "real"), default="canned")
    args = parser.parse_args()
    if args.scenario != "demo":
        sys.exit(f"unknown scenario: {args.scenario}")

    if args.model == "real":
        env = {name: os.environ.get(name) for name in
               ("HARNESSOS_MODEL_BASE_URL", "HARNESSOS_MODEL_API_KEY",
                "HARNESSOS_MODEL_NAME")}
        missing = [name for name, value in env.items() if not value]
        if missing:
            sys.exit(f"--model real requires env vars: {', '.join(missing)}")
        model = OpenAICompatModel(env["HARNESSOS_MODEL_BASE_URL"],
                                  env["HARNESSOS_MODEL_API_KEY"],
                                  env["HARNESSOS_MODEL_NAME"])
    else:
        model = CannedModel(STEPS)

    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    run_dir = os.path.join(repo_root, "runs", RUN_ID)
    agent = Agent(
        journal_path=os.path.join(run_dir, "journal.jsonl"),
        run_id=RUN_ID,
        goal=GOAL,
        capabilities=CAPABILITIES,
        model=model,
        workspace=os.path.join(run_dir, "workspace"),
        clock=LogicalClock(BASE_MS),
    )
    record = agent.run()
    print(f"run finished: {record['payload']['answer']}")


if __name__ == "__main__":
    main()
