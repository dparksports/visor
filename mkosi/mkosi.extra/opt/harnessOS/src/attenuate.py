"""Capability attenuation by budget, not wall time (SPEC v3, M51).

A partitioned edge node has no trusted clock — NTP is exactly what is
down, and a local clock can be rolled back. It always has its ledger.
Delegated grants are therefore bounded by quantities the node measures
itself and journals: effects executed and tokens spent. Wall-clock bounds
may be checked at reconciliation, never enforced locally.

A grant rides the capabilities:

    "grant": {"max_effects": 10, "max_tokens": 20000}

and the caller injects journal-derived usage as `_usage` (underscore keys
are private — they never enter run.started). The monitor consults both,
stays pure: usage is data in, decision out.
"""

from protocol import EFFECT_EXECUTED, MODEL_TURN


def usage_from_records(records, run_id: str = None) -> dict:
    """Derive {"effects": n, "tokens": t} from the journal — the only
    source of truth. Scope to a run when given (a spawn's child budget is
    measured in the child's journal)."""
    effects = 0
    tokens = 0
    for rec in records:
        payload = rec.get("payload", {})
        if run_id is not None and payload.get("run_id") != run_id:
            continue
        if rec["type"] == EFFECT_EXECUTED:
            effects += 1
        elif rec["type"] == MODEL_TURN:
            usage = payload.get("usage") or {}
            tokens += int(usage.get("input_tokens") or 0) \
                + int(usage.get("output_tokens") or 0)
    return {"effects": effects, "tokens": tokens}


def check_grant(grant: dict, usage: dict) -> str:
    """'' when the grant covers the usage, else the denial reason. Called
    BEFORE admitting the next effect — the projected effect is 1."""
    if not isinstance(grant, dict):
        return "grant must be an object"
    usage = usage or {}
    projected_effects = int(usage.get("effects") or 0) + 1
    max_effects = grant.get("max_effects")
    if max_effects is not None:
        try:
            if projected_effects > int(max_effects):
                return (f"grant exhausted: effects {projected_effects - 1}/"
                        f"{int(max_effects)} used, no headroom for another")
        except (TypeError, ValueError):
            return "grant.max_effects must be an integer"
    max_tokens = grant.get("max_tokens")
    if max_tokens is not None:
        try:
            if int(usage.get("tokens") or 0) > int(max_tokens):
                return (f"grant exhausted: tokens {int(usage.get('tokens'))}"
                        f"/{int(max_tokens)} over budget")
        except (TypeError, ValueError):
            return "grant.max_tokens must be an integer"
    return ""


def child_grant_ok(parent_grant: dict, parent_usage: dict,
                   child_grant) -> str:
    """Spawn-time narrowing: a child's grant must fit inside what the
    parent has left. Children without a grant ride unbudgeted (v1
    behavior) — a grant, once given, may only shrink."""
    if child_grant is None:
        return ""
    if not isinstance(child_grant, dict):
        return "child grant must be an object"
    usage = parent_usage or {}
    remaining_effects = None
    remaining_tokens = None
    if parent_grant.get("max_effects") is not None:
        remaining_effects = int(parent_grant["max_effects"]) \
            - int(usage.get("effects") or 0)
    if parent_grant.get("max_tokens") is not None:
        remaining_tokens = int(parent_grant["max_tokens"]) \
            - int(usage.get("tokens") or 0)
    if child_grant.get("max_effects") is not None:
        if remaining_effects is None:
            pass  # parent unbudgeted in effects: nothing to shrink against
        elif int(child_grant["max_effects"]) > remaining_effects:
            return (f"child grant escalation denied: child max_effects "
                    f"{child_grant['max_effects']} > parent remaining "
                    f"{remaining_effects}")
    if child_grant.get("max_tokens") is not None:
        if remaining_tokens is None:
            pass
        elif int(child_grant["max_tokens"]) > remaining_tokens:
            return (f"child grant escalation denied: child max_tokens "
                    f"{child_grant['max_tokens']} > parent remaining "
                    f"{remaining_tokens}")
    return ""
