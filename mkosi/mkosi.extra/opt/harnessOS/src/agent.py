"""The agent loop: context -> model -> intent -> monitor -> effect, all journaled.

The loop never executes an effect without journaling the admission first, and
never touches the filesystem except through the effector. Resume = replay the
journal, reprocess dangling work, continue at the next model turn.
"""

import hashlib
import json
import os

from attenuate import usage_from_records
from context import build_context
from effector import Effector
from fencing import NON_IDEMPOTENT_KINDS, mint_fence, resume_effect_action
from ledger import Ledger
from model import estimate_tokens
from monitor import decide
from protocol import (
    AGENT_MESSAGE, CLAIM_OBSERVED, CLAIM_VERDICT, DECISION_HUMAN,
    EFFECT_COMMIT, EFFECT_EXECUTED, EFFECT_SUPERSEDED, INTENT_ADMITTED,
    INTENT_ASKED, INTENT_DENIED, INTENT_PROPOSED, MODEL_TURN,
    NEGOTIATION_ACCEPTED, NEGOTIATION_REJECTED, RUN_FINISHED, RUN_PARKED,
    RUN_RESUMED, RUN_SPAWNED, RUN_STARTED, RUN_WAITING,
    claim_id as compute_claim_id,
)


class Agent:
    def __init__(self, journal_path, run_id, goal, capabilities, model,
                 workspace, clock=None, max_turns=20, max_total_tokens=None,
                 read_roots=None, run_manager=None, trace_id=None,
                 mode=None, device_bus=None, update_state=None):
        self.run_id = run_id
        # M34-0: the causal root — a spawned/dispatched run inherits its
        # parent's trace; a root run traces to itself
        self.trace_id = trace_id or run_id
        self.goal = goal
        self.capabilities = capabilities
        self.model = model
        self.max_turns = max_turns
        self.max_total_tokens = max_total_tokens
        self.run_manager = run_manager
        self.mode = mode  # SPEC v3: degradation-ladder mode, or None
        # SPEC v3: compile the grant into an egress ACL once — the
        # effector enforces reachability, the monitor decides admission;
        # same data, two doors (defense in depth).
        from egress import compile_acl
        allow_domains = (capabilities or {}).get("allow_domains") \
            if isinstance(capabilities, dict) else None
        self.journal = Ledger(journal_path, clock=clock)
        self.effector = Effector(workspace, read_roots=read_roots,
                                 run_manager=run_manager,
                                 egress=compile_acl(allow_domains)
                                 if allow_domains else None,
                                 device_bus=device_bus,
                                 update_state=update_state)

    def run(self) -> dict:
        """Run (or resume) to completion; returns the run.finished record."""
        self.journal.open()
        try:
            clock = self.journal.clock
            if hasattr(clock, "bind"):
                clock.bind(self.journal)
            state = self._replay()
            if state["finished"] is not None:
                return state["finished"]

            # SPEC v3: the degradation mode rides as a private capability
            # key — the monitor consults it, the journal never sees it.
            if self.mode and self.mode != "normal":
                self.capabilities = dict(self.capabilities)
                self.capabilities["_mode"] = self.mode

            if state["started"] is None:
                # journal the public capability view only — injected
                # policy internals (underscore keys) stay out of the log
                public_caps = {k: v for k, v in self.capabilities.items()
                               if not k.startswith("_")}
                # M26-2: the spec rides in the journal, so a parked run
                # can be reconstructed after a full restart (canned runs;
                # provider runs record their model kind and still need
                # the caller to re-supply the model)
                self.journal.append(RUN_STARTED, {
                    "run_id": self.run_id, "goal": self.goal,
                    "capabilities": public_caps,
                    "trace_id": self.trace_id,
                    "spec": {
                        "steps": getattr(self.model, "steps", None),
                        "model_kind": type(self.model).__name__,
                        "max_total_tokens": self.max_total_tokens,
                    },
                })
            else:
                # O4: at-least-once redelivery must be visible in the
                # audit trail — name exactly what the resume re-processes
                redelivers = []
                if state["trailing_turn"] is not None:
                    redelivers.append(
                        f"model.turn:{state['trailing_turn']['index']}")
                if state["pending_intent"] is not None:
                    redelivers.append(
                        f"intent:{state['pending_intent']['intent_id']}")
                if state["admitted_not_executed"] is not None:
                    redelivers.append(
                        f"effect:{state['admitted_not_executed']['intent_id']}")
                self.journal.append(RUN_RESUMED, {
                    "run_id": self.run_id,
                    "from_seq": self.journal.cursor - 1,
                    "redelivers": redelivers,
                })

            # human decisions on quarantined claims land before anything else
            self._apply_human_claim_verdicts()
            cache_policy = self.capabilities.get("cache_policy")
            if cache_policy and not hasattr(self, "turn_cache"):
                from turncache import TurnCache
                self.turn_cache = TurnCache(
                    os.path.dirname(os.path.dirname(self.journal.path)),
                    self._model_name(),
                    registry=self.run_manager.registry
                    if self.run_manager else None)

            # Reprocess dangling work left by a crash (SPEC.md resume
            # semantics). Order matters: a trailing model.turn whose response
            # was never processed is re-emitted first (the journaled response
            # is replayed — the model is not called again), then dangling
            # intents, then unexecuted admitted effects.
            if state["trailing_turn"] is not None:
                t = state["trailing_turn"]
                response = t["response"]
                if response.get("kind") == "intent":
                    intent_id = response.get("_id") or \
                        f"intent-{t['index'] + 1}"
                    receipt = self._process_intent(response["intent"],
                                                   intent_id)
                    if receipt and receipt.get("__waiting__"):
                        return receipt  # full marker: parking included
                elif response.get("kind") == "final":
                    return self.journal.append(RUN_FINISHED, {
                        "run_id": self.run_id, "answer": response["answer"]})
            if state["pending_intent"] is not None:
                pending = state["pending_intent"]
                receipt = self._process_intent(pending["intent"],
                                               pending["intent_id"])
                if receipt and receipt.get("__waiting__"):
                    return receipt  # full marker: parking included
            elif state["admitted_not_executed"] is not None:
                dangling = state["admitted_not_executed"]
                # SPEC v3: the fence decides. A durable commit without a
                # receipt is SUPERSEDED — never re-executed (the effect
                # may have happened; it will not happen twice). No commit
                # means no durable promise: execute now, fenced.
                action = resume_effect_action(
                    dangling["intent"], self.journal.records,
                    self.run_id, dangling["intent_id"])
                if action["action"] == "supersede":
                    self.journal.append(EFFECT_SUPERSEDED, {
                        "run_id": self.run_id,
                        "intent_id": dangling["intent_id"],
                        "fence": action["fence"],
                        "reason": "fenced commit without receipt — "
                                  "re-proposal required"})
                elif action["action"] == "execute":
                    receipt, effect_payload = self._execute_fenced(
                        dangling["intent"], dangling["intent_id"])
                    self.journal.append(EFFECT_EXECUTED, effect_payload)

            index = state["model_turns"]
            cumulative = state["cumulative_tokens"]
            while True:
                if self.run_manager is not None:
                    # Refresh the registry-derived capability view each turn
                    # (models created by this run become usable — M3-3).
                    self.capabilities = dict(self.capabilities)
                    self.capabilities["model_access"] = \
                        self.run_manager.model_access_for(self.run_id)
                    self.capabilities["skill_required"] = \
                        self.run_manager.skill_requirements_for()
                memory_hits = None
                if self.capabilities.get("allow_memory") and \
                        self.run_manager is not None:
                    # Recall is a gated syscall: proposed, decided, journaled.
                    receipt = self._process_intent(
                        {"kind": "memory.recall", "query": self.goal},
                        f"recall-{index}")
                    if receipt and receipt.get("__waiting__"):
                        return receipt  # full marker: parking included
                    if receipt:
                        memory_hits = receipt.get("hits")
                if index >= self.max_turns:
                    return self.journal.append(RUN_FINISHED, {
                        "run_id": self.run_id,
                        "answer": "turn budget exhausted"})
                cache_enabled = bool(cache_policy) and \
                    hasattr(self, "turn_cache")
                context_text = build_context(self.journal.records, self.goal,
                                             self.capabilities,
                                             memory_hits=memory_hits)
                projected = cumulative + estimate_tokens(context_text)
                if self.max_total_tokens is not None and \
                        projected > self.max_total_tokens:
                    return self.journal.append(RUN_FINISHED, {
                        "run_id": self.run_id, "answer": "budget exhausted"})
                # M7-2: model tiering — routine steps to the small tier
                tier = None
                model_obj = self.model
                policy_name = self.capabilities.get("model_policy")
                if policy_name and self.run_manager is not None and \
                        hasattr(self.model, "model_for"):
                    policy_art = self.run_manager.registry.by_name(policy_name)
                    if policy_art and policy_art["kind"] == "model_policy":
                        from tiering import classify
                        tier = classify(estimate_tokens(context_text),
                                        policy_art["content"].get("rule", {}))
                        model_obj = self.model.model_for(tier)
                response = None
                cached = False
                cache_key = None
                if cache_enabled:
                    cache_key = self.turn_cache.key(context_text)
                    response = self.turn_cache.get(cache_key)
                    cached = response is not None
                if response is None:
                    response = model_obj.turn(index, context_text)
                    if cache_enabled:
                        self.turn_cache.put(cache_key, response)
                usage = self._usage_for(context_text, response)
                if cached:
                    usage = {"input_tokens": 0, "output_tokens": 0}
                cumulative += usage["input_tokens"] + usage["output_tokens"]
                payload = {
                    "run_id": self.run_id, "index": index,
                    "response": response, "context": context_text,
                    "usage": usage,
                }
                if cache_enabled:
                    payload["cached"] = cached
                if tier is not None:
                    payload["tier"] = tier
                self.journal.append(MODEL_TURN, payload)
                if response.get("kind") == "intent":
                    intent_id = response.get("_id") or f"intent-{index + 1}"
                    receipt = self._process_intent(response["intent"],
                                                   intent_id)
                    if receipt and receipt.get("__waiting__"):
                        return receipt  # full marker: parking included
                    index += 1
                elif response.get("kind") == "final":
                    return self.journal.append(RUN_FINISHED, {
                        "run_id": self.run_id, "answer": response["answer"],
                    })
                else:
                    raise ValueError(
                        f"model returned unknown response kind: {response!r}")
        finally:
            self.journal.close()

    def _trace_id(self) -> str:
        """M34-0: the causal root of this run."""
        return self.trace_id

    def _model_name(self) -> str:
        """Identity used for turn-cache keys."""
        return getattr(self.model, "model_name", None) or \
            type(self.model).__name__

    def _execute_fenced(self, intent: dict, intent_id: str):
        """SPEC v3: a non-idempotent effect commits a durable fence
        BEFORE execution (sync=True flushes everything pending, including
        the admission); the receipt record carries the fence. Idempotent
        kinds ride v1 at-least-once semantics unchanged."""
        fence = None
        if intent.get("kind") in NON_IDEMPOTENT_KINDS:
            fence = mint_fence(self.run_id, intent_id)
            self.journal.append(EFFECT_COMMIT, {
                "run_id": self.run_id, "intent_id": intent_id,
                "fence": fence}, sync=True)
        receipt = self.effector.execute(intent, intent_id,
                                        run_id=self.run_id)
        payload = {"run_id": self.run_id, "intent_id": intent_id,
                   "receipt": receipt}
        if fence is not None:
            payload["fence"] = fence
        return receipt, payload

    def _process_intent(self, intent: dict, intent_id: str) -> dict:
        """Propose -> decide -> journal -> (execute -> journal). Returns the
        receipt when admitted, None when denied. Every intent — outer or
        skill-inner — is journaled through here."""
        self.journal.append(INTENT_PROPOSED, {
            "run_id": self.run_id, "intent_id": intent_id, "intent": intent,
        })
        # SPEC v3: attenuation reads usage from the journal at decision
        # time — the freshest possible view, still pure (data in).
        if isinstance(self.capabilities, dict) and \
                self.capabilities.get("grant") is not None:
            self.capabilities["_usage"] = usage_from_records(
                self.journal.records, self.run_id)
        decision = decide(intent, self.capabilities)
        if decision["decision"] == "ask":
            # M5-3: the monitor escalated to the human. Journal the ask,
            # park the run, and let the approval queue decide.
            ask_id, created = self._file_ask(intent_id, intent,
                                             decision["reason"])
            if created:
                self.journal.append(INTENT_ASKED, {
                    "run_id": self.run_id, "intent_id": intent_id,
                    "intent": intent, "reason": decision["reason"]})
            prior = self._ask_decision(intent_id)
            if prior is True:
                self.journal.append(INTENT_ADMITTED, {
                    "run_id": self.run_id, "intent_id": intent_id,
                    "capability": "human-approved",
                    "reason": "approved via approval queue"})
                receipt, effect_payload = self._execute_fenced(
                    intent, intent_id)
                self.journal.append(EFFECT_EXECUTED, effect_payload)
                waiting = self._maybe_claim(intent, receipt, intent_id)
                if receipt.get("kind") == "spawn_run":
                    self.journal.append(RUN_SPAWNED, {
                        "run_id": self.run_id,
                        "child_run_id": receipt["child_run_id"],
                        "child_goal": intent["child_goal"]})
                if waiting:
                    return waiting
                return receipt
            if prior is False:
                self.journal.append(INTENT_DENIED, {
                    "run_id": self.run_id, "intent_id": intent_id,
                    "reason": "rejected by human"})
                return None
            if prior is None:
                self.journal.append(RUN_WAITING, {
                    "run_id": self.run_id, "on": ask_id})
            return {"__waiting__": True, "intent_id": intent_id,
                    "reason": decision["reason"]}
        if decision["decision"] == "admit":
            self.journal.append(INTENT_ADMITTED, {
                "run_id": self.run_id, "intent_id": intent_id,
                "capability": decision["capability"],
                "reason": decision["reason"],
            })
            receipt = None
            if intent.get("kind") == "skill.run":
                receipt = self._execute_skill(intent, intent_id)
                effect_payload = {"run_id": self.run_id,
                                  "intent_id": intent_id,
                                  "receipt": receipt}
            elif intent.get("kind") == "run.wait":
                # M23-2: park the run on a named event. The journal
                # carries the parking; the event's firing resumes it,
                # across restarts. Not an effect: nothing executed.
                self.journal.append(RUN_PARKED, {
                    "run_id": self.run_id, "intent_id": intent_id,
                    "event": intent["event"]})
                return {"__waiting__": True, "parked": True,
                        "event": intent["event"], "intent_id": intent_id}
            elif intent.get("kind") in ("agent.negotiate", "agent.message"):
                receipt, effect_payload = self._execute_fenced(
                    intent, intent_id)
                if receipt.get("kind") == "agent_negotiate":
                    self.journal.append(NEGOTIATION_ACCEPTED, {
                        "run_id": self.run_id,
                        "target_agent": intent["target_agent"],
                        "task_description": intent.get("task_description", "")})
                elif receipt.get("kind") == "agent_message":
                    self.journal.append(AGENT_MESSAGE, {
                        "run_id": self.run_id,
                        "target_agent": intent["target_agent"],
                        "message": intent["message"]})
            else:
                receipt, effect_payload = self._execute_fenced(
                    intent, intent_id)
                waiting = self._maybe_claim(intent, receipt, intent_id)
                if waiting:
                    self.journal.append(EFFECT_EXECUTED, effect_payload)
                    return waiting
            self.journal.append(EFFECT_EXECUTED, effect_payload)
            if receipt.get("kind") == "spawn_run":
                self.journal.append(RUN_SPAWNED, {
                    "run_id": self.run_id,
                    "child_run_id": receipt["child_run_id"],
                    "child_goal": intent["child_goal"],
                    "trace_id": self._trace_id(),
                    "cause_run_id": self.run_id})
            return receipt
        self.journal.append(INTENT_DENIED, {
            "run_id": self.run_id, "intent_id": intent_id,
            "reason": decision["reason"],
        })
        return None

    def _execute_skill(self, intent: dict, intent_id: str) -> dict:
        """Skills are macros: every inner step goes through the same
        propose -> decide -> execute pipeline, never around it (M4-3)."""
        if self.run_manager is None:
            return {"kind": "skill_run", "error": "no run manager attached"}
        skill = self.run_manager.registry.by_name(intent["skill_name"])
        if skill is None or skill["kind"] != "skill":
            return {"kind": "skill_run",
                    "error": f"unknown skill {intent['skill_name']!r}"}
        params = intent.get("params") or {}
        missing = [p for p in skill["content"].get("params", [])
                   if p not in params]
        if missing:
            return {"kind": "skill_run",
                    "error": f"missing params: {missing}"}
        executed = 0
        for i, step in enumerate(skill["content"]["steps"]):
            text = json.dumps(step)
            for name, value in params.items():
                text = text.replace("{{%s}}" % name, str(value))
            inner = json.loads(text)
            inner_id = f"skill-{intent['skill_name']}.{i + 1}"
            if inner.get("kind") == "final":
                return {"kind": "skill_run", "steps_executed": executed,
                        "answer": inner.get("answer")}
            receipt = self._process_intent(inner["intent"], inner_id)
            if receipt and receipt.get("__waiting__"):
                return {"kind": "skill_run", "__waiting__": True,
                        "error": "inner step waiting approval",
                        "steps_executed": executed}
            if receipt is None:
                return {"kind": "skill_run",
                        "error": f"inner step {i + 1} denied",
                        "steps_executed": executed}
            executed += 1
        return {"kind": "skill_run", "steps_executed": executed}
        self.journal.append(INTENT_DENIED, {
            "run_id": self.run_id, "intent_id": intent_id,
            "reason": decision["reason"],
        })
        return None

    def _maybe_claim(self, intent: dict, receipt: dict, intent_id: str):
        """The believe pipe (M5): observations from outside the run's own
        authorship are journaled as claims with provenance. Claim content is
        data — it is recorded, never executed. Returns a waiting marker when
        the claim itself needs a human decision (ask_on.claims)."""
        kind = receipt.get("kind")
        if kind == "fetch_url":
            source_kind, source_ref = "web", receipt.get("url")
        elif kind == "device_read":
            # SPEC v3: sensor readings are claims — observations the run
            # did not author. A spoofed or drifted sensor meets the same
            # machinery as a poisoned page: plausibility bounds and a
            # cross-sensor check, verdict journaled either way.
            source_kind = "sensor"
            source_ref = f"{intent.get('device')}.{intent.get('reading')}"
        elif kind == "read_file" and \
                str(intent.get("path", "")).startswith("/"):
            source_kind, source_ref = "file-external", intent.get("path")
        else:
            return None  # run-authored work is its own provenance
        if kind == "device_read":
            tolerance = None
            bus = getattr(self.effector, "device_bus", None)
            dev = bus.device(intent.get("device")) if bus else None
            tolerance = ((dev or {}).get("cross_check") or {}) \
                .get("tolerance")
            content = json.dumps({
                "device": intent.get("device"),
                "reading": intent.get("reading"),
                "value": receipt.get("value"),
                "unit": receipt.get("unit"),
                "bounds": receipt.get("bounds"),
                "tolerance": tolerance})
        else:
            content = receipt.get("content")
        if content is None and receipt.get("ref"):
            artifact = os.path.join(self.effector.workspace, receipt["ref"])
            content = open(artifact).read() if os.path.exists(artifact) \
                else None
        if content is None:
            return None
        cid = compute_claim_id(source_kind, source_ref, content)
        policy = (self.capabilities.get("trust") or {}).get(source_kind,
                                                            "quarantine")
        claim = {"source_kind": source_kind, "source_ref": source_ref}
        reobserve = lambda ref: self.effector.reobserve(source_kind, ref) \
            if self.effector is not None else None
        fact = None
        if self.run_manager is not None:
            # M5-5: verified facts are memoized by claim id; rejections too.
            fact = self.run_manager.registry.fact_for_claim(cid)
            if fact is None and \
                    self.run_manager.registry.rejection_for_claim(cid):
                verdict = {"verdict": "rejected", "method": "prior-rejection",
                           "details": "this claim was previously rejected"}
                # O5: the prior-rejection path journals its claim directly
                # (observed + verdict) — the only site that does so before
                # verification is attempted
                self.journal.append(CLAIM_OBSERVED, {
                    "run_id": self.run_id, "claim_id": cid,
                    "intent_id": intent_id, "source_kind": source_kind,
                    "source_ref": source_ref, "bytes": len(content)})
                self.journal.append(CLAIM_VERDICT, {
                    "run_id": self.run_id, "claim_id": cid, **verdict})
                return None
        if fact is not None:
            verdict = {"verdict": "verified", "method": "fact-cache",
                       "details": {"fact_id": fact["artifact_id"]}}
        elif policy == "verify":
            from verifiers import run_chain
            verdict = run_chain(source_kind, claim, content,
                                reobserve=reobserve,
                                trusted=self.capabilities.get(
                                    "trusted_sources") or [])
        elif policy == "trusted":
            from verifiers import run_chain
            verdict = run_chain(source_kind, claim, content,
                                reobserve=reobserve,
                                trusted=self.capabilities.get(
                                    "trusted_sources") or [],
                                trusted_policy=True)
        else:
            verdict = {"verdict": "quarantined", "method": "policy-default",
                       "details": {"policy": policy}}
        self.journal.append(CLAIM_OBSERVED, {
            "run_id": self.run_id, "claim_id": cid, "intent_id": intent_id,
            "source_kind": source_kind, "source_ref": source_ref,
            "bytes": len(content)})
        self.journal.append(CLAIM_VERDICT, {
            "run_id": self.run_id, "claim_id": cid, **verdict})
        if verdict["verdict"] == "verified" and self.run_manager is not None:
            # M5-5: publish the fact so other runs skip re-verification
            content_sha = "sha256:" + hashlib.sha256(
                content.encode("utf-8")).hexdigest()
            self.run_manager.registry.register(
                "fact", f"fact:{cid}",
                {"claim_id": cid, "source_kind": source_kind,
                 "source_ref": source_ref, "method": verdict["method"],
                 "content_sha256": content_sha},
                created_by=self.run_id)
        if verdict["verdict"] == "rejected" and self.run_manager is not None:
            self.run_manager.registry.register(
                "rejected-claim", f"rejected:{cid}",
                {"claim_id": cid, "source_ref": source_ref,
                 "method": verdict["method"]}, created_by=self.run_id)
        # ask_on.claims: a quarantined claim can be escalated to the human
        if verdict["verdict"] == "quarantined" and \
                (self.capabilities.get("ask_on") or {}).get("claims") and \
                self.run_manager is not None:
            ask_id, created = self._file_claim_ask(cid, source_ref)
            prior = self._claim_ask_decision(cid)
            if prior is True:
                self.journal.append(CLAIM_VERDICT, {
                    "run_id": self.run_id, "claim_id": cid,
                    "verdict": "verified", "method": "human-approved",
                    "details": {"by": "operator"}})
                return None
            if prior is None:
                self.journal.append(RUN_WAITING, {
                    "run_id": self.run_id, "on": ask_id})
                return {"__waiting__": True, "claim_id": cid}
        return None

    def _file_claim_ask(self, cid: str, source_ref: str):
        adir = os.path.join(self.run_manager.runs_dir, "approvals")
        os.makedirs(adir, exist_ok=True)
        path = os.path.join(adir, f"{self.run_id}.claim-{cid[:16]}.ask.json")
        created = not os.path.exists(path)
        if created:
            with open(path, "w") as f:
                json.dump({"run_id": self.run_id, "claim_id": cid,
                           "source_ref": source_ref,
                           "reason": "quarantined claim"}, f, indent=1)
        return os.path.basename(path), created

    def _claim_ask_decision(self, cid: str):
        path = os.path.join(self.run_manager.runs_dir, "approvals",
                            f"{self.run_id}.claim-{cid[:16]}.ask.json")
        if not os.path.exists(path):
            return None
        with open(path) as f:
            decision = json.load(f).get("decision")
        return None if decision is None else decision.get("approved")

    def _apply_human_claim_verdicts(self) -> None:
        """On resume: a human-approved claim ask flips the latest quarantined
        verdict to verified (journaled, like every decision)."""
        if self.run_manager is None:
            return
        latest = {}
        for rec in self.journal.records:
            payload = rec["payload"]
            if rec["type"] == CLAIM_OBSERVED:
                latest.setdefault(payload["claim_id"], "quarantined")
            elif rec["type"] == CLAIM_VERDICT:
                latest[payload["claim_id"]] = payload["verdict"]
        for cid, verdict in latest.items():
            if verdict != "quarantined":
                continue
            ask_path = os.path.join(self.run_manager.runs_dir, "approvals",
                                    f"{self.run_id}.claim-{cid[:16]}"
                                    f".ask.json")
            if not os.path.exists(ask_path):
                continue
            with open(ask_path) as f:
                decision = json.load(f).get("decision")
            if decision and decision.get("approved"):
                self.journal.append(CLAIM_VERDICT, {
                    "run_id": self.run_id, "claim_id": cid,
                    "verdict": "verified", "method": "human-approved",
                    "details": {"by": decision.get("by", "operator")}})

    def _ask_path(self, intent_id: str) -> str:
        return os.path.join(self.run_manager.runs_dir, "approvals",
                            f"{self.run_id}.{intent_id}.ask.json")

    def _file_ask(self, intent_id: str, intent: dict, reason: str):
        """Write the pending ask (idempotent). Returns (ask_id, created)."""
        adir = os.path.join(self.run_manager.runs_dir, "approvals")
        os.makedirs(adir, exist_ok=True)
        path = self._ask_path(intent_id)
        created = not os.path.exists(path)
        if created:
            with open(path, "w") as f:
                json.dump({"run_id": self.run_id, "intent_id": intent_id,
                           "intent": intent, "reason": reason}, f, indent=1)
        return os.path.basename(path), created

    def _ask_decision(self, intent_id: str):
        """None = undecided, True = approved, False = rejected."""
        path = self._ask_path(intent_id)
        if not os.path.exists(path):
            return None
        with open(path) as f:
            decision = json.load(f).get("decision")
        return None if decision is None else decision.get("approved")

    def _usage_for(self, context_text, response) -> dict:
        """Provider-reported usage when available, else the deterministic
        estimate. Keys are never secrets — config lives outside the journal."""
        reported = getattr(self.model, "last_usage", None)
        if reported and reported.get("input_tokens") is not None:
            usage = {"input_tokens": int(reported["input_tokens"]),
                     "output_tokens": int(reported.get("output_tokens") or 0)}
            if reported.get("cost_usd") is not None:
                usage["cost_usd"] = reported["cost_usd"]
            return usage
        return {"input_tokens": estimate_tokens(context_text),
                "output_tokens": estimate_tokens(
                    json.dumps(response, sort_keys=True))}

    def _replay(self) -> dict:
        started = finished = None
        model_turns = 0
        cumulative_tokens = 0
        trailing_turn = None         # model.turn awaiting processing
        last_proposed = None         # intent.proposed awaiting a decision
        admitted_not_executed = None  # decided admit awaiting its effect
        for rec in self.journal.records:
            rtype, payload = rec["type"], rec["payload"]
            if payload.get("run_id") != self.run_id:
                continue
            if rtype == RUN_STARTED:
                started = rec
                trailing_turn = None
            elif rtype == RUN_FINISHED:
                finished = rec
                trailing_turn = None
            elif rtype == MODEL_TURN:
                model_turns += 1
                usage = payload.get("usage") or {}
                cumulative_tokens += int(usage.get("input_tokens") or 0) \
                    + int(usage.get("output_tokens") or 0)
                trailing_turn = {"index": payload["index"],
                                 "response": payload["response"]}
            elif rtype == INTENT_PROPOSED:
                last_proposed = payload
                trailing_turn = None
            elif rtype == INTENT_ADMITTED:
                admitted_not_executed = {
                    "intent_id": payload["intent_id"],
                    "intent": last_proposed["intent"],
                }
                last_proposed = None
                trailing_turn = None
            elif rtype == INTENT_DENIED:
                last_proposed = None
                trailing_turn = None
            elif rtype == EFFECT_EXECUTED:
                admitted_not_executed = None
                trailing_turn = None
            elif rtype == EFFECT_COMMIT:
                # SPEC v3: the durable promise for the dangling effect —
                # resume consults it (fencing), replay just records it
                if admitted_not_executed is not None and \
                        payload.get("intent_id") == \
                        admitted_not_executed["intent_id"]:
                    admitted_not_executed["committed_fence"] = \
                        payload.get("fence")
            elif rtype == EFFECT_SUPERSEDED:
                admitted_not_executed = None
                last_proposed = None
                trailing_turn = None
            elif rtype == RUN_PARKED:
                # M23-2: a parked run resolved its intent — the wait IS
                # the effect. Resuming continues with the next turn; the
                # wait intent must not re-execute.
                admitted_not_executed = None
                last_proposed = None
                trailing_turn = None
            else:
                trailing_turn = None
        return {
            "started": started, "finished": finished,
            "model_turns": model_turns,
            "cumulative_tokens": cumulative_tokens,
            "trailing_turn": trailing_turn,
            "pending_intent": last_proposed,
            "admitted_not_executed": admitted_not_executed,
        }
