"""M27: the readable OS — the ledger exists to be read.

`render_story` turns a run's journal into a chronological plain-language
narrative. `render_receipt` turns it into a trust receipt: what was
asked, what was done, what was refused, what a human approved, what it
cost, and whether the seal holds. `sentence` turns an explain_decision
result into one honest sentence. No jargon crosses this module's
boundary — every string a reader sees is plain language.
"""

from ledger import verify_chain


def _intent_detail(intent):
    kind = intent.get("kind", "?")
    for field in ("path", "url"):
        if intent.get(field):
            return f"{kind} {intent[field]}"
    if intent.get("argv"):
        return f"{kind} {' '.join(intent['argv'])}"
    if kind == "eval.run":
        return f"an exam for {intent.get('model_name', '?')}"
    if kind == "run.wait":
        return f"to pause until '{intent.get('event')}' happens"
    return kind


def _effect_detail(receipt):
    kind = receipt.get("kind", "?")
    if receipt.get("path"):
        return f"wrote {receipt['path']}"
    if receipt.get("argv"):
        return f"ran {' '.join(receipt['argv'])}"
    if kind == "eval_run":
        return ("the exam was passed" if receipt.get("passed")
                else "the exam was failed")
    if kind == "spawn_run":
        return f"started helper {receipt.get('child_run_id', '?')}"
    return kind


def render_story(records, run_id):
    """The run as a story: chronological, plain-language lines."""
    lines = []
    for rec in records:
        p = rec.get("payload", {})
        if p.get("run_id") != run_id:
            continue
        rtype = rec["type"]
        if rtype == "run.started":
            caps = ", ".join(sorted((p.get("capabilities") or {}).keys()))
            lines.append(f"Hired, with the goal: \"{p.get('goal', '')}\""
                         + (f" (permissions: {caps})" if caps else ""))
        elif rtype == "model.turn":
            usage = p.get("usage") or {}
            if p.get("cached"):
                lines.append("Remembered the answer from before "
                             "(nothing re-billed)")
            else:
                lines.append(f"Thought for a moment "
                             f"({usage.get('input_tokens', 0)} tokens read, "
                             f"{usage.get('output_tokens', 0)} written)")
        elif rtype == "intent.proposed":
            intent = p.get("intent", {})
            if intent.get("kind") == "run.wait":
                lines.append(f"Wanted to pause until "
                             f"'{intent.get('event')}' happens")
            else:
                lines.append(f"Wanted to {_intent_detail(intent)}")
        elif rtype == "intent.admitted":
            if p.get("capability") == "human-approved":
                lines.append("A human said yes, so it was allowed")
            else:
                lines.append(f"The OS allowed it "
                             f"({p.get('reason', 'permitted')})")
        elif rtype == "intent.denied":
            lines.append(f"The OS refused it: {p.get('reason', '')}")
        elif rtype == "intent.asked":
            lines.append("It stopped and asked a human, as the rules "
                         "require")
        elif rtype == "run.waiting":
            lines.append("Paused, waiting for a human decision")
        elif rtype == "decision.human":
            lines.append("A human answered the request")
        elif rtype == "effect.executed":
            lines.append(f"Did it: {_effect_detail(p.get('receipt', {}))}")
        elif rtype == "run.parked":
            lines.append(f"Went to sleep until '{p.get('event')}' happens")
        elif rtype == "run.resumed":
            redelivered = p.get("redelivers") or []
            lines.append("Woke up from the logbook"
                         + (f" and redid {len(redelivered)} unfinished "
                            f"thing(s)" if redelivered else ""))
        elif rtype == "run.spawned":
            lines.append(f"Asked for a helper ({p.get('child_goal', '')})")
        elif rtype == "train.checkpoint":
            lines.append(f"Saved its training progress "
                         f"(epoch {p.get('epoch')})")
        elif rtype == "train.finished":
            lines.append("Finished training; the result is registered")
        elif rtype == "claim.observed":
            lines.append("Found something worth verifying")
        elif rtype == "claim.verdict":
            verdict = p.get("verdict", "?")
            if verdict == "verified":
                lines.append("Its finding checked out (verified)")
            else:
                lines.append(f"Its finding did not check out "
                             f"({verdict}) — quarantined")
        elif rtype == "run.finished":
            answer = p.get("answer", "")
            lines.append(f"Reported back: \"{answer}\"")
    return lines


