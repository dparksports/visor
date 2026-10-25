"""The scheduler: RunManager with its own system journal (M1).

The OS journals itself with the same Ledger class — sched.* records form the
authority trail for every run the system executes. Per-run journals stay
single-writer; appends to the shared system journal are serialized by a lock
inside RunManager.
"""

import json
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from agent import Agent
from ledger import Ledger
from model import CannedModel
from protocol import (QUOTA_EXCEEDED, SCHED_PREEMPTED, RUN_FORKED,
    RUN_FINISHED, RUN_REPLAYED, RUN_RESUMED, RUN_STARTED,
    SCHED_COMPLETED, SCHED_DEQUEUED, SCHED_ENQUEUED, WORKFLOW_PLAN,
    TRAIN_CHECKPOINT, TRAIN_EPOCH, TRAIN_FINISHED, TRAIN_STARTED,
)
from registry import Registry
from trainer import ToyTrainer


class QuotaExceeded(Exception):
    """M7-4: the project's token quota is exhausted; submission refused."""


def _subst(value, params):
    """Recursive {{name}} substitution (same templating rules as skills)."""
    if isinstance(value, str):
        for key, val in (params or {}).items():
            value = value.replace("{{%s}}" % key, str(val))
        return value
    if isinstance(value, list):
        return [_subst(v, params) for v in value]
    if isinstance(value, dict):
        return {k: _subst(v, params) for k, v in value.items()}
    return value


def _step_included(step, params):
    """M39-0: a `when` clause includes a step only when the declared
    param matches. Conditions evaluate against the run's declared
    inputs at plan time — no runtime surprises."""
    when = step.get("when")
    if not when:
        return True
    actual = (params or {}).get(when["param"])
    if "equals" in when:
        return actual == when["equals"]
    if "in" in when:
        return actual in (when["in"] or [])
    raise ValueError(f"unsupported when clause: {when!r}")


def _expand_step(step, params):
    """M39-1: a `foreach` step fans out over a list input — one intent
    set per item, `{{<as>}}` substituted, in list order."""
    intents = []
    foreach = step.get("foreach")
    if not foreach:
        return [_subst(i, params) for i in step.get("intents", [])]
    items = (params or {}).get(foreach)
    if not isinstance(items, list):
        raise ValueError(f"foreach param {foreach!r} must be a list input")
    as_name = step.get("as") or foreach
    for item in items:
        scoped = dict(params or {})
        scoped[as_name] = item
        intents.extend(_subst(i, scoped) for i in step.get("intents", []))
    return intents


def _build_steps(manifest, params):
    steps = []
    for step in manifest.get("steps", []):
        if not _step_included(step, params):
            continue
        if step.get("kind") == "skill":
            steps.append({"kind": "intent",
                          "intent": {"kind": "skill.run",
                                     "skill_name": step["skill"],
                                     "params": _subst(step.get("params", {}),
                                                      params)},
                          "_id": f"wf-{step['name']}.1"})
        else:
            for n, intent in enumerate(_expand_step(step, params), 1):
                steps.append({"kind": "intent",
                              "intent": intent,
                              "_id": f"wf-{step['name']}.{n}"})
    steps.append({"kind": "final",
                  "answer": f"workflow {manifest['name']} complete"})
    return steps


def _plan(manifest, params):
    """M39-2: the resolved plan — which steps run and why — recorded
    before execution when the manifest uses conditions or expansion."""
    conditional = any(s.get("when") or s.get("foreach")
                      for s in manifest.get("steps", []))
    if not conditional:
        return None
    plan = []
    for step in manifest.get("steps", []):
        entry = {"name": step.get("name"),
                 "included": _step_included(step, params)}
        if step.get("foreach") and entry["included"]:
            entry["expanded_for"] = list(
                (params or {}).get(step["foreach"]) or [])
        plan.append(entry)
    return plan


def dry_run_report(goal, capabilities, steps, max_turns=20,
                   max_tokens=None):
    """M48: what WOULD this run do? Every intent decided against the
    declared capabilities; estimates only — nothing executes, nothing
    journals."""
    from monitor import decide
    from model import estimate_tokens
    steps = list(steps or [])
    verdicts = []
    would_finish = False
    for i, step in enumerate(steps):
        if step.get("kind") == "final":
            would_finish = True
            verdicts.append({"step": i, "kind": "final",
                             "decision": "finish",
                             "answer": step.get("answer", "")})
            continue
        intent = step.get("intent", {})
        decision = decide(intent, capabilities)
        verdicts.append({"step": i,
                         "kind": intent.get("kind", "?"),
                         "decision": decision["decision"],
                         "reason": decision.get("reason", "")})
    tokens = sum(estimate_tokens(json.dumps(s, sort_keys=True))
                 for s in steps)
    return {"goal": goal, "steps": len(steps), "verdicts": verdicts,
            "would_finish": would_finish,
            "estimated_tokens": tokens,
            "note": "dry run — an estimate of what would happen; nothing executed, nothing journaled"}


