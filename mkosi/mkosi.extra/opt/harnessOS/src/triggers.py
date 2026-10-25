"""M23-1: event triggers — journal records, files, and webhook deliveries
wake governed runs or fire named events.

A trigger is journaled (`trigger.created`) and every firing is journaled
(`trigger.fired`) — including repeats being skipped, so the audit trail
shows quiet evidence. Firing is idempotent per (trigger, ref): a ref
already fired never fires again, across restarts. Actions either start a
run (goal + capabilities recorded at creation) or fire a named event that
resumes parked runs (M23-2).
"""

import os

from ledger import Ledger
from protocol import TRIGGER_CREATED, TRIGGER_FIRED

KINDS = ("journal", "file", "webhook")


class TriggerRegistry:
    def __init__(self, runs_dir, manager=None):
        self.runs_dir = runs_dir
        self.path = os.path.join(runs_dir, "triggers.journal.jsonl")
        os.makedirs(runs_dir, exist_ok=True)
        self.journal = Ledger(self.path)
        self.manager = manager
        # M26-0: the scan position is durable. A registry boots at the
        # max seq it can see (first boot), then persists its cursor after
        # every scan — records that arrive while the process is down are
        # NEW relative to the persisted cursor and fire on the next start.
        self._last_journal_seq = -1
        sysj = getattr(manager, "sysj", None) if manager is not None else None
        if sysj is not None:
            if sysj.records:
                self._last_journal_seq = max(rec["seq"]
                                             for rec in sysj.records)
            for rec in self._records():
                if rec["type"] == "trigger.cursor" and \
                        rec["payload"].get("cursor") is not None:
                    self._last_journal_seq = rec["payload"]["cursor"]

    def _records(self):
        self.journal.open()  # idempotent; loads from disk
        self.journal.reload()  # cross-instance truth
        return list(self.journal.records)

    def create(self, kind, match, action, trigger_id=None) -> dict:
        if kind not in KINDS:
            raise ValueError(f"unknown trigger kind: {kind!r}")
        if not isinstance(match, dict):
            raise ValueError("trigger match must be an object")
        if not isinstance(action, dict) or \
                not ("event" in action or "goal" in action):
            raise ValueError("trigger action needs 'event' or 'goal'")
        count = sum(1 for r in self._records()
                    if r["type"] == TRIGGER_CREATED)
        tid = trigger_id or f"trigger-{count + 1}"
        self.journal.append(TRIGGER_CREATED, {
            "trigger_id": tid, "kind": kind, "match": match,
            "action": action})
        return {"trigger_id": tid}

    def delete(self, trigger_id) -> None:
        self.journal.append(TRIGGER_CREATED, {"trigger_id": trigger_id,
                                              "deleted": True})

    def list(self):
        active = {}
        for rec in self._records():
            p = rec["payload"]
            if rec["type"] == TRIGGER_CREATED:
                if p.get("deleted"):
                    active.pop(p["trigger_id"], None)
                else:
                    active[p["trigger_id"]] = p
        return active

    def _already_fired(self, trigger_id, ref):
        return any(r["type"] == TRIGGER_FIRED
                   and r["payload"]["trigger_id"] == trigger_id
                   and r["payload"]["ref"] == ref
                   for r in self._records())

    def fire(self, trigger_id, ref, params=None):
        """Fire a trigger for an external ref. Idempotent per ref."""
        trigger = self.list().get(trigger_id)
        if trigger is None:
            return None
        if self._already_fired(trigger_id, ref):
            return None
        action = trigger["action"]
        run_id = None
        event = None
        if "event" in action:
            event = action["event"]
        else:
            run_id = f"{trigger_id}.ref-{self._ref_slug(ref)}"
        record = self.journal.append(TRIGGER_FIRED, {
            "trigger_id": trigger_id, "ref": ref, "event": event,
            "run_id": run_id, "params": params or {}})
        if self.manager is not None:
            if event:
                self.manager.resume_event(event)
            elif run_id:
                from scheduler import RunSpec
                capabilities = dict(trigger["action"].get("capabilities")
                                    or {})
                capabilities["unattended"] = True  # M23-3 guard applies
                self.manager.submit(RunSpec(
                    goal=action["goal"], run_id=run_id,
                    capabilities=capabilities,
                    steps=action.get("steps") or None,
                    max_total_tokens=action.get("max_total_tokens")))
        return record["payload"]

    @staticmethod
    def _ref_slug(ref):
        import re
        return re.sub(r"[^A-Za-z0-9_.-]", "_", str(ref))[:40]

    # -- source-specific checks -----------------------------------------

    def check_journal(self, records):
        """Feed new system-journal records; fire matching journal
        triggers. Returns fired payload dicts. Records at or before the
        registry's creation cursor never fire."""
        fired = []
        for rec in records:
            seq = rec["seq"]
            if self._last_journal_seq is not None \
                    and seq <= self._last_journal_seq:
                continue
            for tid, trigger in self.list().items():
                if trigger["kind"] != "journal":
                    continue
                match = trigger["match"]
                if match.get("record_type") and \
                        rec["type"] != match["record_type"]:
                    continue
                payload_sub = match.get("payload") or {}
                if payload_sub and not all(
                        rec["payload"].get(k) == v
                        for k, v in payload_sub.items()):
                    continue
                result = self.fire(tid, f"seq-{seq}",
                                   params={"seq": seq})
                if result:
                    fired.append(result)
            self._last_journal_seq = seq
        if self.list():
            # M26-0: persist the scan position whenever triggers are
            # active — including an empty first scan, which anchors the
            # watch at the registry's birth and lets downtime catch up
            self.journal.append("trigger.cursor",
                                {"cursor": self._last_journal_seq})
        return fired

    def check_files(self):
        """Fire file triggers for files present in their watched
        directory. Returns fired payload dicts."""
        fired = []
        for tid, trigger in self.list().items():
            if trigger["kind"] != "file":
                continue
            directory = trigger["match"].get("directory")
            if not directory or not os.path.isdir(directory):
                continue
            for name in sorted(os.listdir(directory)):
                ref = f"{directory}:{name}"
                result = self.fire(tid, ref,
                                   params={"path": os.path.join(directory,
                                                                name)})
                if result:
                    fired.append(result)
        return fired

    def webhook(self, trigger_id, params=None):
        """A webhook delivery for a webhook-kind trigger."""
        trigger = self.list().get(trigger_id)
        if trigger is None or trigger["kind"] != "webhook":
            return None
        ref = str((params or {}).get("delivery_id")
                  or f"delivery-{sum(1 for _ in self._records())}")
        return self.fire(trigger_id, ref, params=params)
