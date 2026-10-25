"""The distiller: mine successful run traces into skill artifacts (M4-2).

Procedural memory. Rules: only success distills (a run with any denial or
without run.finished is never a source), shapes must match across >= 2 runs,
and differing literals become deterministic {{param}} slots. Identical inputs
produce identical skill content — registry dedup applies.
"""

import json


def _intent_entries(records):
    entries = []
    for rec in records:
        if rec["type"] == "intent.proposed":
            entries.append(rec["payload"]["intent"])
    return entries


def _finished(records) -> bool:
    return any(r["type"] == "run.finished" for r in records)


def _merge(values, params):
    """Fold a list of JSON values at one position: identical -> constant,
    divergent -> a {{pN}} slot (params list grows in first-appearance order)."""
    first = values[0]
    if all(v == first for v in values):
        return first
    if all(isinstance(v, dict) for v in values):
        keys = set()
        for v in values:
            keys.update(v.keys())
        return {k: _merge([v.get(k) for v in values], params)
                for k in sorted(keys)}
    if all(isinstance(v, list) for v in values) and \
            all(len(v) == len(first) for v in values):
        return [_merge([v[i] for v in values], params)
                for i in range(len(first))]
    name = f"p{len(params) + 1}"
    params.append(name)
    return "{{%s}}" % name


def mine_skill(run_journals):
    """run_journals: [{run_id, records, capabilities}] with >= 2 entries.
    Returns skill content {steps, required_capabilities, params} or None."""
    if len(run_journals) < 2:
        return None
    cleaned = []
    for source in run_journals:
        records = source["records"]
        if not _finished(records):
            return None
        if any(r["type"] == "intent.denied" for r in records):
            return None  # failures never distill
        entries = _intent_entries(records)
        answer = next((r["payload"].get("answer") for r in records
                       if r["type"] == "run.finished"), None)
        capabilities = next((r["payload"].get("capabilities") for r in records
                             if r["type"] == "run.started"), {})
        cleaned.append({"run_id": source["run_id"], "entries": entries,
                        "answer": answer, "capabilities": capabilities})

    shape = [entry.get("kind") for entry in cleaned[0]["entries"]]
    if not shape:
        return None
    for candidate in cleaned[1:]:
        if [entry.get("kind") for entry in candidate["entries"]] != shape:
            return None

    params = []
    template_entries = [
        _merge([c["entries"][i] for c in cleaned], params)
        for i in range(len(cleaned[0]["entries"]))]
    final_answer = _merge([c["answer"] for c in cleaned], params)
    steps = [{"kind": "intent", "intent": entry}
             for entry in template_entries]
    steps.append({"kind": "final", "answer": final_answer})

    steps_text = json.dumps(steps)
    required = {}
    for key in ("allow_commands", "allow_read_paths", "allow_domains"):
        sets = [set(c["capabilities"].get(key) or []) for c in cleaned]
        intersection = set.intersection(*sets) if sets else set()
        required[key] = sorted(
            v for v in intersection
            if isinstance(v, str) and v in steps_text)
    return {"steps": steps, "required_capabilities": required,
            "params": params}
