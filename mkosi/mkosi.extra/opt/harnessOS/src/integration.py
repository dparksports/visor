"""Integration entry point (M12-4): the full system under one command.
Wires together the scheduler, monitor, effector, registry, and metrics."""
import argparse
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "src"))


def main():
    """Entry point for the module's CLI or demo."""
    from scheduler import RunManager
    parser = argparse.ArgumentParser(description="harnessOS integration")
    parser.add_argument("command", choices=("run", "status", "metrics"))
    parser.add_argument("--workflow", help="registered workflow name")
    parser.add_argument("--params", default="{}")
    parser.add_argument("--runs-dir", default=os.path.join(REPO, "runs"))
    args = parser.parse_args()
    mgr = RunManager(args.runs_dir, max_workers=2)
    if args.command == "run":
        params = json.loads(args.params)
        run_id = mgr.run_workflow(args.workflow, params,
                                  parent_run_id="integration")
        mgr.run_all()
        print(json.dumps({"run_id": run_id,
                          "outcomes": mgr.run_all() if False else
                          {r["payload"]["run_id"]: r["payload"]["outcome"]
                           for r in mgr.sysj.records
                           if r["type"] == "sched.completed"}}))
    elif args.command == "status":
        outcomes = {r["payload"]["run_id"]: r["payload"]["outcome"]
                    for r in mgr.sysj.records if r["type"] == "sched.completed"}
        print(json.dumps(outcomes, indent=1))
    elif args.command == "metrics":
        from metrics import export_metrics
        print(export_metrics(args.runs_dir))


if __name__ == "__main__":
    main()