def drain_order(pending):
    """M45: fair share — distinct owners interleave round-robin first;
    within a lane, priority sorts (stably, so FIFO holds for ties). One
    owner's bulk never starves another owner's single run. Pure."""
    lanes = {}
    for spec in pending:
        lanes.setdefault(getattr(spec, "owner", None) or "", []).append(spec)
    for lane in lanes.values():
        lane.sort(key=lambda s: s.priority)
    owners = sorted(lanes, key=lambda o: min(
        (s.priority for s in lanes[o]), default=5))
    interleaved = []
    idx = 0
    while any(lanes.values()):
        owner = owners[idx % len(owners)]
        if lanes.get(owner):
            interleaved.append(lanes[owner].pop(0))
        idx += 1
        if idx > 10 * len(pending) + 10:
            break
    return interleaved


class RunSpec:
    def __init__(self, goal, capabilities, model=None, steps=None, run_id=None,
                 clock=None, max_turns=20, max_total_tokens=None,
                 job_kind="agent", priority=5, owner=None):
        self.owner = owner
        if job_kind == "agent" and model is None and steps is None:
            raise ValueError("RunSpec needs a model or canned steps")
        self.goal = goal
        self.capabilities = capabilities or {}
        self.model = model if model is not None else CannedModel(steps)
        self.steps = steps
        self.run_id = run_id
        self.clock = clock
        self.max_turns = max_turns
        self.max_total_tokens = max_total_tokens
        self.parent_run_id = None
        self.priority = priority
        self.job_kind = job_kind


