"""Remote compute dispatch (M13-1): a file-based job queue for training
and evaluation work. Workers poll the dispatch directory, claim jobs, and
write results back. The dispatching manager's run resumes when the result
appears.
"""

import json
import os
import shutil


class Dispatcher:
    def __init__(self, dispatch_dir: str):
        self.dispatch_dir = os.path.abspath(dispatch_dir)
        self.pending = os.path.join(self.dispatch_dir, "pending")
        self.claimed = os.path.join(self.dispatch_dir, "claimed")
        self.results = os.path.join(self.dispatch_dir, "results")
        for d in (self.pending, self.claimed, self.results):
            os.makedirs(d, exist_ok=True)

    def submit(self, job_id: str, spec: dict) -> str:
        path = os.path.join(self.pending, f"{job_id}.json")
        with open(path, "w") as f:
            json.dump({"job_id": job_id, "spec": spec}, f, sort_keys=True)
        return path

    def claim(self) -> dict:
        """Claim the oldest pending job (FIFO). Returns the spec or None."""
        for name in sorted(os.listdir(self.pending)):
            if not name.endswith(".json"):
                continue
            src = os.path.join(self.pending, name)
            dst = os.path.join(self.claimed, name)
            shutil.move(src, dst)
            with open(dst) as f:
                return json.load(f)
        return None

    def complete(self, job_id: str, result: dict) -> None:
        path = os.path.join(self.results, f"{job_id}.result.json")
        with open(path, "w") as f:
            json.dump({"job_id": job_id, "result": result}, f, sort_keys=True)

    def requeue_stale(self) -> int:
        """M37-3: a peer killed between claim and complete leaves its job
        in claimed/ with no result — return every such job to pending so
        a worker can finish it. Returns the number requeued."""
        requeued = 0
        for name in sorted(os.listdir(self.claimed)):
            if not name.endswith(".json"):
                continue
            job_id = name[:-len(".json")]
            if os.path.exists(os.path.join(self.results,
                                           f"{job_id}.result.json")):
                continue  # the work finished; nothing to redo
            job_path = os.path.join(self.claimed, name)
            with open(job_path) as f:
                job = json.load(f)
            os.remove(job_path)
            with open(os.path.join(self.pending, name), "w") as f:
                json.dump(job, f, sort_keys=True)
            requeued += 1
        return requeued

    def poll_result(self, job_id: str):
        path = os.path.join(self.results, f"{job_id}.result.json")
        if os.path.exists(path):
            with open(path) as f:
                return json.load(f).get("result")
        return None
