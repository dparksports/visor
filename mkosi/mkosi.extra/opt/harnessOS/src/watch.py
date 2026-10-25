"""M23-4: the watch loop — one long-running process that makes the OS
always-on. Each tick: fire due schedules, check triggers (files and
journal records), drain fired runs, and periodically run the maintenance
cycle. All state is the ledger: the loop is restart-safe, and stop()
shuts it down cleanly."""

import os
import threading
import time


class WatchLoop:
    def __init__(self, runs_dir, manager=None, quiet_hours=None,
                 maintenance_every=0, gossip_dir=None, node_name=None):
        """maintenance_every: run the auto-maintenance cycle every N
        ticks (0 disables). gossip_dir: when set, the maintenance phase
        also runs the M31-3 learning loop — publish verified learning,
        re-verify and import arrivals."""
        from scheduler import RunManager
        from schedules import ScheduleRunner
        from triggers import TriggerRegistry
        self.manager = manager or RunManager(runs_dir, max_workers=2)
        self.schedules = ScheduleRunner(runs_dir, self.manager,
                                        quiet_hours=quiet_hours)
        self.triggers = TriggerRegistry(runs_dir, self.manager)
        self.maintenance_every = maintenance_every
        self.gossip_dir = gossip_dir
        self.node_name = node_name
        self.last_gossip = None
        self._ticks = 0
        self._stop = threading.Event()

    def tick(self, now_ms=None):
        """One pass of the always-on OS. now_ms defaults to wall time —
        tests and demos pass a logical clock instead."""
        if now_ms is None:
            now_ms = int(time.time() * 1000)
        self.schedules.tick(now_ms)
        self.triggers.check_files()
        # journal triggers see the system journal since the last tick
        self.triggers.check_journal(self.manager.sysj.records)
        self.manager.run_all()
        self._ticks += 1
        if self.maintenance_every and \
                self._ticks % self.maintenance_every == 0:
            from auto import maintenance_cycle
            maintenance_cycle(self.manager.runs_dir, self.manager.registry)
            try:
                from retention import apply_retention
                self.last_retention = apply_retention(
                    self.manager.runs_dir, self.manager.registry)
            except Exception:  # noqa: BLE001 — retention is best-effort
                self.last_retention = None
            if self.gossip_dir:
                from fleet import _gossip_cycle
                self.last_gossip = _gossip_cycle(
                    self.manager.runs_dir, self.manager.registry,
                    self.gossip_dir,
                    self.node_name or os.path.basename(
                        self.manager.runs_dir.rstrip("/")))

    def run_forever(self, interval_s: float = 1.0):
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(interval_s)

    def start(self):
        """Run the loop in a daemon thread."""
        thread = threading.Thread(target=self.run_forever, daemon=True)
        thread.start()
        return thread

    def stop(self, timeout: float = 5.0):
        self._stop.set()
        return self._stop.wait(timeout)
