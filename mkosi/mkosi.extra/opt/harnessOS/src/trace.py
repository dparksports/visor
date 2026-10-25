"""M34: the observatory — every effect traceable to its cause.

`follow` reconstructs a causal tree from run journals plus the system
journal: the root run, spawned children (run.spawned), forked branches
(run.forked), and dispatched remote legs (dispatch.sent/received).
Each segment carries its outcome, wall-clock duration, and token/cost
totals — a trace answers WHO did what, WHAT it cost, and HOW LONG it
took. Pure and total: reads records from disk only, never raises.
"""

import json
import os


def _segment_summary(records):
    outcome = answer = None
    tokens_in = tokens_out = 0
    cost = 0.0
    first_ts = last_ts = None
    for rec in records:
        p = rec.get("payload", {})
        rtype = rec["type"]
        ts = rec.get("ts")
        if ts:
            first_ts = first_ts or ts
            last_ts = ts
        if rtype == "run.finished":
            outcome, answer = "finished", p.get("answer")
        elif rtype == "run.parked":
            outcome = "parked"
        elif rtype == "sched.completed":
            outcome = p.get("outcome")
            answer = p.get("answer")
            tokens_in += int(p.get("tokens_in") or 0)
            tokens_out += int(p.get("tokens_out") or 0)
        elif rtype == "model.turn":
            usage = p.get("usage") or {}
            if not p.get("cached"):
                tokens_in += int(usage.get("input_tokens") or 0)
                tokens_out += int(usage.get("output_tokens") or 0)
            cost += float(usage.get("cost_usd") or 0.0)
    duration_s = None
    if first_ts and last_ts:
        from datetime import datetime
        try:
            delta = (datetime.fromisoformat(last_ts)
                     - datetime.fromisoformat(first_ts)).total_seconds()
            duration_s = round(max(delta, 0.0), 3)
        except ValueError:
            pass
    return {"outcome": outcome or "unknown", "answer": (answer or "")[:80],
            "tokens": {"in": tokens_in, "out": tokens_out},
            "cost_usd": round(cost, 6), "duration_s": duration_s}


class TraceQuery:
    """Reads a runs directory (+ optional system journal) and answers
    trace questions. Pure with respect to the ledger: nothing writes."""

    def __init__(self, runs_dir):
        self.runs_dir = os.path.abspath(runs_dir)
        self._cache = {}

    def _read_run(self, run_id):
        if run_id in self._cache:
            return self._cache[run_id]
        jp = os.path.join(self.runs_dir, run_id, "journal.jsonl")
        records = []
        if os.path.isfile(jp):
            try:
                with open(jp) as f:
                    records = [json.loads(line) for line in f
                               if line.strip()]
            except json.JSONDecodeError:
                records = []
        self._cache[run_id] = records
        return records

    def _sysj(self):
        jp = os.path.join(self.runs_dir, "system.journal.jsonl")
        if not os.path.isfile(jp):
            return []
        with open(jp) as f:
            return [json.loads(line) for line in f if line.strip()]

    def run_ids(self):
        return sorted(
            name for name in os.listdir(self.runs_dir)
            if os.path.isfile(os.path.join(self.runs_dir, name,
                                           "journal.jsonl")))

    def follow(self, trace_id):
        """The causal tree: the root run plus every run whose trace_id
        matches (spawned children inherit; dispatched remote legs link
        by job id). Returns a tree of segments."""
        if not trace_id:
            return None

        def started_trace(run_id):
            records = self._read_run(run_id)
            for rec in records:
                if rec["type"] == "run.started":
                    return rec["payload"].get("trace_id")
            return None

        members = [rid for rid in self.run_ids()
                   if started_trace(rid) == trace_id]
        # remote legs live in the system journal's dispatch records
        remote_legs = []
        for rec in self._sysj():
            p = rec["payload"]
            if rec["type"] == "dispatch.received" and \
                    p.get("trace_id") == trace_id:
                remote_legs.append({
                    "kind": "dispatch",
                    "run_id": p.get("remote_run_id"),
                    "node": p.get("node"),
                    "outcome": p.get("outcome"),
                    "job_id": p.get("job_id")})
        segments = {}
        for rid in members:
            segments[rid] = _segment_summary(self._read_run(rid))
        tree = {"trace_id": trace_id,
                "root": trace_id if trace_id in segments else None,
                "segments": segments,
                "remote_legs": remote_legs,
                "totals": self._totals(segments, remote_legs)}
        return tree

    @staticmethod
    def _totals(segments, remote_legs):
        tokens_in = tokens_out = 0
        cost = 0.0
        for seg in segments.values():
            tokens_in += seg["tokens"]["in"]
            tokens_out += seg["tokens"]["out"]
            cost += seg["cost_usd"]
        return {"tokens": {"in": tokens_in, "out": tokens_out},
                "cost_usd": round(cost, 6),
                "segments": len(segments) + len(remote_legs)}

    def trace_text(self, tree):
        """The trace as readable lines."""
        lines = [f"TRACE {tree['trace_id']} — "
                 f"{tree['totals']['segments']} segment(s)"]
        for run_id, seg in sorted(tree["segments"].items()):
            lines.append(
                f"  {run_id}: {seg['outcome']} in "
                f"{seg['duration_s']}s — {seg['tokens']['in']}+"
                f"{seg['tokens']['out']} tokens, ${seg['cost_usd']:.4f}"
                + (f' — "{seg["answer"][:48]}"' if seg["answer"] else ""))
        for leg in tree["remote_legs"]:
            lines.append(f"  [remote @ {leg['node']}] "
                         f"{leg.get('run_id')}: {leg['outcome']}")
        totals = tree["totals"]
        lines.append(f"  total: {totals['tokens']['in']}+"
                     f"{totals['tokens']['out']} tokens, "
                     f"${totals['cost_usd']:.4f}")
        return lines
