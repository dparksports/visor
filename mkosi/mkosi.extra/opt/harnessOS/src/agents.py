"""M32: the authoring SDK — agents as first-class artifacts.

An agent artifact declares its goal template, capability envelope, model
binding, and the scenarios that prove it. Nothing hand-wired reaches the
ledger: deployment runs the scenario suite as real sandboxed governed
runs, and only a passing suite verifies the agent. Schedules and
triggers reference deployed agents, never loose scripts.
"""

import hashlib
import json
import os
import shutil
from datetime import datetime, timezone

from ledger import LogicalClock
from protocol import canonicalize

AGENT_KIND = "agent"


def validate_agent(content):
    """Structural validation at registration: an agent artifact must
    declare its shape. Scenario PROOF happens at deployment (M32-1)."""
    if not isinstance(content, dict):
        raise ValueError("agent artifact must be an object")
    for field in ("version", "goal_template", "capabilities", "scenarios"):
        if field not in content:
            raise ValueError(f"agent artifact needs {field!r}")
    if not isinstance(content["capabilities"], dict):
        raise ValueError("capabilities must be an object")
    if not isinstance(content["scenarios"], list) or \
            not content["scenarios"]:
        raise ValueError("an agent must declare scenarios — an unproven "
                         "agent cannot exist")
    for scenario in content["scenarios"]:
        if not isinstance(scenario, dict) or \
                scenario.get("expect") not in ("finished", "denied",
                                               "parked"):
            raise ValueError("every scenario needs expect: "
                             "finished|denied|parked")
    if content.get("model") is not None and \
            content["model"] not in ("canned", "provider"):
        raise ValueError("model binding must be canned or provider")
    if content.get("model") == "provider":
        if content.get("steps"):
            raise ValueError("provider agents do not carry canned steps")
    elif content.get("steps") is None:
        raise ValueError("agent needs steps or model: provider")


def substitute(template, params):
    text = template
    for key, value in (params or {}).items():
        text = text.replace("{{%s}}" % key, str(value))
    return text


def unresolved(template, params):
    """{{placeholders}} left after substitution."""
    import re
    text = substitute(template, params)
    return re.findall(r"\{\{(\w+)\}\}", text)


def content_sha(content):
    return "sha256:" + hashlib.sha256(
        canonicalize(content)).hexdigest()


def resolve_agent(registry, name, params=None, run_id=None):
    """Resolve a deployed agent artifact into a governed RunSpec."""
    art = registry.by_name(name)
    if art is None or art["kind"] != AGENT_KIND:
        raise ValueError(f"unknown agent {name!r}")
    content = art["content"]
    missing = [p for p in content.get("params", [])
               if p not in (params or {})]
    if missing:
        raise ValueError(f"agent {name!r} missing params: {missing}")
    leftover = unresolved(content["goal_template"], params)
    if leftover:
        raise ValueError(f"agent {name!r} unresolved placeholders: "
                         f"{leftover}")
    from scheduler import RunSpec
    capabilities = dict(content["capabilities"])
    if content.get("model") == "provider":
        from model import OpenAICompatModel
        model = OpenAICompatModel.from_env()
        spec = RunSpec(goal=substitute(content["goal_template"], params),
                       capabilities=capabilities, model=model,
                       run_id=run_id,
                       max_total_tokens=content.get("max_tokens"))
    else:
        steps = content.get("steps")
        if steps and params:
            # M32: params substitute into the steps, exactly as the
            # skill expander substitutes skill params
            text = json.dumps(steps)
            for key, value in (params or {}).items():
                text = text.replace("{{%s}}" % key, str(value))
            steps = json.loads(text)
        spec = RunSpec(goal=substitute(content["goal_template"], params),
                       capabilities=capabilities,
                       steps=steps, run_id=run_id,
                       max_total_tokens=content.get("max_tokens"))
    spec.agent_name = name
    spec.agent_version = content["version"]
    return spec


