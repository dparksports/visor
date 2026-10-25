"""The memory index: semantic memory derived from journals (M4-0).

Derived state — deleting it rebuilds byte-identically from journals. The
journals are the memory; the index is a cache with a rebuild guarantee.
"""

import json
import os
import re

_TOKEN = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> set:
    return set(_TOKEN.findall(text.lower()))


def _record_doc(run_id: str, rec: dict):
    rtype, payload = rec["type"], rec["payload"]
    if rtype == "run.started":
        return f"goal: {payload.get('goal', '')}"
    if rtype == "effect.executed":
        r = payload.get("receipt", {})
        kind = r.get("kind")
        if r.get("truncated"):
            return (f"{kind} result ref {r.get('ref')} "
                    f"preview {r.get('preview', '')}")
        if kind == "write_file":
            return f"wrote {r.get('path')} ({r.get('bytes_written')} bytes)"
        if kind == "run_command":
            return (f"ran {' '.join(r.get('argv', []))} "
                    f"exit {r.get('exit_code')}")
        if kind == "read_file":
            return f"read {r.get('path')} ({r.get('bytes_read')} bytes)"
        if kind == "fetch_url":
            return f"fetched {r.get('url')} ({r.get('bytes')} bytes)"
        if kind == "memory_recall":
            return f"recalled memory ({len(r.get('hits', []))} hits)"
        return f"{kind} effect"
    if rtype == "intent.denied":
        return f"denied {payload.get('intent_id')}: {payload.get('reason')}"
    if rtype == "run.finished":
        return f"finished: {payload.get('answer')}"
    if rtype == "claim.observed":
        return (f"claim from {payload.get('source_ref')} "
                f"({payload.get('source_kind')})")
    if rtype == "claim.verdict":
        return f"claim verdict {payload.get('verdict')} via {payload.get('method')}"
    if rtype == "run.spawned":
        return (f"spawned child {payload.get('child_run_id')}: "
                f"{payload.get('child_goal')}")
    if rtype == "train.finished":
        return (f"trained model {payload.get('model_name')} "
                f"(final loss {payload.get('final_loss')})")
    if rtype == "sched.completed":
        return (f"run {payload.get('run_id')} completed: "
                f"{payload.get('outcome')}")
    if rtype == "registry.published":
        return f"published {payload.get('kind')} {payload.get('name')}"
    if rtype == "run.forked":
        return (f"forked from {payload.get('source_run_id')} "
                f"at seq {payload.get('from_seq')}")
    if rtype == "run.replayed":
        return f"replayed {payload.get('of_run_id')}"
    if rtype == "grant.granted":
        return f"granted {json.dumps(payload.get('capabilities'))} to {payload.get('run_id')}"
    if rtype == "quota.exceeded":
        return f"quota exceeded for {payload.get('project') or 'project'}"
    return None


class MemoryIndex:
    def __init__(self, runs_dir: str):
        self.runs_dir = os.path.abspath(runs_dir)
        self.path = os.path.join(self.runs_dir, "memory-index.json")
        self.docs = []  # [{run_id, seq, text}]

    def index_journal(self, run_id: str, records) -> "MemoryIndex":
        for rec in records:
            text = _record_doc(run_id, rec)
            if text:
                self.docs.append({"run_id": run_id, "seq": rec["seq"],
                                  "text": text})
        return self

    def search(self, query: str, k: int = 5) -> list:
        qtokens = tokenize(query)
        scored = []
        for doc in self.docs:
            score = len(qtokens & tokenize(doc["text"]))
            if score:
                scored.append((score, doc["seq"], doc))
        scored.sort(key=lambda item: (-item[0], -item[1]))
        return [{"run_id": doc["run_id"], "seq": doc["seq"], "score": score,
                 "snippet": doc["text"][:120]}
                for score, _, doc in scored[:k]]

    def rebuild(self) -> "MemoryIndex":
        self.docs = []
        if os.path.isdir(self.runs_dir):
            for name in sorted(os.listdir(self.runs_dir)):
                journal = os.path.join(self.runs_dir, name, "journal.jsonl")
                if not os.path.isfile(journal):
                    continue
                with open(journal) as f:
                    records = [json.loads(line) for line in f if line.strip()]
                self.index_journal(name, records)
            system = os.path.join(self.runs_dir, "system.journal.jsonl")
            if os.path.isfile(system):
                with open(system) as f:
                    records = [json.loads(line) for line in f if line.strip()]
                self.index_journal("system", records)
        self.save()
        return self

    def save(self) -> None:
        os.makedirs(self.runs_dir, exist_ok=True)
        with open(self.path, "w") as f:
            json.dump({"docs": self.docs}, f, sort_keys=True, indent=1)

    def load(self) -> "MemoryIndex":
        if os.path.exists(self.path):
            with open(self.path) as f:
                self.docs = json.load(f)["docs"]
        return self
