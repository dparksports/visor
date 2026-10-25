"""M28: the fleet OS — one machine keeps books; a fleet keeps the same
books everywhere.

Node identity: every runs directory names itself (`node.json`), and a
Fleet registry (`fleet.json`) lists known peers. Merge: per-node chains
are verified IN PLACE (never rewritten) and interleaved by timestamp
into one auditable timeline annotated with its node — a cross-node
story reads as one story while every chain stays independently
verifiable. Dispatch: a governed run lands on a peer over the M13 file
queue; the peer executes it under its OWN capabilities and monitor, and
the originating node journals the receipt when it comes home.
"""

import json
import os
import uuid
from datetime import datetime, timezone

from ledger import Ledger, verify_chain
from protocol import DISPATCH_SENT, DISPATCH_RECEIVED


def _now():
    return datetime.now(timezone.utc).isoformat()


def node_manifest(runs_dir, name=None) -> dict:
    """Read (or create) the node manifest for a runs directory and
    refresh its head pointer. Identity is durable, never hardcoded."""
    os.makedirs(runs_dir, exist_ok=True)
    path = os.path.join(runs_dir, "node.json")
    if os.path.exists(path):
        with open(path) as f:
            manifest = json.load(f)
    else:
        manifest = {"node_id": uuid.uuid4().hex[:12],
                    "name": name or os.path.basename(
                        os.path.abspath(runs_dir)),
                    "created_at": _now()}
    manifest["updated_at"] = _now()
    sysj = os.path.join(runs_dir, "system.journal.jsonl")
    manifest["head_seq"] = -1
    if os.path.exists(sysj):
        with open(sysj) as f:
            head = sum(1 for line in f if line.strip())
        manifest["head_seq"] = head - 1 if head else -1
    with open(path, "w") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    return manifest


class Fleet:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.path = os.path.join(self.root, "fleet.json")

    def _load(self) -> dict:
        if os.path.exists(self.path):
            with open(self.path) as f:
                return json.load(f)
        return {"nodes": []}

    def _save(self, data) -> None:
        os.makedirs(self.root, exist_ok=True)
        with open(self.path, "w") as f:
            json.dump(data, f, indent=2, sort_keys=True)

    def register(self, runs_dir, name=None) -> dict:
        manifest = node_manifest(runs_dir, name=name)
        data = self._load()
        data["nodes"] = [n for n in data["nodes"]
                         if n["node_id"] != manifest["node_id"]]
        data["nodes"].append({"node_id": manifest["node_id"],
                              "name": manifest["name"],
                              "runs_dir": os.path.abspath(runs_dir)})
        self._save(data)
        return manifest

    def nodes(self) -> list:
        return self._load()["nodes"]

    # -- the fleet timeline (M28-1) ----------------------------------

    def merge(self) -> dict:
        """One auditable timeline over every node. Per-node chains are
        verified in place; a broken node poisons the merge loudly."""
        events = []
        verified_nodes = []
        broken = []
        for node in self.nodes():
            sysj = os.path.join(node["runs_dir"], "system.journal.jsonl")
            if not os.path.exists(sysj):
                continue
            with open(sysj) as f:
                records = [json.loads(line) for line in f if line.strip()]
            try:
                verify_chain(records)
            except Exception as e:  # noqa: BLE001 — merge reports, loudly
                broken.append({"node": node["node_id"], "error": str(e)})
                continue
            verified_nodes.append(node["node_id"])
            for rec in records:
                events.append({"node": node["node_id"],
                               "seq": rec["seq"], "ts": rec["ts"],
                               "type": rec["type"],
                               "payload": rec["payload"]})
            # the operational story includes each run's own journal —
            # run.finished lives there, not in the system journal
            for name in sorted(os.listdir(node["runs_dir"])):
                jp = os.path.join(node["runs_dir"], name, "journal.jsonl")
                if not os.path.isfile(jp):
                    continue
                with open(jp) as f:
                    run_recs = [json.loads(line) for line in f
                                if line.strip()]
                try:
                    verify_chain(run_recs)
                except Exception as e:  # noqa: BLE001 — merge reports
                    broken.append({"node": node["node_id"],
                                   "error": f"{name}: {e}"})
                    continue
                for rec in run_recs:
                    events.append({"node": node["node_id"],
                                   "run": name, "seq": rec["seq"],
                                   "ts": rec["ts"], "type": rec["type"],
                                   "payload": rec["payload"]})
        events.sort(key=lambda e: (e["ts"], e["node"], e["seq"]))
        return {"nodes": verified_nodes, "broken": broken,
                "events": events}

    # -- cross-node dispatch (M28-2) ---------------------------------

    def dispatch(self, runs_dir, peer_node_id, goal, steps,
                 capability_ceiling=None, job_id=None,
                 min_reputation=None, trace_id=None) -> str:
        """Send a governed run to a peer. Only the goal, steps, and a
        capability CEILING travel — the peer executes under its own
        monitor with its own grants, capped by what was sent.
        M31-2: with min_reputation set, an unproven or failing peer is
        refused — trust is earned from dispatch receipts, ledger-only."""
        peer = next((n for n in self.nodes()
                     if n["node_id"] == peer_node_id), None)
        if peer is None:
            raise ValueError(f"unknown peer {peer_node_id!r}")
        if min_reputation is not None:
            mgr = self._manager(runs_dir)
            mgr.sysj.open()
            mgr.sysj.reload()
            rep = peer_reputation(mgr.sysj.records).get(peer_node_id)
            if rep is None:
                raise ValueError(
                    f"peer {peer_node_id!r} has no dispatch history — "
                    f"unproven, and min_reputation is {min_reputation}")
            if rep["ratio"] < min_reputation:
                raise ValueError(
                    f"peer {peer_node_id!r} reputation {rep['ratio']} "
                    f"below minimum {min_reputation}")
        queue_dir = os.path.join(self.root, "dispatch")
        from dispatch import Dispatcher
        job_id = job_id or f"job-{uuid.uuid4().hex[:8]}"
        Dispatcher(queue_dir).submit(job_id, {
            "goal": goal, "steps": steps,
            "capability_ceiling": capability_ceiling or {},
            "from_node": node_manifest(runs_dir)["node_id"],
            "peer": peer_node_id})
        mgr = self._manager(runs_dir)
        mgr.sysj.open()
        mgr.sysj.append(DISPATCH_SENT, {
            "job_id": job_id, "peer": peer_node_id, "goal": goal,
            "trace_id": trace_id or job_id, "cause_run_id": "operator"})
        return job_id

    def _manager(self, runs_dir):
        from scheduler import RunManager
        return RunManager(runs_dir, max_workers=2)

    def poll(self, runs_dir, job_id):
        """Fetch a dispatched job's result; on first sight, journal the
        receipt at home. Returns None until the peer completes."""
        queue_dir = os.path.join(self.root, "dispatch")
        from dispatch import Dispatcher
        result = Dispatcher(queue_dir).poll_result(job_id)
        if result is None:
            return None
        mgr = self._manager(runs_dir)
        mgr.sysj.open()
        mgr.sysj.reload()
        sent = next((r for r in mgr.sysj.records
                     if r["type"] == DISPATCH_SENT and
                     r["payload"].get("job_id") == job_id), None)
        trace_id = sent["payload"].get("trace_id") if sent else job_id
        already = any(r["type"] == DISPATCH_RECEIVED and
                      r["payload"].get("job_id") == job_id
                      for r in mgr.sysj.records)
        if not already:
            mgr.sysj.append(DISPATCH_RECEIVED, {
                "job_id": job_id,
                "outcome": result.get("outcome"),
                "remote_run_id": result.get("remote_run_id"),
                "node": result.get("node"),
                "trace_id": trace_id})
        return result


