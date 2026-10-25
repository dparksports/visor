"""M23-0: the scheduler clock — cron-style schedules as ledger records.

A schedule is journaled (`schedule.created`), fires as a regular governed
run (`schedule.fired`), and can be deleted (`schedule.deleted`). A
schedule can never exceed the capabilities recorded at creation time: the
fire path submits a run with exactly those capabilities, marked
unattended so the M23-3 guard applies.

The expression is the standard five fields (minute hour day-of-month
month day-of-week) with support for `*`, `N`, and `*/N`. Cron day-of-week
convention: 0 = Sunday. The standard cron day rule applies — if both
day-of-month and day-of-week are restricted, either may match.
"""

import os
from datetime import datetime, timedelta, timezone

from ledger import Ledger
from protocol import SCHEDULE_CREATED, SCHEDULE_DELETED, SCHEDULE_FIRED

_MINUTE_SCAN_LIMIT = 366 * 24 * 60  # one year of minutes, bounded


def _parse_field(field, low, high):
    if field == "*":
        return set(range(low, high + 1)), True
    if field.startswith("*/"):
        step = int(field[2:])
        if step < 1:
            raise ValueError(f"bad step in cron field {field!r}")
        return set(range(low, high + 1, step)), True
    value = int(field)
    if not low <= value <= high:
        raise ValueError(f"cron field {field!r} out of range [{low},{high}]")
    return {value}, False


def parse_expression(expr):
    """Parse a five-field cron expression into (sets, any_flags)."""
    fields = expr.split()
    if len(fields) != 5:
        raise ValueError(f"cron expression needs 5 fields: {expr!r}")
    minute, m_any = _parse_field(fields[0], 0, 59)
    hour, h_any = _parse_field(fields[1], 0, 23)
    dom, dom_any = _parse_field(fields[2], 1, 31)
    month, _ = _parse_field(fields[3], 1, 12)
    dow, dow_any = _parse_field(fields[4], 0, 6)
    return {"minute": minute, "hour": hour, "dom": dom, "month": month,
            "dow": dow, "dom_any": dom_any, "dow_any": dow_any}


def _day_matches(dt, parsed):
    dom_ok = dt.day in parsed["dom"]
    dow_ok = dt.weekday() in _cron_dow_to_python(parsed["dow"])
    if parsed["dom_any"] and parsed["dow_any"]:
        return True
    if parsed["dom_any"]:
        return dow_ok
    if parsed["dow_any"]:
        return dom_ok
    return dom_ok or dow_ok


def _cron_dow_to_python(dow_set):
    """Cron 0=Sunday..6=Saturday -> Python weekday() 0=Monday..6=Sunday."""
    return {(d - 1) % 7 for d in dow_set}


def matches(dt, parsed):
    return (dt.minute in parsed["minute"]
            and dt.hour in parsed["hour"]
            and dt.month in parsed["month"]
            and _day_matches(dt, parsed))


def next_fire(expr, after_ms):
    """The next matching minute strictly after after_ms (epoch ms, UTC),
    or None within a year. Second-resolution history is ignored."""
    parsed = parse_expression(expr)
    t = datetime.fromtimestamp(after_ms / 1000.0, tz=timezone.utc)
    t = t.replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(_MINUTE_SCAN_LIMIT):
        if matches(t, parsed):
            return int(t.timestamp() * 1000)
        t += timedelta(minutes=1)
    return None


def in_quiet_hours(now_ms, quiet_hours):
    """quiet_hours = {"from": h, "to": h} in UTC hours; the window may
    wrap midnight. None means no quiet hours."""
    if not quiet_hours:
        return False
    hour = datetime.fromtimestamp(now_ms / 1000.0, tz=timezone.utc).hour
    start, end = quiet_hours["from"], quiet_hours["to"]
    if start == end:
        return True
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