def run_scenario_suite(runs_dir, registry, name, timeout_hint=None):
    """M32-1: prove the agent. Every scenario executes as a real,
    sandboxed governed run with exactly the agent's declared
    capabilities. Returns the report; the caller decides pass/fail."""
    art = registry.by_name(name)
    if art is None or art["kind"] != AGENT_KIND:
        raise ValueError(f"unknown agent {name!r}")
    content = art["content"]
    from scheduler import RunManager
    sandbox_root = os.path.join(runs_dir, "scenarios", name)
    # proof isolation: every suite runs from a clean slate — a reused
    # case journal would resume the PREVIOUS version's run
    shutil.rmtree(sandbox_root, ignore_errors=True)
    os.makedirs(sandbox_root, exist_ok=True)
    cases = []
    for i, scenario in enumerate(content["scenarios"]):
        case_id = f"case-{i + 1}"
        mgr = RunManager(os.path.join(sandbox_root, case_id),
                         max_workers=1)
        spec = resolve_agent(registry, name, scenario.get("inputs"),
                             run_id="under-test")
        mgr.submit(spec)
        outcomes = mgr.run_all()
        outcome = outcomes.get("under-test", "unknown")
        records = []
        jp = os.path.join(sandbox_root, case_id, "under-test",
                          "journal.jsonl")
        if os.path.isfile(jp):
            with open(jp) as f:
                records = [json.loads(line) for line in f if line.strip()]
        denied = any(r["type"] == "intent.denied" for r in records)
        expect = scenario["expect"]
        expected_outcome = {"finished": "finished", "denied": "finished",
                            "parked": "waiting"}[expect]
        ok = outcome == expected_outcome
        if ok and expect == "denied":
            ok = denied
        if ok and expect == "finished":
            ok = not denied  # refusals are not a clean finish
        if ok and scenario.get("contains"):
            ok = scenario["contains"] in str(
                next((r["payload"].get("answer") for r in records
                      if r["type"] == "run.finished"), ""))
        cases.append({"case": case_id, "expect": expect,
                      "outcome": outcome, "denied": denied,
                      "passed": ok})
    failed = [c for c in cases if not c["passed"]]
    return {"agent": name, "cases": cases,
            "passed": len(cases) - len(failed),
            "failed": failed}


def deploy(runs_dir, registry, name, content, deployer="author") -> dict:
    """M32-2: verify then register. The scenario suite runs for EVERY
    deploy — changed behavior cannot skip its proof. Returns the
    deployment record."""
    validate_agent(content)
    from scheduler import RunManager  # sandbox runs need a runs dir
    # the scenarios execute against a sandbox registry containing ONLY
    # this agent — the proof must not lean on the deploying project
    from registry import Registry
    sandbox = os.path.join(runs_dir, "scenarios", f"{name}-registry")
    sandbox_registry = Registry(sandbox)
    sandbox_registry.register(AGENT_KIND, name, content, "author")
    report = run_scenario_suite(runs_dir, sandbox_registry, name)
    if report["failed"]:
        raise ValueError(
            f"agent {name!r} failed its scenario suite: "
            f"{[(c['case'], c['expect'], c['outcome']) for c in report['failed']]}")
    stamped = dict(content)
    stamped["deployment"] = {
        "version": content["version"],
        "content_sha256": content_sha(content),
        "scenarios_passed": report["passed"],
        "deployed_at": datetime.now(timezone.utc).isoformat(),
        "deployer": deployer}
    result = registry.register(AGENT_KIND, name, stamped,
                               created_by=deployer)
    _record_version(runs_dir, name, stamped)
    result["scenarios_passed"] = report["passed"]
    result["version"] = content["version"]
    return result


def _record_version(runs_dir, name, stamped_content):
    from registry import Registry
    index_path = os.path.join(runs_dir, "scenarios", f"{name}-versions")
    index_registry = Registry(index_path)
    prior = index_registry.by_name(f"{name}:versions")
    history = (prior["content"]["versions"] if prior else [])
    history.append(stamped_content)
    index_registry.register("agent_versions", f"{name}:versions",
                            {"versions": history}, "deployer")


def versions(runs_dir, name) -> list:
    from registry import Registry
    index_path = os.path.join(runs_dir, "scenarios", f"{name}-versions")
    index_registry = Registry(index_path)
    art = index_registry.by_name(f"{name}:versions")
    if art is None:
        return []
    return art["content"]["versions"]


def rollback(runs_dir, registry, name, to_version) -> dict:
    """M32-2: re-deploy a prior version's exact content — the scenario
    suite still runs (proof never skips), and the version index gains a
    rollback marker."""
    for versioned in versions(runs_dir, name):
        if versioned["version"] == to_version:
            content = {k: v for k, v in versioned.items()
                       if k != "deployment"}
            result = deploy(runs_dir, registry, name, content,
                            deployer="rollback")
            result["rolled_back_to"] = to_version
            return result
    raise ValueError(f"agent {name!r} has no version {to_version!r}")


def diff_agents(old_content, new_content):
    """M32-2: rule-level change summary between two agent contents."""
    changes = {}
    for field in ("version", "goal_template", "capabilities", "steps",
                  "model", "max_tokens", "scenarios", "params"):
        if old_content.get(field) != new_content.get(field):
            changes[field] = {"from": old_content.get(field),
                              "to": new_content.get(field)}
    return changes
