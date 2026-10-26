"""Context manager v0: assemble the model's working set from journal state.

The context window is L1 — small, hot, expensive. Handle-based tool results
appear here as ref + preview; the bytes stay in the artifact store. The
assembled context never exceeds the byte budget.
"""

import json

BUDGET_DEFAULT = 8192


def _record_line(rec: dict):
    """One journal record -> one context line (None = does not enter context)."""
    rtype, payload = rec["type"], rec["payload"]
    if rtype == "effect.executed":
        r = payload.get("receipt", {})
        kind = r.get("kind")
        if r.get("truncated"):
            return (f"{payload.get('intent_id')}: {kind} result -> "
                    f"{r.get('ref')} ({r.get('bytes')} bytes, truncated): "
                    f"{r.get('preview', '')}")
        if kind == "write_file":
            return (f"{payload.get('intent_id')}: wrote {r.get('path')} "
                    f"({r.get('bytes_written')} bytes)")
        if kind == "run_command":
            return (f"{payload.get('intent_id')}: ran {r.get('argv')} "
                    f"-> exit {r.get('exit_code')}")
        if kind == "read_file":
            # inline content (under INLINE_LIMIT by the pass-by-reference
            # rule) is the model's working set — a handle that drops it
            # leaves the agent blind to what it just read (found live:
            # the agent refused to fabricate a summary it couldn't see
            # the inputs for, which is correct behavior over a context
            # bug). Capped per line; the byte budget governs the total.
            content = r.get("content")
            if content is not None:
                shown = content if len(content) <= 400 \
                    else content[:397] + "..."
                return (f"{payload.get('intent_id')}: read {r.get('path')} "
                        f"({r.get('bytes_read')} bytes): {shown}")
            return (f"{payload.get('intent_id')}: read {r.get('path')} "
                    f"({r.get('bytes_read')} bytes)")
        if kind == "fetch_url":
            content = r.get("content")
            if content is not None:
                shown = content if len(content) <= 400 \
                    else content[:397] + "..."
                return (f"{payload.get('intent_id')}: fetched {r.get('url')} "
                        f"({r.get('bytes')} bytes): {shown}")
            return (f"{payload.get('intent_id')}: fetched {r.get('url')} "
                    f"({r.get('bytes')} bytes)")
        return f"{payload.get('intent_id')}: {kind}"
    if rtype == "intent.denied":
        return (f"{payload.get('intent_id')}: DENIED — {payload.get('reason')}")
    if rtype in ("intent.proposed", "intent.admitted", "model.turn",
                 "run.started", "run.resumed"):
        return None  # bookkeeping; the effects and denials carry the state
    if rtype == "run.finished":
        return f"finished: {payload.get('answer')}"
    return None


def assert_stable(context_a: str, context_b: str) -> None:
    """M7-0 guard: identical journal state must assemble identical context
    text — prefix stability is an ABI contract, nondeterminism breaks it."""
    if context_a != context_b:
        raise ValueError("context assembly is unstable for identical state")


def build_context(records, goal: str, capabilities: dict,
                  budget: int = BUDGET_DEFAULT, memory_hits=None) -> str:
    """Sections carry [MARKERS] so the profiler can attribute input tokens.
    The believe pipe (M5): effects with a verified claim land in [FACTS];
    quarantined/rejected claims appear in [QUARANTINE] with their bytes
    withheld from the context entirely."""
    public_caps = {k: v for k, v in (capabilities or {}).items()
                   if not k.startswith("_")}  # policy internals stay out
    header = (f"[GOAL]\ngoal: {goal}\n"
              f"[CAPABILITIES]\ncapabilities: "
              f"{json.dumps(public_caps, sort_keys=True)}\n")

    # claim verdicts: intent_id -> {claim_id, source_ref, verdict}
    claims = {}
    for rec in records:
        payload = rec["payload"]
        if rec["type"] == "claim.observed":
            entry = claims.setdefault(payload.get("intent_id"), {})
            entry["claim_id"] = payload.get("claim_id")
            entry["source_ref"] = payload.get("source_ref")
            entry.setdefault("verdict", None)
        elif rec["type"] == "claim.verdict":
            for entry in claims.values():
                if entry.get("claim_id") == payload.get("claim_id") \
                        and entry.get("verdict") is None:
                    entry["verdict"] = payload.get("verdict")

    results, facts, quarantine, history = [], [], [], []
    for rec in records:
        if rec["type"] in ("claim.observed", "claim.verdict"):
            continue  # represented through their effects
        line = _record_line(rec)
        if line is None:
            continue
        if rec["type"] == "effect.executed":
            entry = claims.get(rec["payload"].get("intent_id"))
            if entry and entry.get("verdict") in ("quarantined", "rejected"):
                quarantine.append(
                    f"claim {str(entry['claim_id'])[:21]} from "
                    f"{entry['source_ref']} — {entry['verdict']}, "
                    f"content withheld")
                continue
            if entry and entry.get("verdict") == "verified":
                facts.append(f"verified claim: {line}")
                continue
            results.append(line)
        elif rec["type"] == "intent.denied":
            history.append(line)
        elif rec["type"] == "run.finished":
            history.append(line)
        else:
            history.append(line)

    memory_lines = [f"run={hit['run_id']} seq={hit['seq']}: {hit['snippet']}"
                    for hit in (memory_hits or [])]

    size = (len(header) + len("[MEMORY]\n") + len("[RESULTS]\n")
            + len("[FACTS]\n") + len("[QUARANTINE]\n") + len("[HISTORY]\n"))
    buckets_raw = []
    for marker, pool in (("[MEMORY]", memory_lines[::-1]),
                         ("[RESULTS]", results[::-1]),
                         ("[FACTS]", facts[::-1]),
                         ("[QUARANTINE]", quarantine[::-1]),
                         ("[HISTORY]", history[::-1])):
        kept = []
        for line in pool:
            if size + len(line) + 1 > budget - 1:
                continue
            size += len(line) + 1
            kept.append(line)
        buckets_raw.append((marker, kept))

    text = header
    for marker, kept in buckets_raw:
        if kept:
            text += marker + "\n" + "\n".join(kept) + "\n"
    return text[:budget]