class PeerWorker:
    """The peer side of dispatch: claim jobs, execute them as normal
    governed runs under this node's monitor, complete with a receipt."""

    def __init__(self, root, runs_dir, name=None):
        self.root = os.path.abspath(root)
        self.runs_dir = os.path.abspath(runs_dir)
        self.manifest = node_manifest(self.runs_dir, name=name)
        self.queue_dir = os.path.join(self.root, "dispatch")

    def work_one(self) -> dict:
        """Claim and execute one job, if any are pending. Returns the
        receipt (or None when the queue is empty)."""
        from dispatch import Dispatcher
        d = Dispatcher(self.queue_dir)
        job = d.claim()
        if job is None:
            return None
        spec = job["spec"]
        from scheduler import RunManager, RunSpec
        mgr = RunManager(self.runs_dir, max_workers=2)
        run_id = f"dispatched-{job['job_id']}"
        # the ceiling intersects this node's own grants: the visitor
        # never gets more than the node itself allows
        caps = {}
        for key, val in (spec.get("capability_ceiling") or {}).items():
            own = ({"allow_commands": [],
                    "allow_read_paths": [],
                    "allow_domains": []}.get(key))
            if isinstance(val, list) and isinstance(own, list):
                caps[key] = sorted(set(val) & set(own))
            else:
                caps[key] = val
        caps["unattended"] = True  # M23-3: remote work fails closed
        remote = RunSpec(goal=spec["goal"], run_id=run_id,
                         capabilities=caps, steps=spec.get("steps"),
                         clock=None)
        remote.trace_id = job["job_id"]  # M34-0: one trace, two nodes
        mgr.submit(remote)
        outcomes = mgr.run_all()
        result = {"job_id": job["job_id"], "outcome":
                  outcomes.get(run_id, "unknown"),
                  "remote_run_id": run_id, "node": self.manifest["node_id"]}
        d.complete(job["job_id"], result)
        return result


def peer_reputation(records) -> dict:
    """M31-2: per-node trust derived from the ledger only — dispatch
    receipts (dispatch.received) build each peer's finished/failed
    record. No history means no reputation ({}), which a min_reputation
    gate treats as unproven."""
    out = {}
    for rec in records:
        if rec["type"] != "dispatch.received":
            continue
        node = rec["payload"].get("node")
        if not node:
            continue
        stats = out.setdefault(node, {"finished": 0, "failed": 0,
                                      "total": 0})
        stats["total"] += 1
        if rec["payload"].get("outcome") == "finished":
            stats["finished"] += 1
        else:
            stats["failed"] += 1
    for stats in out.values():
        stats["ratio"] = (round(stats["finished"] / stats["total"], 4)
                          if stats["total"] else 0.0)
    return out


def _gossip_cycle(runs_dir, registry, gossip_dir, instance_name) -> dict:
    """M31-3: the learning loop — publish everything this node has
    verified (publication is idempotent per name), then import arrivals
    with local re-verification. Returns the cycle's counts."""
    from federation import Federation
    fed = Federation(runs_dir, gossip_dir, instance_name)
    published_facts = published_skills = 0
    for art in registry.all("fact"):
        if art["name"].startswith("rejected-import:"):
            continue
        fed.publish_fact(art["content"])
        published_facts += 1
    for art in registry.all("skill"):
        fed.publish_skill(art["name"], art["content"])
        published_skills += 1
    imported_facts = fed.import_facts(registry)
    refusals = list(getattr(fed, "last_refusals", []))
    imported_skills = fed.import_skills(registry)
    refusals += getattr(fed, "last_refusals", [])
    return {"published_facts": published_facts,
            "published_skills": published_skills,
            "imported_facts": imported_facts,
            "imported_skills": imported_skills,
            "refusals": refusals}