def render_receipt(records, run_id):
    """The trust receipt: an auditable summary with the seal."""
    goal = outcome = None
    actions, refusals, approvals, story_records = [], [], [], 0
    tokens_in = tokens_out = 0
    cost = 0.0
    for rec in records:
        p = rec.get("payload", {})
        if p.get("run_id") != run_id:
            continue
        story_records += 1
        rtype = rec["type"]
        if rtype == "run.started":
            goal = p.get("goal")
        elif rtype == "run.finished":
            outcome = p.get("answer")
        elif rtype == "effect.executed":
            actions.append(_effect_detail(p.get("receipt", {})))
        elif rtype == "intent.denied":
            refusals.append(p.get("reason", ""))
        elif rtype == "intent.admitted" and \
                p.get("capability") == "human-approved":
            approvals.append(p.get("intent_id"))
        elif rtype == "model.turn":
            usage = p.get("usage") or {}
            if not p.get("cached"):
                tokens_in += int(usage.get("input_tokens") or 0)
                tokens_out += int(usage.get("output_tokens") or 0)
            cost += float(usage.get("cost_usd") or 0.0)
    seal_error = None
    try:
        verify_chain([r for r in records
                      if r.get("payload", {}).get("run_id") == run_id])
        seal = "verified: every record chains to the last; nothing was "
        seal += "altered after the fact"
    except Exception as e:  # noqa: BLE001 — the receipt reports
        seal = f"BROKEN: {e}"
    return {"run_id": run_id, "goal": goal, "outcome": outcome,
            "actions": actions, "refusals": refusals,
            "human_approvals": approvals,
            "tokens": {"in": tokens_in, "out": tokens_out},
            "cost_usd": round(cost, 6), "records": story_records,
            "seal": seal}


def receipt_text(receipt):
    """The trust receipt as readable lines."""
    out = [f"TRUST RECEIPT — run {receipt['run_id']}"]
    out.append(f"  asked:    {receipt['goal']}")
    out.append(f"  result:   {receipt['outcome']}")
    for action in receipt["actions"]:
        out.append(f"  did:      {action}")
    for refusal in receipt["refusals"]:
        out.append(f"  refused:  {refusal}")
    for approval in receipt["human_approvals"]:
        out.append(f"  approved by a human: {approval}")
    tokens = receipt["tokens"]
    out.append(f"  read {tokens['in']} tokens, wrote {tokens['out']}, "
               f"cost ${receipt['cost_usd']:.4f}")
    out.append(f"  seal:     {receipt['seal']}")
    return out


def sentence(why):
    """M27-1: one honest sentence for an explain_decision result."""
    what = _intent_detail(why["intent"])
    decision = why["decision"]
    source = why.get("source") or {}
    reason = (why.get("reason") or "").strip().rstrip(".")
    if source.get("type") == "policy-rule":
        rule = source.get("rule") or {}
        rule_reason = rule.get("reason") or reason
        if decision == "deny":
            return (f"The OS refused {what} because the "
                    f"'{source['pack']}' policy says: {rule_reason}.")
        return (f"The OS paused {what} for a human because the "
                f"'{source['pack']}' policy says: {rule_reason}.")
    if "human-approved" in reason:
        return f"A human approved {what}, so the OS allowed it."
    if "rejected by human" in reason:
        return f"A human said no to {what}."
    if "not in allow_commands" in reason or \
            "not in allow_" in reason:
        return (f"The OS refused {what} because the run was never "
                f"granted permission for it.")
    if "traversal" in reason or "escape" in reason:
        return (f"The OS refused {what} because it tried to reach "
                f"outside its sandbox.")
    if "unattended" in reason:
        return (f"The OS refused {what} because nobody was attending "
                f"to approve it, and the OS fails closed.")
    if "quarantined" in reason:
        return (f"The OS refused {what} because the thing it wanted "
                f"has not passed its exam yet.")
    verb = "refused" if decision == "deny" else "allowed"
    return f"The OS {verb} {what}: {reason or 'by the standard rules'}."
