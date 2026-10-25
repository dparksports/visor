"""M37: the recovery drill — component-level recovery.

The M8 chaos matrix proved RUNS resume. This module lifts the same
guarantee to COMPONENTS: when the watch loop, a trigger, or a schedule
fire is killed between "journaled intent" and "finished work", the
ledger remembers — and `reconcile` replays the unfinished work exactly
once on the next start. Every recovery decision is derived from disk.

Rules:
  - a schedule.fired run_id with no sched.completed in the system
    journal is re-submitted with the schedule's recorded steps/caps
    (unattended, per M23-3)
  - a trigger.fired run_id with no sched.completed is re-submitted from
    the trigger's recorded action
  - a job claimed but never completed returns to the dispatch queue
    (the dispatcher's requeue_stale)
Reconciliation is idempotent: already-finished work is never replayed.
"""

import json
import os

from schedules import ScheduleRunner
from triggers import TriggerRegistry


def _finished_run_ids(sysj_records):
    return {r["payload"].get("run_id") for r in sysj_records
            if r["type"] == "sched.completed"}


def reconcile_schedules(runs_dir, manager, sysj_records):
    """Re-submit fired-but-unfinished schedule slots. Returns the count."""
    runner = ScheduleRunner(runs_dir, manager)
    finished = _finished_run_ids(sysj_records)
    resent = 0
    for rec in runner._records():
        if rec["type"] != "schedule.fired":
            continue
        payload = rec["payload"]
        run_id = payload.get("run_id")
        if not run_id or run_id in finished:
            continue
        if payload.get("skipped"):
            continue
        schedule = runner.list().get(payload["schedule_id"])
        if schedule is None:
            continue
        caps = dict(schedule.get("capabilities") or {})
        caps["unattended"] = True
        from scheduler import RunSpec
        manager.submit(RunSpec(goal=schedule["goal"], run_id=run_id,
                               capabilities=caps,
                               steps=schedule.get("steps") or None,
                               max_total_tokens=schedule.get(
                                   "max_total_tokens")))
        resent += 1
    return resent


def reconcile_triggers(runs_dir, manager, sysj_records):
    """Re-submit fired-but-unfinished trigger runs. Returns the count."""
    registry = TriggerRegistry(runs_dir, manager)
    finished = _finished_run_ids(sysj_records)
    resent = 0
    for rec in registry._records():
        if rec["type"] != "trigger.fired":
            continue
        payload = rec["payload"]
        run_id = payload.get("run_id")
        if not run_id or run_id in finished:
            continue
        if payload.get("event"):
            # event firings resume parked runs; parked runs survive
            # restarts on their own (M23-2) — nothing to redo here
            continue
        trigger = registry.list().get(payload["trigger_id"])
        if trigger is None:
            continue
        action = trigger["action"]
        if "event" in action:
            continue
        from scheduler import RunSpec
        caps = dict(action.get("capabilities") or {})
        caps["unattended"] = True
        manager.submit(RunSpec(goal=action["goal"], run_id=run_id,
                               capabilities=caps,
                               steps=action.get("steps") or None,
                               max_total_tokens=action.get(
                                   "max_total_tokens")))
        resent += 1
    return resent


def reconcile(runs_dir, manager) -> dict:
    """One reconciliation pass over a runs directory: replay everything
    the ledger says was started but never finished. Idempotent."""
    manager.sysj.open()
    manager.sysj.reload()
    sysj_records = list(manager.sysj.records)
    schedules = reconcile_schedules(runs_dir, manager, sysj_records)
    triggers = reconcile_triggers(runs_dir, manager, sysj_records)
    return {"schedule_runs_replayed": schedules,
            "trigger_runs_replayed": triggers}