class RunManager:
    """Submits and executes runs; every decision lands in the system journal.

    Dynamic submissions (a run spawning a child mid-execution) are picked up
    by the run_all() loop until the queue drains.
    """

    def __init__(self, runs_dir, max_workers=1, project=None,
                 project_quota_tokens=None):
        if project:
            base = os.path.join(runs_dir, "projects", project)
        else:
            base = runs_dir
        self.runs_dir = os.path.abspath(base)
        self.project = project
        self.project_quota_tokens = project_quota_tokens
        os.makedirs(self.runs_dir, exist_ok=True)
        self.sysj = Ledger(os.path.join(self.runs_dir, "system.journal.jsonl"))
        self.max_workers = max_workers
        self._lock = threading.Lock()
        self._id_lock = threading.Lock()
        self._allocated_run_ids = set()
        self._parked_specs = {}  # run_id -> spec (M23-2 in-memory resume)
        self._counter = 0
        self._queue = []
        self._sysj_open = False
        self._registry = None

    @property
    def registry(self) -> Registry:
        if self._registry is None:
            self._registry = Registry(self.runs_dir)
        return self._registry

    def _train_finished(self, run_id: str) -> bool:
        """True when a train journal exists for this id and already finished —
        such an id is done; a new submission must not resume it."""
        path = os.path.join(self.runs_dir, run_id, "journal.jsonl")
        if not os.path.exists(path):
            return False
        with open(path) as f:
            for line in f:
                if '"train.finished"' in line:
                    return True
        return False

    def submit_train(self, parent_run_id, intent_id, train_spec, model_name,
                     dataset_name, dataset_rows, epochs, lr,
                     checkpoint_every, slow_epoch_ms=0, suite_name=None,
                     adapter_name=None, parent_id=None, init_weights=None) -> str:
        """Fan-out into a governed training run (M3-2); finetune (M3-4) adds
        adapter publishing from the parent's weights. An unfinished journal
        with the same id resumes; a finished one gets a fresh suffix."""
        base = f"{parent_run_id}.train-{intent_id}"
        run_id = base
        suffix = 2
        while self._train_finished(run_id):
            run_id = f"{base}-{suffix}"
            suffix += 1
        spec = RunSpec(goal=f"train {model_name}", capabilities={},
                       run_id=run_id, job_kind="train")
        spec.train_spec = train_spec
        spec.model_name = model_name
        spec.dataset_name = dataset_name
        spec.dataset_rows = dataset_rows
        spec.epochs = epochs
        spec.lr = lr
        spec.checkpoint_every = checkpoint_every
        spec.slow_epoch_ms = slow_epoch_ms
        spec.suite_name = suite_name
        spec.adapter_name = adapter_name
        spec.parent_id = parent_id
        spec.init_weights = init_weights
        spec.parent_run_id = parent_run_id
        return self.submit(spec)

    def _ensure_open(self):
        if not self._sysj_open:
            self.sysj.open()
            self._sysj_open = True

    def submit(self, spec: RunSpec) -> str:
        with self._lock:
            self._ensure_open()
            self.sysj.reload()  # seq/prev come from the file, not memory
            self._budget_check(spec)
            if self.project_quota_tokens is not None:
                used = sum(
                    int(r["payload"].get("tokens_in", 0))
                    + int(r["payload"].get("tokens_out", 0))
                    for r in self.sysj.records
                    if r["type"] == "sched.completed")
                if used >= self.project_quota_tokens:
                    self.sysj.append(QUOTA_EXCEEDED, {
                        "project": self.project,
                        "quota": {"max_tokens":
                                  self.project_quota_tokens},
                        "used": used})
                    raise QuotaExceeded(
                        f"project quota exhausted: {used} >= "
                        f"{self.project_quota_tokens} tokens")
            if spec.run_id is None:
                self._counter += 1
                spec.run_id = f"run-{self._counter}"
            payload = {"run_id": spec.run_id, "goal": spec.goal}
            if spec.parent_run_id:
                payload["parent_run_id"] = spec.parent_run_id
            self.sysj.append(SCHED_ENQUEUED, payload)
            self._queue.append(spec)
            return spec.run_id

    def submit_child(self, parent_run_id, intent_id, child_goal, child_steps,
                     child_capabilities, max_total_tokens=None) -> str:
        """Fan-out: build a child spec with narrowed capabilities. Children
        never inherit allow_spawn — stripped here, denied by the monitor."""
        caps = dict(child_capabilities or {})
        caps.pop("allow_spawn", None)
        spec = RunSpec(goal=child_goal, capabilities=caps,
                       steps=child_steps,
                       run_id=f"{parent_run_id}.child-{intent_id}",
                       max_total_tokens=max_total_tokens)
        spec.parent_run_id = parent_run_id
        # M34-0: children inherit the causal root so one trace id
        # threads the whole spawned tree — at ANY depth, the child's
        # trace is the parent run's trace (read from the parent's
        # journal), not merely the parent's run id
        parent_trace = None
        parent_journal = os.path.join(self.runs_dir, parent_run_id,
                                      "journal.jsonl")
        if os.path.isfile(parent_journal):
            with open(parent_journal) as f:
                for line in f:
                    if not line.strip():
                        continue
                    rec = json.loads(line)
                    if rec["type"] == "run.started":
                        parent_trace = rec["payload"].get("trace_id")
        spec.trace_id = parent_trace or parent_run_id
        return self.submit(spec)

    def drain(self) -> dict:
        """Execute any queued work (including dynamic submissions) to completion."""
        return self.run_all()

    def skill_requirements_for(self) -> dict:
        """Registry-derived skill requirements injected into capabilities
        (M4-3) so the monitor's subset check stays pure."""
        return {art["name"]: art["content"].get("required_capabilities", {})
                for art in self.registry.all("skill")}

    def model_access_for(self, run_id: str) -> dict:
        """Registry-derived access map injected into run capabilities (M3-3).
        The monitor stays pure — the scheduler boundary computes the view:
        'verified' for gated-and-passed artifacts, 'creator' for the run (or
        its submitting parent) that created them."""
        access = {}
        for kind in ("model", "adapter"):
            for art in self.registry.all(kind):
                created_by = art["lineage"]["created_by"]
                if self.registry.gate_status(art["name"]) == "verified":
                    access[art["name"]] = "verified"
                elif created_by == run_id or \
                        created_by.startswith(run_id + "."):
                    access[art["name"]] = "creator"
        return access

    def fork(self, source_run_id, from_seq, capabilities=None, goal=None,
             max_total_tokens=None, steps=None) -> str:
        """Time travel (M4-4): derive a child run from records 0..from_seq of
        the source. The child journal is a new file — re-chained with
        rewritten run ids and an explicit run.forked lineage record; the
        parent is untouched. Continuation: the child keeps the source's
        recorded responses for turns after the branch point; `steps` may
        supply a fresh script when the source never produced them (e.g. a
        budget cut)."""
        source_path = os.path.join(self.runs_dir, source_run_id,
                                   "journal.jsonl")
        if not os.path.exists(source_path):
            raise ValueError(f"unknown source run {source_run_id!r}")
        with open(source_path) as f:
            source = [json.loads(line) for line in f if line.strip()]
        if not isinstance(from_seq, int) or from_seq < 0 \
                or from_seq >= len(source):
            raise ValueError(f"from_seq {from_seq!r} outside source journal "
                             f"(0..{len(source) - 1})")
        child = f"{source_run_id}.fork-{from_seq}"
        n = 2
        while os.path.exists(os.path.join(self.runs_dir, child)):
            child = f"{source_run_id}.fork-{from_seq}-{n}"
            n += 1
        src_started = next(r for r in source if r["type"] == "run.started")
        if capabilities is None:
            capabilities = {
                k: v for k, v in
                src_started["payload"].get("capabilities", {}).items()
                if k != "allow_spawn"}
        child_goal = goal or src_started["payload"].get("goal", "")
        prefix = source[:from_seq + 1]
        prefix_turns = sum(1 for r in prefix if r["type"] == "model.turn")
        remaining = [r["payload"]["response"] for r in source[from_seq + 1:]
                     if r["type"] == "model.turn"]

        os.makedirs(os.path.join(self.runs_dir, child), exist_ok=True)
        child_journal = Ledger(
            os.path.join(self.runs_dir, child, "journal.jsonl"))
        child_journal.open()
        try:
            child_journal.append(RUN_STARTED, {
                "run_id": child, "goal": child_goal,
                "capabilities": capabilities,
                "fork_of": {"source_run_id": source_run_id,
                            "from_seq": from_seq}})
            child_journal.append(RUN_FORKED, {
                "run_id": child, "source_run_id": source_run_id,
                "from_seq": from_seq})
            for rec in prefix[1:]:  # skip the source's own run.started
                payload = rec["payload"]
                if isinstance(payload, dict) \
                        and payload.get("run_id") == source_run_id:
                    payload = dict(payload)
                    payload["run_id"] = child
                child_journal.append(rec["type"], payload)
        finally:
            child_journal.close()

        # material state branches too: the child inherits the source's
        # workspace as of the fork point (plain copy — POC COW)
        source_ws = os.path.join(self.runs_dir, source_run_id, "workspace")
        child_ws = os.path.join(self.runs_dir, child, "workspace")
        if os.path.isdir(source_ws):
            shutil.copytree(source_ws, child_ws, dirs_exist_ok=True)

        spec = RunSpec(goal=child_goal, capabilities=capabilities,
                       model=CannedModel(steps if steps is not None
                                         else remaining),
                       run_id=child, max_total_tokens=max_total_tokens)
        spec.parent_run_id = source_run_id
        self.submit(spec)
        self._fork_prefix_turns = getattr(self, "_fork_prefix_turns", {})
        self._fork_prefix_turns[child] = prefix_turns
        return child

    def _applied_capabilities(self, spec: RunSpec) -> dict:
        """The spec's capabilities plus the run's journaled grant history
        (M6-4): grants are events; the journal is the authority. The reload
        shares the append lock — a concurrent reload truncating the shared
        records view would corrupt seq numbering."""
        caps = dict(spec.capabilities)
        with self._lock:
            self.sysj.reload()
            for rec in self.sysj.records:
                payload = rec["payload"]
                if rec["type"] == "grant.granted" \
                        and payload.get("run_id") == spec.run_id:
                    caps.update(payload.get("capabilities") or {})
                elif rec["type"] == "grant.revoked" \
                        and payload.get("run_id") == spec.run_id:
                    caps.pop(payload.get("capability_key"), None)
        return caps

    def _budget_check(self, spec) -> None:
        """M38-1: a run whose capabilities name a budget artifact is
        admitted only if the project's derived spend fits the declared
        ceilings. Over-budget runs are denied at admission — on the
        record, with the numbers."""
        budget_name = (spec.capabilities or {}).get("budget")
        if not budget_name:
            return
        art = self.registry.by_name(budget_name)
        if art is None or art["kind"] != "budget":
            return
        from spend import project_spend, check_budget
        spend = project_spend(self.runs_dir)
        ok, reason = check_budget(spend["total"],
                                  dict(art["content"], name=budget_name))
        if not ok:
            from protocol import QUOTA_EXCEEDED
            reason = f"run {spec.run_id!r} denied: {reason}"
            self.sysj.append(QUOTA_EXCEEDED, {
                "run_id": spec.run_id, "budget": budget_name,
                "reason": reason})
            raise ValueError(reason)

    def _inject_policy(self, capabilities: dict) -> dict:
        """M25-1: resolve a run's `policy_pack` name into the pack's rules
        (injected under private keys the pure monitor reads). Unverified
        or unknown packs are ignored with a journaled note."""
        pack_name = capabilities.get("policy_pack")
        if not pack_name:
            return capabilities
        caps = dict(capabilities)
        art = self.registry.by_name(pack_name)
        if art is None or art["kind"] != "policy":
            caps["policy_note"] = (f"policy pack {pack_name!r} unknown "
                                   "or not a policy — defaults apply")
            return caps
        caps["_policy_rules"] = art["content"]["rules"]
        return caps

    def parked_runs(self) -> dict:
        """M23-2: {run_id: event} for runs whose latest lifecycle record
        is a run.parked with no finish or resume after it. Derived from
        the journals on disk — durable across restarts."""
        import json
        out = {}
        for name in sorted(os.listdir(self.runs_dir)):
            jp = os.path.join(self.runs_dir, name, "journal.jsonl")
            if not os.path.isfile(jp):
                continue
            event = None
            parked = False
            with open(jp) as f:
                for line in f:
                    if not line.strip():
                        continue
                    rec = json.loads(line)
                    rtype = rec["type"]
                    if rtype == "run.parked":
                        event = rec["payload"]["event"]
                        parked = True
                    elif rtype in ("run.finished", "run.resumed"):
                        event = None
                        parked = False
            if parked and event:
                out[name] = event
        return out

    def resume_event(self, event: str, specs: dict = None) -> list:
        """M23-2: re-submit every parked run waiting on `event`. Specs
        come from this manager's memory, or the caller after a restart,
        or — for canned runs (M26-2) — reconstructed from the spec that
        the run itself journaled in run.started. Does NOT drain."""
        resumed = []
        for run_id, parked_event in self.parked_runs().items():
            if parked_event != event:
                continue
            spec = (specs or {}).get(run_id) \
                or self._parked_specs.get(run_id)
            if spec is None:
                spec = self._spec_from_journal(run_id)
            if spec is None:
                continue
            self.submit(spec)
            resumed.append(run_id)
        return resumed

    def _spec_from_journal(self, run_id):
        """M26-2: rebuild a canned RunSpec from the journaled spec."""
        import json
        jp = os.path.join(self.runs_dir, run_id, "journal.jsonl")
        if not os.path.isfile(jp):
            return None
        started = None
        with open(jp) as f:
            for line in f:
                if not line.strip():
                    continue
                rec = json.loads(line)
                if rec["type"] == "run.started":
                    started = rec["payload"]
        if not started or not (started.get("spec") or {}).get("steps"):
            return None  # provider-model runs need the caller's model
        from model import CannedModel
        spec_payload = started["spec"]
        return RunSpec(goal=started["goal"], run_id=run_id,
                       capabilities=started.get("capabilities") or {},
                       model=CannedModel(spec_payload["steps"]),
                       max_total_tokens=spec_payload.get("max_total_tokens"))

    def run_workflow(self, manifest_name, params, parent_run_id="workflow",
                     caller_capabilities=None) -> str:
        """M6-1 + M9-3: execute a registered manifest as a governed plan.
        The supervisor's capabilities are the manifest's declaration merged
        with the INTERSECTION of the caller's grants — a workflow can never
        exceed what the caller holds (the monitor still enforces)."""
        from manifest import check_coverage, validate_manifest
        art = self.registry.by_name(manifest_name)
        if art is None or art["kind"] != "workflow":
            raise ValueError(f"unknown workflow {manifest_name!r}")
        manifest = art["content"]
        validate_manifest(manifest)
        check_coverage(manifest)
        missing = [i for i in manifest.get("inputs", [])
                   if i not in (params or {})]
        if missing:
            raise ValueError(f"missing workflow params: {missing}")
        import hashlib
        from protocol import canonicalize
        params_hash = hashlib.sha256(
            canonicalize(params or {})).hexdigest()[:12]
        # O3: identical (parent, workflow, params) submissions must not
        # share a journal. First id stays deterministic; collisions get a
        # per-invocation suffix. The existence check + submit pair is
        # serialized in-process by _id_lock.
        base = f"{parent_run_id}.wf-{manifest['name']}-{params_hash}"
        with self._id_lock:
            run_id = base
            n = 1
            while run_id in self._allocated_run_ids or os.path.exists(
                    os.path.join(self.runs_dir, run_id, "journal.jsonl")):
                n += 1
                run_id = f"{base}-{n}"
            self._allocated_run_ids.add(run_id)
        readonly = manifest.get("readonly") is True
        replay_source = None
        if readonly:
            replay_source = self._replayable_run(manifest, art, params)
        caps = {}
        for key, val in manifest.get("capabilities_required", {}).items():
            if caller_capabilities is None:
                # operator trust: the direct API caller IS the operator
                caps[key] = val
            elif isinstance(val, list):
                caps[key] = sorted(
                    set(val) & set(caller_capabilities.get(key) or []))
            elif isinstance(val, bool):
                caps[key] = bool(val and caller_capabilities.get(key))
            else:
                caps[key] = val
        plan = _plan(manifest, params)
        if plan is not None:
            self.sysj.open()  # lazily-opened journal (M24 lesson)
            self.sysj.append(WORKFLOW_PLAN, {
                "run_id": run_id, "manifest": manifest["name"],
                "plan": plan})
        spec = RunSpec(goal=f"workflow {manifest['name']}",
                       capabilities=caps,
                       steps=[] if replay_source
                       else _build_steps(manifest, params),
                       run_id=run_id,
                       job_kind="workflow_replay" if replay_source
                       else "workflow")
        spec.outputs = [_subst(o, params) for o in manifest.get("outputs", [])]
        spec.params = params
        spec.readonly = readonly
        spec.replay_source = replay_source
        spec.manifest = manifest
        spec.manifest_id = art["artifact_id"]
        spec.parent_run_id = parent_run_id
        return self.submit(spec)

    def _replayable_run(self, manifest, art, params):
        """M7-3: a prior finished run of this readonly workflow whose inputs
        are still fresh (every fetched source re-observes to the same hash
        that was verified when it ran)."""
        import hashlib as _hashlib
        from effector import Effector
        effector = Effector(self.runs_dir)
        urls = [i["url"] for step in manifest.get("steps", [])
                if step.get("kind") == "intents"
                for i in step.get("intents", [])
                if i.get("kind") == "fetch_url"]
        if not urls:
            urls = [None]  # no fetches: nothing to go stale
        cache_entries = [a["content"] for a in
                         self.registry.all("workflow_cache")
                         if a["content"].get("manifest_id")
                         == art["artifact_id"]]
        for entry in cache_entries:
            sources = entry.get("sources", {})
            if set(sources) != set(u for u in urls if u):
                continue
            fresh = True
            for url, content_hash in sources.items():
                if url is None:
                    continue
                fresh_content = effector.reobserve("web", url)
                actual = "sha256:" + _hashlib.sha256(
                    (fresh_content or "").encode("utf-8")).hexdigest()
                if fresh_content is None or actual != content_hash:
                    fresh = False
                    break
            if fresh:
                return entry["run_id"]
        return None

    def _workflow_key(self, manifest_id, params):
        import hashlib
        from protocol import canonicalize
        return "sha256:" + hashlib.sha256(canonicalize(
            {"manifest_id": manifest_id, "params": params})).hexdigest()

    def _record_workflow_cache(self, spec: RunSpec, manifest: dict) -> None:
        """After a readonly workflow finishes: journal the replay key with
        the content hashes of the facts its fetches verified."""
        import hashlib
        from protocol import canonicalize
        urls = [i.get("url") for step in manifest.get("steps", [])
                if step.get("kind") == "intents"
                for i in step.get("intents", [])
                if i.get("kind") == "fetch_url"]
        sources = {}
        for url in urls:
            for fact in self.registry.all("fact"):
                if fact["content"].get("source_ref") == url:
                    sources[url] = fact["content"].get("content_sha256")
        key = self._workflow_key(spec.manifest_id, spec.params)
        self.registry.register(
            "workflow_cache", f"wf-cache:{key[:24]}",
            {"key": key, "manifest_id": spec.manifest_id,
             "run_id": spec.run_id, "sources": sources},
            created_by=spec.run_id)

    def _execute(self, spec: RunSpec) -> str:
        with self._lock:
            self.sysj.append(SCHED_DEQUEUED, {
                "run_id": spec.run_id,
                "worker": threading.current_thread().name})
        if spec.job_kind == "workflow_replay":
            outcome, answer = self._replay_workflow(spec)
            tokens_in = tokens_out = 0
        elif spec.job_kind == "train":
            outcome, answer = self._run_training(spec)
            tokens_in = tokens_out = 0
        else:
            run_dir = os.path.join(self.runs_dir, spec.run_id)
            agent = Agent(
                journal_path=os.path.join(run_dir, "journal.jsonl"),
                run_id=spec.run_id,
                goal=spec.goal,
                capabilities=self._inject_policy(
                    self._applied_capabilities(spec)),
                model=spec.model,
                workspace=os.path.join(run_dir, "workspace"),
                clock=spec.clock,
                max_turns=spec.max_turns,
                max_total_tokens=spec.max_total_tokens,
                read_roots=spec.capabilities.get("allow_read_paths") or [],
                run_manager=self,
                trace_id=getattr(spec, "trace_id", None))
            try:
                finished = agent.run()
                if isinstance(finished, dict) and finished.get("__waiting__"):
                    if finished.get("parked"):
                        # M23-2: the run parked itself on a named event;
                        # keep its spec so the event can resume it
                        answer = f"parked on event: {finished.get('event')}"
                        outcome = "parked"
                        self._parked_specs[spec.run_id] = spec
                    else:
                        answer = (f"waiting for approval: "
                                  f"{finished.get('intent_id')}")
                        outcome = "waiting"
                else:
                    answer = finished["payload"]["answer"]
                    outcome = ("budget_exhausted" if "budget" in answer
                               else "finished")
                    if spec.job_kind == "workflow":
                        missing = [o for o in getattr(spec, "outputs", [])
                                   if not os.path.exists(
                                       os.path.join(run_dir, "workspace", o))]
                        if missing:
                            answer = f"missing outputs: {missing}"
                            outcome = "failed"
                        elif spec.readonly:
                            self._record_workflow_cache(spec, spec.manifest)
                    cache_policy = spec.capabilities.get("cache_policy")
                    if isinstance(cache_policy, dict) and \
                            cache_policy.get("persist") and \
                            getattr(agent, "turn_cache", None) is not None:
                        agent.turn_cache.publish(spec.run_id)
            except Exception as e:  # noqa: BLE001 — isolation is the point
                answer = f"{type(e).__name__}: {e}"
                outcome = "failed"
            tokens_in = tokens_out = 0
            for rec in agent.journal.records:
                if rec["type"] == "model.turn":
                    usage = rec["payload"].get("usage") or {}
                    tokens_in += int(usage.get("input_tokens") or 0)
                    tokens_out += int(usage.get("output_tokens") or 0)
        with self._lock:
            self.sysj.append(SCHED_COMPLETED, {
                "run_id": spec.run_id, "outcome": outcome,
                "answer": answer[:80],
                "tokens_in": tokens_in, "tokens_out": tokens_out})
        return outcome

    def _replay_workflow(self, spec: RunSpec):
        """M7-3: a readonly workflow whose inputs are provably unchanged is
        replayed from its prior run — journaled, not silently skipped."""
        run_dir = os.path.join(self.runs_dir, spec.run_id)
        journal = Ledger(os.path.join(run_dir, "journal.jsonl"),
                         clock=spec.clock)
        journal.open()
        try:
            journal.append(RUN_STARTED, {
                "run_id": spec.run_id, "goal": spec.goal,
                "capabilities": spec.capabilities})
            journal.append(RUN_REPLAYED, {
                "run_id": spec.run_id, "of_run_id": spec.replay_source})
            src_ws = os.path.join(self.runs_dir, spec.replay_source,
                                  "workspace")
            dst_ws = os.path.join(run_dir, "workspace")
            if os.path.isdir(src_ws):
                shutil.copytree(src_ws, dst_ws, dirs_exist_ok=True)
            answer = f"replayed from {spec.replay_source}"
            journal.append(RUN_FINISHED, {"run_id": spec.run_id,
                                          "answer": answer})
            return "finished", answer
        finally:
            journal.close()

    def _run_training(self, spec: RunSpec):
        """A TrainJob: journaled, checkpointed, resumable (M3-2)."""
        run_dir = os.path.join(self.runs_dir, spec.run_id)
        journal = Ledger(os.path.join(run_dir, "journal.jsonl"),
                         clock=spec.clock)
        journal.open()
        try:
            job_id = spec.run_id
            started = finished_record = None
            last_checkpoint = None
            for rec in journal.records:
                rtype, payload = rec["type"], rec["payload"]
                if rtype == TRAIN_STARTED:
                    started = rec
                elif rtype == TRAIN_FINISHED:
                    finished_record = rec
                elif rtype == TRAIN_CHECKPOINT:
                    last_checkpoint = payload
            if finished_record is not None:
                return ("finished",
                        finished_record["payload"].get("answer", "trained"))
            if started is None:
                dataset = self.registry.by_name(spec.dataset_name)
                journal.append(TRAIN_STARTED, {
                    "job_id": job_id, "spec": spec.train_spec,
                    "dataset_id": dataset["artifact_id"] if dataset else None,
                    "epochs": spec.epochs, "lr": spec.lr})
            else:
                journal.append(RUN_RESUMED, {
                    "run_id": spec.run_id,
                    "from_seq": journal.cursor - 1})
            init = None
            if last_checkpoint:
                with open(os.path.join(run_dir, "workspace",
                                       last_checkpoint["artifact_path"])) as f:
                    init = json.load(f)
            elif spec.init_weights:
                init = dict(spec.init_weights)
                init["epoch"] = -1
            store_dir = os.path.join(run_dir, "workspace", "artifacts")
            os.makedirs(store_dir, exist_ok=True)

            def on_epoch(epoch, loss):
                journal.append(TRAIN_EPOCH, {"job_id": job_id,
                                             "epoch": epoch, "loss": loss})

            def on_checkpoint(epoch, weights):
                artifact_path = f"artifacts/checkpoint-{epoch}.json"
                with open(os.path.join(run_dir, "workspace", artifact_path),
                          "w") as f:
                    json.dump(weights, f, sort_keys=True)
                journal.append(TRAIN_CHECKPOINT, {
                    "job_id": job_id, "epoch": epoch,
                    "artifact_path": artifact_path})

            if spec.slow_epoch_ms:
                base_on_epoch = on_epoch

                def on_epoch(epoch, loss):
                    time.sleep(spec.slow_epoch_ms / 1000.0)
                    base_on_epoch(epoch, loss)

            result = ToyTrainer().train(
                spec.dataset_rows, spec.epochs, spec.lr, init=init,
                on_epoch=on_epoch, on_checkpoint=on_checkpoint,
                checkpoint_every=spec.checkpoint_every)
            if spec.adapter_name:
                registered = self.registry.register(
                    "adapter", spec.adapter_name,
                    {"parent_id": spec.parent_id,
                     "weights": {"w": result["w"], "b": result["b"]}},
                    created_by=spec.run_id, parents=[spec.parent_id],
                    gate={"suite_name": spec.suite_name}
                    if spec.suite_name else None)
            else:
                model_content = {
                    "weights": {"w": result["w"], "b": result["b"]},
                    "spec": spec.train_spec,
                    "dataset_name": spec.dataset_name}
                dataset_art = self.registry.by_name(spec.dataset_name)
                registered = self.registry.register(
                    "model", spec.model_name, model_content,
                    created_by=spec.run_id,
                    parents=[dataset_art["artifact_id"]]
                    if dataset_art else None,
                    gate={"suite_name": spec.suite_name} if spec.suite_name
                    else None)
            journal.append(TRAIN_FINISHED, {
                "job_id": job_id, "epochs": spec.epochs,
                "final_loss": result["final_loss"],
                "model_name": spec.model_name,
                "artifact_id": registered["artifact_id"]})
            answer = (f"model registered: {spec.model_name} -> "
                      f"{registered['artifact_id']}")
            journal.append(RUN_FINISHED, {"run_id": spec.run_id,
                                          "answer": answer})
            return "finished", answer
        finally:
            journal.close()

    def run_all(self, max_workers=None) -> dict:
        """Execute the queue until it drains, including dynamic submissions."""
        with self._lock:
            self._ensure_open()
        workers = max_workers or self.max_workers
        outcomes = {}
        try:
            if workers <= 1:
                while True:
                    with self._lock:
                        pending, self._queue = self._queue, []
                    if not pending:
                        break
                    pending = drain_order(pending)
                    for spec in pending:
                        outcomes[spec.run_id] = self._execute(spec)
            else:
                with ThreadPoolExecutor(max_workers=workers,
                                        thread_name_prefix="worker") as pool:
                    while True:
                        with self._lock:
                            pending, self._queue = self._queue, []
                        if not pending:
                            break
                        pending = drain_order(pending)
                        futures = [pool.submit(self._execute, s)
                                   for s in pending]
                        for f in futures:
                            f.result()
            with self._lock:
                for rec in self.sysj.records:
                    if rec["type"] == SCHED_COMPLETED:
                        outcomes[rec["payload"]["run_id"]] = \
                            rec["payload"]["outcome"]
            return outcomes
        finally:
            # win32 cannot delete open files — release the journals on
            # drain there. POSIX keeps the M50 behavior (open across
            # drains): the concurrency soak depends on stable fds.
            if os.name == "nt":
                self.close()
                if self._registry is not None:
                    self._registry.close()

    def close(self):
        if self._sysj_open:
            self.sysj.close()
            self._sysj_open = False


