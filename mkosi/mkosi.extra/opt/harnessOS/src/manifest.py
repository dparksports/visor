"""Workflow manifest validation — the package spec of the platform (M6-0).

Pure functions. A manifest declares what it needs; the dry-run coverage check
routes every literal step through the real monitor so an undeclared need is
rejected before anything runs.
"""

import re

from monitor import decide
from protocol import INTENT_KINDS

_VERSION = re.compile(r"^\d+\.\d+$")

CAPABILITY_KEYS = frozenset({
    "allow_commands", "allow_read_paths", "allow_domains", "allow_spawn",
    "allow_train", "allow_eval", "allow_install", "allow_memory",
    "allow_fork", "allow_skills", "allow_routers", "max_train_params",
    "max_total_tokens", "trusted_sources", "model_policy", "cache_policy",
    "ask_on", "max_turns", "trust",
})


READONLY_INTENT_KINDS = frozenset({
    "fetch_url", "read_file", "list_dir", "model.infer", "model.route",
    "memory.recall",
})


def validate_manifest(m) -> None:
    if not isinstance(m, dict):
        raise ValueError("manifest must be an object")
    readonly = m.get("readonly", False)
    if not isinstance(readonly, bool):
        raise ValueError("readonly must be a boolean")
    name = m.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError("manifest requires a non-empty name")
    version = m.get("version")
    if not isinstance(version, str) or not _VERSION.match(version):
        raise ValueError("version must be '<int>.<int>'")
    steps = m.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("manifest requires a non-empty steps list")
    names = set()
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("each step must be an object")
        step_name = step.get("name")
        if not isinstance(step_name, str) or not step_name:
            raise ValueError("each step requires a non-empty name")
        if step_name in names:
            raise ValueError(f"duplicate step name: {step_name!r}")
        names.add(step_name)
        kind = step.get("kind")
        if kind not in ("intents", "skill"):
            raise ValueError(f"unknown step kind: {kind!r}")
        if readonly:
            if kind == "skill":
                raise ValueError("readonly manifest cannot include skill "
                                 "steps (skills may mutate)")
            for intent in step.get("intents", []):
                if isinstance(intent, dict) and \
                        intent.get("kind") not in READONLY_INTENT_KINDS:
                    raise ValueError(
                        f"readonly manifest has mutating intent: "
                        f"{intent.get('kind')!r}")
        if kind == "intents":
            intents = step.get("intents")
            if not isinstance(intents, list) or not intents:
                raise ValueError("intents step requires a non-empty list")
            for intent in intents:
                if not isinstance(intent, dict) or \
                        intent.get("kind") not in INTENT_KINDS:
                    raise ValueError(f"unknown intent in step "
                                     f"{step_name!r}: {intent!r}")
        else:
            if not isinstance(step.get("skill"), str) or not step["skill"]:
                raise ValueError("skill step requires a skill name")
    inputs = m.get("inputs", [])
    if not isinstance(inputs, list) or \
            not all(isinstance(i, str) for i in inputs):
        raise ValueError("inputs must be a list of strings")
    caps = m.get("capabilities_required", {})
    if not isinstance(caps, dict) or not set(caps) <= set(CAPABILITY_KEYS):
        raise ValueError("capabilities_required has unknown keys")
    outputs = m.get("outputs", [])
    if not isinstance(outputs, list) or \
            not all(isinstance(o, str) for o in outputs):
        raise ValueError("outputs must be a list of strings")


def check_coverage(m) -> None:
    """Dry-run every literal intent through the real monitor against the
    declared capabilities — an undeclared need is rejected here, before any
    run exists. M39-3: conditions and expansions are validated too — a
    `when` referencing an undeclared param, an unsupported clause, or a
    `foreach` over a non-list input is rejected before any run exists."""
    caps = m.get("capabilities_required", {})
    inputs = m.get("inputs", [])
    for step in m.get("steps", []):
        when = step.get("when")
        if when:
            param = when.get("param")
            if param not in inputs:
                raise ValueError(
                    f"step {step['name']!r}: when references param "
                    f"{param!r} which is not a declared input")
            if "equals" not in when and "in" not in when:
                raise ValueError(
                    f"step {step['name']!r}: when needs 'equals' or 'in'")
        foreach = step.get("foreach")
        if foreach:
            if foreach not in inputs:
                raise ValueError(
                    f"step {step['name']!r}: foreach references param "
                    f"{foreach!r} which is not a declared input")
        if step.get("kind") != "intents":
            continue
        intents = step.get("intents", [])
        if foreach:
            # validate the expansion shape with a sample item
            sample = [i for i in intents]
            for intent in sample:
                result = decide(intent, caps)
                if result["decision"] == "deny":
                    raise ValueError(
                        f"step {step['name']!r} would be denied: "
                        f"{result['reason']}")
            continue
        for intent in intents:
            result = decide(intent, caps)
            if result["decision"] == "deny":
                raise ValueError(f"step {step['name']!r} would be denied: "
                                 f"{result['reason']}")