class ScheduleRunner:
    """Creates, deletes, lists, and fires journaled schedules."""

    def __init__(self, runs_dir, manager=None, quiet_hours=None):
        self.path = os.path.join(runs_dir, "schedules.journal.jsonl")
        os.makedirs(runs_dir, exist_ok=True)
        self.journal = Ledger(self.path)
        self.manager = manager
        self.quiet_hours = quiet_hours

    def _records(self):
        self.journal.open()  # idempotent; loads from disk
        self.journal.reload()  # cross-instance truth
        return list(self.journal.records)

    def create(self, expr, goal, capabilities=None, steps=None,
               schedule_id=None, max_total_tokens=None,
               created_ms=None, agent=None, params=None) -> dict:
        parse_expression(expr)  # validate up front
        if agent:
            goal = goal or f"agent:{agent}"
        count = sum(1 for r in self._records()
                    if r["type"] == SCHEDULE_CREATED)
        sid = schedule_id or f"schedule-{count + 1}"
        record = self.journal.append(SCHEDULE_CREATED, {
            "schedule_id": sid, "expr": expr, "goal": goal,
            "capabilities": capabilities or {},
            "steps": steps or [],
            "max_total_tokens": max_total_tokens,
            "created_ms": created_ms,
            "agent": agent,
            "params": params or {},
        })
        return record["payload"]

    def delete(self, schedule_id) -> None:
        self.journal.append(SCHEDULE_DELETED, {"schedule_id": schedule_id})

    def list(self):
        """Active schedules: created minus deleted (last write wins)."""
        active = {}
        for rec in self._records():
            p = rec["payload"]
            if rec["type"] == SCHEDULE_CREATED:
                active[p["schedule_id"]] = p
            elif rec["type"] == SCHEDULE_DELETED:
                active.pop(p["schedule_id"], None)
        return active

    def _fired_slots(self, schedule_id):
        return {r["payload"].get("slot_ms")
                for r in self._records()
                if r["type"] == SCHEDULE_FIRED
                and r["payload"]["schedule_id"] == schedule_id}

    def due(self, now_ms):
        """[(schedule, slot_ms)] due for firing: each active schedule's
        next matching minute after its last fired slot, if <= now."""
        out = []
        for sid, sched in self.list().items():
            fired = {s for s in self._fired_slots(sid) if s is not None}
            anchor = max(fired) if fired else None
            slot = next_fire(sched["expr"], anchor if anchor is not None
                             else 0)
            if anchor is None:
                # never fired: first slot after creation (explicit
                # created_ms when the creator anchors the clock, else the
                # wall-clock creation time)
                created_ms = sched.get("created_ms")
                if created_ms is None:
                    created_at = next(
                        (r for r in self._records()
                         if r["type"] == SCHEDULE_CREATED
                         and r["payload"]["schedule_id"] == sid), None)
                    created_ms = int(datetime.fromisoformat(
                        created_at["ts"]).timestamp() * 1000) \
                        if created_at else 0
                slot = next_fire(sched["expr"], created_ms)
            if slot is not None and slot <= now_ms:
                out.append((sid, sched, slot))
        return out

    def tick(self, now_ms):
        """Fire every due schedule as a governed, unattended run.
        Returns the list of fired run ids (quiet-hour skips are journaled
        and suppressed)."""
        fired_runs = []
        for sid, sched, slot in self.due(now_ms):
            if in_quiet_hours(now_ms, self.quiet_hours):
                self.journal.append(SCHEDULE_FIRED, {
                    "schedule_id": sid, "slot_ms": slot,
                    "skipped": "quiet-hours"})
                continue
            run_id = f"{sid}.slot-{slot}"
            self.journal.append(SCHEDULE_FIRED, {
                "schedule_id": sid, "slot_ms": slot, "run_id": run_id})
            if self.manager is not None:
                from scheduler import RunSpec
                from ledger import LogicalClock
                capabilities = dict(sched.get("capabilities") or {})
                capabilities["unattended"] = True  # M23-3 guard applies
                if sched.get("agent"):
                    # M32-2: the schedule references a DEPLOYED agent;
                    # the artifact resolves into the governed run
                    from agents import resolve_agent
                    spec = resolve_agent(self.manager.registry,
                                         sched["agent"],
                                         sched.get("params") or {},
                                         run_id=run_id)
                    spec.capabilities["unattended"] = True
                else:
                    spec = RunSpec(goal=sched["goal"], run_id=run_id,
                                   capabilities=capabilities,
                                   steps=sched.get("steps") or None,
                                   max_total_tokens=sched.get(
                                       "max_total_tokens"),
                                   clock=LogicalClock(slot))
                self.manager.submit(spec)
                fired_runs.append(run_id)
        return fired_runs