def agent_reputation(sysj_records) -> dict:
    """M19-2: compute per-agent reputation from system journal records."""
    from collections import defaultdict
    stats = defaultdict(lambda: {"finished": 0, "failed": 0,
                                  "budget_exhausted": 0, "waiting": 0,
                                  "total_tokens": 0})
    for rec in sysj_records:
        if rec["type"] != "sched.completed":
            continue
        p = rec["payload"]
        # agent = run_id prefix before first "."
        agent = p["run_id"].split(".")[0] if "." in p["run_id"] else p["run_id"]
        outcome = p.get("outcome", "unknown")
        stats[agent][outcome] = stats[agent].get(outcome, 0) + 1
        stats[agent]["total_tokens"] += (int(p.get("tokens_in") or 0) +
                                         int(p.get("tokens_out") or 0))
    result = {}
    for agent, s in stats.items():
        total = sum(v for k, v in s.items() if k in ("finished", "failed",
                                                      "budget_exhausted",
                                                      "waiting"))
        result[agent] = {
            "total_runs": total,
            "finished": s.get("finished", 0),
            "failed": s.get("failed", 0),
            "budget_exhausted": s.get("budget_exhausted", 0),
            "waiting": s.get("waiting", 0),
            "total_tokens": s.get("total_tokens", 0),
            "completion_rate": round(s.get("finished", 0) / total, 3)
                               if total else 0.0,
        }
    return result
