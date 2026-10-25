"""M25: the governance pack — policy as declarative, self-tested,
explainable artifacts.

A pack is a registry artifact whose content is:
    {"rules": [{"match": {...}, "decision": "deny"|"ask"|"admit",
                "reason": str}, ...],
     "vectors": [{"intent": {...}, "expect": "deny"|"ask"|"admit"
                  |"default"}, ...]}

Rule matching: `match.kind` equals the intent kind; optional `where`
predicates ({field, op: equals|contains|startswith, value}) narrow the
match. The FIRST matching rule wins.

Evaluation contract (M25-1): a pack `deny` or `ask` WINS over the
default monitor logic; a pack `admit` falls through to the default
checks — the pack may never grant what the capabilities do not (defense
in depth). Publication runs the pack's own test vectors through
`evaluate_policy` and refuses a pack whose vectors fail (M25-2), so a
pack's claims are proven before the pack exists in any registry.
"""

POLICY_DECISIONS = ("deny", "ask", "admit")
_VECTOR_EXPECTS = POLICY_DECISIONS + ("default",)


def _check_predicate(intent, predicate):
    field = predicate.get("field")
    op = predicate.get("op")
    value = predicate.get("value")
    actual = intent.get(field)
    if op == "equals":
        return actual == value
    if op == "contains":
        try:
            return value in actual
        except TypeError:
            return False
    if op == "startswith":
        return isinstance(actual, str) and actual.startswith(value)
    raise ValueError(f"unknown predicate op: {op!r}")


def _rule_matches(rule, intent):
    match = rule.get("match") or {}
    if intent.get("kind") != match.get("kind"):
        return False
    for predicate in match.get("where") or []:
        if not _check_predicate(intent, predicate):
            return False
    return True


def evaluate_policy(rules, intent):
    """First-match evaluation. Returns {"matched": None} when no rule
    fires, else {"matched": index, "decision": ..., "reason": ...}."""
    for i, rule in enumerate(rules or []):
        if _rule_matches(rule, intent):
            return {"matched": i,
                    "decision": rule.get("decision"),
                    "reason": rule.get("reason", "")}
    return {"matched": None}


def validate_pack(content):
    """A pack proves itself: every vector is run through evaluate_policy
    and must produce the expected outcome ("default" means no rule may
    fire). Raises ValueError with the failing vector on any mismatch."""
    if not isinstance(content, dict) or not isinstance(
            content.get("rules"), list):
        raise ValueError("policy pack needs a rules list")
    for rule in content["rules"]:
        decision = rule.get("decision")
        if decision not in POLICY_DECISIONS:
            raise ValueError(f"rule decision must be one of "
                             f"{POLICY_DECISIONS}, got {decision!r}")
        if not isinstance(rule.get("match"), dict) or \
                "kind" not in rule["match"]:
            raise ValueError("every rule needs match.kind")
    vectors = content.get("vectors")
    if not isinstance(vectors, list) or not vectors:
        raise ValueError("policy pack needs a non-empty vectors list — "
                         "an unproven pack cannot exist")
    for i, vector in enumerate(vectors):
        expect = vector.get("expect")
        if expect not in _VECTOR_EXPECTS:
            raise ValueError(f"vector {i}: expect must be one of "
                             f"{_VECTOR_EXPECTS}, got {expect!r}")
        verdict = evaluate_policy(content["rules"], vector["intent"])
        actual = verdict["decision"] if verdict["matched"] is not None \
            else "default"
        if actual != expect:
            raise ValueError(
                f"vector {i} failed: intent {vector['intent']!r} -> "
                f"{actual}, expected {expect}")


def diff_packs(old_content, new_content):
    """Rule-level changes between two pack contents. Rules are compared
    positionally within same-kind groups: added, removed, and changed."""
    old_rules = (old_content or {}).get("rules") or []
    new_rules = (new_content or {}).get("rules") or []
    old_keys = {(r.get("match", {}).get("kind"),
                 json_key(r)) for r in old_rules}
    new_keys = {(r.get("match", {}).get("kind"),
                 json_key(r)) for r in new_rules}
    removed = [r for r in old_rules
               if (r.get("match", {}).get("kind"), json_key(r))
               not in new_keys]
    added = [r for r in new_rules
             if (r.get("match", {}).get("kind"), json_key(r))
             not in old_keys]
    return {"added": added, "removed": removed,
            "unchanged_count": len(old_rules) - len(removed)}


def json_key(obj):
    import json
    return json.dumps(obj, sort_keys=True)


def explain_decision(records, run_id, intent_id, registry=None):
    """M25-3: answer WHY from the journal. Reconstructs a decision: the
    proposed intent, the outcome, the capability state at start, and the
    source of the decision — a named policy rule (with its content when
    a registry is supplied) or the monitor's default branch."""
    intent = decision = reason = None
    capabilities = None
    for rec in records:
        p = rec["payload"]
        if p.get("run_id") != run_id:
            continue
        rtype = rec["type"]
        if rtype == "run.started":
            capabilities = p.get("capabilities")
        elif rtype == "intent.proposed" and p.get("intent_id") == intent_id:
            intent = p.get("intent")
        elif rtype in ("intent.denied", "intent.admitted") and \
                p.get("intent_id") == intent_id:
            decision = "deny" if rtype == "intent.denied" else "admit"
            reason = p.get("reason")
    if intent is None or decision is None:
        return None
    source = {"type": "monitor-default"}
    reason_text = reason or ""
    marker = "policy "
    if marker in reason_text and " rule " in reason_text:
        try:
            pack_name = reason_text.split(marker, 1)[1] \
                .split(" rule ", 1)[0].strip().strip("'\"")
            rule_index = int(reason_text.rsplit("rule ", 1)[1]
                             .split(":", 1)[0].strip())
            source = {"type": "policy-rule", "pack": pack_name,
                      "rule_index": rule_index}
            if registry is not None:
                art = registry.by_name(pack_name)
                if art is not None and art["kind"] == "policy":
                    rules = art["content"]["rules"]
                    if 0 <= rule_index < len(rules):
                        source["rule"] = rules[rule_index]
        except (ValueError, IndexError):
            pass
    return {"run_id": run_id, "intent_id": intent_id, "intent": intent,
            "decision": decision, "reason": reason,
            "capabilities": capabilities, "source": source}


# -- the travel bridge (M25-4) -------------------------------------------

def export_policy(registry, name) -> dict:
    art = registry.by_name(name)
    if art is None or art["kind"] != "policy":
        raise ValueError(f"unknown policy pack {name!r}")
    import hashlib
    from protocol import canonicalize
    return {"policy_name": name, "version": "1.0",
            "checksum": "sha256:" + hashlib.sha256(
                canonicalize(art["content"])).hexdigest(),
            "policy": art["content"]}


def install_policy(registry, package, installer_run_id) -> dict:
    """Checksum-verified, vector-validated installation. A pack that
    fails its own vectors is refused on the receiving side too."""
    import hashlib
    from protocol import canonicalize
    if not isinstance(package, dict) or \
            not package.get("policy_name") or \
            not isinstance(package.get("policy"), dict):
        raise ValueError("malformed policy package")
    content = package["policy"]
    digest = "sha256:" + hashlib.sha256(canonicalize(content)).hexdigest()
    if digest != package.get("checksum"):
        raise ValueError("policy package checksum mismatch")
    validate_pack(content)  # an unproven pack cannot cross projects
    return registry.register("policy", package["policy_name"], content,
                             created_by=installer_run_id or "unknown")
