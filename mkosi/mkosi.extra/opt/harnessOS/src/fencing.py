"""Effect fencing (SPEC v3, M51): at-most-once semantics for effects the
world cannot un-happen.

The v1 resume rule — an admitted intent with no receipt is re-executed — is
sound for idempotent effects (at-least-once, documented). It is UNSOUND for
actuators and self-updates: a crash between execution and receipt must not
fire the pyro bolt twice. Fencing fixes the ordering, not the retry:

  intent.admitted
    -> effect.commit (fence, sync=True — durable BEFORE execution)
    -> [ execute ]
    -> effect.executed (carries the fence)

Resume rule per dangling admitted intent:
  - no effect.commit  -> execute now (mint a fence first)
  - committed, no receipt -> SUPERSEDE — never re-execute; the run journals
    effect.superseded and the model re-proposes under a fresh intent id
    if it still wants the effect.

Under a window-durability ledger the unsynced tail may vanish, taking the
admission with it — safe: without a durable commit there was no durable
promise, and re-proposal starts clean. The sync=True on effect.commit is
what makes the fence trustworthy: everything before it in the journal
becomes durable with it.

The abstract protocol (phases, crash points, resume behavior) is exhausted
by modelcheck() below — every interleaving up to `max_crashes` deep, not
sampled.
"""

import hashlib

from protocol import canonicalize

# Effects safe to re-run on resume (v1 at-least-once semantics still apply).
IDEMPOTENT_KINDS = frozenset({
    "write_file", "read_file", "list_dir", "run_command", "fetch_url",
    "spawn_run", "train.start", "train.finetune", "eval.run", "model.infer",
    "model.route", "memory.recall", "skill.run", "run.fork",
    "package.install", "model.merge", "agent.negotiate", "agent.message",
    "run.wait", "device.read",
})

# Effects the world cannot un-happen: physical actions and self-updates.
NON_IDEMPOTENT_KINDS = frozenset({
    "device.command", "update.apply",
})


def needs_fence(intent: dict) -> bool:
    return isinstance(intent, dict) and \
        intent.get("kind") in NON_IDEMPOTENT_KINDS


def mint_fence(run_id: str, intent_id: str) -> str:
    """Deterministic fence token: unique per (run, intent). A re-proposal
    gets a new intent id, therefore a new fence — that is the mechanism the
    model uses to ask again after a superseded commit."""
    digest = hashlib.sha256(canonicalize(
        {"run_id": run_id, "intent_id": intent_id})).hexdigest()
    return f"fence-{digest[:16]}"


def resume_effect_action(intent: dict, records, run_id: str,
                         intent_id: str) -> dict:
    """Pure resume decision for a dangling admitted intent. The journal is
    the only input — fence state is derived, never cached."""
    if not needs_fence(intent):
        return {"action": "execute", "fence": None}
    fence = None
    for rec in records:
        payload = rec["payload"]
        if payload.get("run_id") != run_id:
            continue
        if rec["type"] == "effect.commit" and \
                payload.get("intent_id") == intent_id:
            fence = payload.get("fence")
        elif rec["type"] == "effect.executed" and \
                payload.get("intent_id") == intent_id:
            return {"action": "done", "fence": fence}
        elif rec["type"] == "effect.superseded" and \
                payload.get("intent_id") == intent_id:
            return {"action": "done", "fence": fence}
    if fence is not None:
        return {"action": "supersede", "fence": fence}
    return {"action": "execute", "fence": mint_fence(run_id, intent_id)}


# --- the model check: exhaustive, not sampled ------------------------------
#
# One non-idempotent intent, abstract journal records, the REAL
# resume_effect_action deciding every transition. An attempt is:
# propose -> admit -> commit(sync) -> execute(fire) -> receipt, and a crash
# may land at each boundary. Under a window ledger the unsynced tail is
# lost — worst case that includes the admission; a synced commit carries
# everything before it. Every interleaving up to `max_crashes` deep is
# explored; invariants:
#   V1  fires <= 1 across the whole crash/resume tree (no double-fire)
#   V2  a durable commit without a receipt NEVER resumes to execute
#   V3  a superseded intent stays done (no resurrection)

_MODEL_INTENT = {"kind": "device.command", "device": "bolt-1",
                 "command": "fire", "args": {}}


def _rec(rtype: str, fence: str = None) -> dict:
    payload = {"run_id": "r1", "intent_id": "i1"}
    if fence is not None:
        payload["fence"] = fence
    return {"type": rtype, "payload": payload}


def modelcheck(max_crashes: int = 2) -> dict:
    violations = []
    terminals = []

    def run(durable: list, fires: int, crashes_used: int) -> None:
        action = resume_effect_action(_MODEL_INTENT, durable, "r1", "i1")
        if action["action"] == "done":
            terminals.append({"fires": fires, "end": "done"})
            return
        if action["action"] == "supersede":
            terminals.append({"fires": fires, "end": "superseded"})
            return
        # execute: mint fence, commit (sync), execute, receipt — with a
        # crash boundary at each step
        fence = action["fence"]
        if crashes_used < max_crashes:
            # crash pre-commit: the unsynced tail (admission included) is
            # lost; nothing fired
            run(durable, fires, crashes_used + 1)
            # crash after commit, before execute: committed, not fired
            run(durable + [_rec("effect.commit", fence)], fires,
                crashes_used + 1)
            # crash after execute, before receipt: committed AND fired
            run(durable + [_rec("effect.commit", fence)], fires + 1,
                crashes_used + 1)
        # clean completion of this attempt
        done = durable + [_rec("effect.commit", fence),
                          _rec("effect.executed", fence)]
        run(done, fires + 1, crashes_used)

    run([], 0, 0)
    for t in terminals:
        if t["fires"] > 1:
            violations.append(f"V1 double-fire ({t['fires']}x) at {t}")
    # V2: durable commit without receipt must never resume to execute
    committed = [_rec("intent.admitted"), _rec("effect.commit", "fence-x")]
    if resume_effect_action(_MODEL_INTENT, committed, "r1", "i1")["action"] \
            != "supersede":
        violations.append("V2 committed-without-receipt resumed to execute")
    # V3: a superseded intent stays done
    superseded = committed + [_rec("effect.superseded")]
    if resume_effect_action(_MODEL_INTENT, superseded, "r1", "i1")["action"] \
            != "done":
        violations.append("V3 superseded intent did not stay done")
    return {"paths": len(terminals), "terminals": terminals,
            "violations": violations, "max_crashes": max_crashes}
