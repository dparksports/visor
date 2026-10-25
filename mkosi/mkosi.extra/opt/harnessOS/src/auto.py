"""The self-sustaining system (M14/M15): the OS observes its own behavior,
self-improves, and maintains itself. This module wires the autonomous loops:
auto-compaction, auto-distillation, auto-budget tuning, auto-chaos
generation.
"""

import json
import os
from datetime import datetime, timezone

from distiller import mine_skill
from profiler import profile_journal


def auto_compact(runs_dir, threshold_bytes=65536, keep_tail=5):
    """M15-0: scan for run journals exceeding the size threshold and compact
    them. Returns the number of journals compacted."""
    from ledger import compact_journal
    compacted = 0
    for name in sorted(os.listdir(runs_dir)):
        journal_path = os.path.join(runs_dir, name, "journal.jsonl")
        if not os.path.isfile(journal_path):
            continue
        if os.path.getsize(journal_path) <= threshold_bytes:
            continue
        report = compact_journal(journal_path, keep_tail=keep_tail)
        if report.get("compacted"):
            compacted += 1
    return compacted


def auto_distill(runs_dir, registry, min_runs=2, dry_run=False):
    """Scan for pairs of successful, shape-identical runs that don't already
    have a distiller skill, and distill them. Returns the number of skills
    created."""
    from agent import Agent  # noqa: F401 — for replay
    from ledger import Ledger

    journals = []
    for name in sorted(os.listdir(runs_dir)):
        journal_path = os.path.join(runs_dir, name, "journal.jsonl")
        if not os.path.isfile(journal_path):
            continue
        try:
            with open(journal_path) as f:
                records = [json.loads(line) for line in f if line.strip()]
        except (json.JSONDecodeError, OSError):
            continue
        if not any(r["type"] == "run.finished" for r in records):
            continue
        if any(r["type"] == "intent.denied" for r in records):
            continue
        # only consider runs that have at least one effect
        if not any(r["type"] == "effect.executed" for r in records):
            continue
        # skip runs that are already the source of a skill
        already = False
        for art in registry.all("skill"):
            if name in art["lineage"].get("parents", []):
                already = True
                break
        if not already:
            journals.append({"run_id": name, "records": records})

    if len(journals) < min_runs:
        return 0

    # try all pairs and find the first that distills successfully
    skills_created = 0
    for i in range(len(journals)):
        for j in range(i + 1, len(journals)):
            result = mine_skill([journals[i], journals[j]])
            if result is not None:
                run_id = journals[i]["run_id"]
                skill_name = f"auto-skill-{run_id}-{journals[j]['run_id']}"
                # M31-0: portable learning carries its provenance — the
                # node that learned it, the source runs, and the evidence
                from fleet import node_manifest
                result = dict(result)
                result["provenance"] = {
                    "node": node_manifest(runs_dir)["node_id"],
                    "source_runs": [journals[i]["run_id"],
                                    journals[j]["run_id"]],
                    "evidence": f"distilled from 2 successful, "
                                f"shape-identical runs",
                    "created_at": datetime.now(
                        timezone.utc).isoformat()}
                registry.register("skill", skill_name, result,
                                  created_by="distiller",
                                  parents=[journals[i]["run_id"],
                                           journals[j]["run_id"]])
                skills_created += 1
                break
    return skills_created


def auto_tune_budgets(runs_dir, registry, default_budget=500,
                      headroom_factor=1.2, dry_run=False):
    """M14-1: scan profiler data and adjust per-run budgets based on
    measured costs. Returns a dict of run_id -> suggested budget."""
    suggestions = {}
    for name in sorted(os.listdir(runs_dir)):
        jp = os.path.join(runs_dir, name, "journal.jsonl")
        if not os.path.isfile(jp):
            continue
        with open(jp) as f:
            records = [json.loads(line) for line in f if line.strip()]
        report = profile_journal(records)
        if not report.get("available"):
            continue
        total = report["totals"]["in"] + report["totals"]["out"]
        if total == 0:
            continue
        suggested = int(total * headroom_factor)
        suggestions[name] = suggested
    return suggestions


def auto_chaos_scenarios(runs_dir):
    """M14-2: generate chaos scenarios from real journal patterns. Returns
    a list of dicts describing scenarios derived from the most common
    effect patterns."""
    from chaos import effects_signature
    scenarios = []
    for name in sorted(os.listdir(runs_dir)):
        jp = os.path.join(runs_dir, name, "journal.jsonl")
        if not os.path.isfile(jp):
            continue
        with open(jp) as f:
            records = [json.loads(line) for line in f if line.strip()]
        if not any(r["type"] == "run.finished" for r in records):
            continue
        sig = effects_signature(records)
        if sig:
            scenarios.append({"run_id": name, "effects": sig})
    return scenarios


def auto_verify_skill(registry, skill_name, runs_dir, test_params=None):
    """M14-3: verify a skill by executing it in a test workspace and
    checking that it completes without denials."""
    import json as _json
    from scheduler import RunManager, RunSpec
    from ledger import LogicalClock
    test_run_id = f"skill-verify-{skill_name}"
    skill = registry.by_name(skill_name)
    if skill is None or skill["kind"] != "skill":
        return {"verified": False, "reason": "skill not found"}
    test_params = test_params or {p: f"test-{p}" for p in
                                  skill["content"].get("params", [])}
    steps = []
    for step in skill["content"]["steps"]:
        text = _json.dumps(step)
        for p, v in test_params.items():
            text = text.replace("{{%s}}" % p, str(v))
        steps.append(_json.loads(text))
    caps = skill["content"].get("required_capabilities", {})
    caps["allow_skills"] = [skill_name]
    mgr = RunManager(runs_dir, max_workers=1)
    mgr.submit(RunSpec(goal=f"verify skill {skill_name}",
                       run_id=test_run_id, capabilities=caps,
                       steps=steps, clock=LogicalClock(0)))
    mgr.run_all()
    recs = []
    jp = os.path.join(runs_dir, test_run_id, "journal.jsonl")
    if os.path.isfile(jp):
        with open(jp) as f:
            recs = [json.loads(line) for line in f if line.strip()]
    has_denial = any(r["type"] == "intent.denied" for r in recs)
    has_finished = any(r["type"] == "run.finished" for r in recs)
    verified = has_finished and not has_denial
    registry.register(
        "eval_report", f"skill-verify:{skill_name}",
        {"skill_name": skill_name, "verified": verified,
         "had_denial": has_denial},
        created_by="skill-verifier")
    return {"verified": verified, "had_denial": has_denial}


def improvement_dashboard(runs_dir, registry, baseline_path=None):
    """M14-4: produce an improvement dashboard showing measurable
    self-improvement over time. Compares manual runs to skill-based runs
    using cost_curve."""
    from learning import cost_curve
    from profiler import profile_journal

    # Load all journals and profile them
    entries = []
    for name in sorted(os.listdir(runs_dir)):
        jp = os.path.join(runs_dir, name, "journal.jsonl")
        if not os.path.isfile(jp):
            continue
        with open(jp) as f:
            records = [json.loads(line) for line in f if line.strip()]
        if not records:
            continue
        report = profile_journal(records)
        entries.append({"run_id": name, "report": report})

    skills = registry.all("skill")
    dashboard = {
        "total_runs": len(entries),
        "total_skills": len(skills),
        "journals": [{"run_id": e["run_id"],
                      "turns": e["report"].get("turns", 0),
                      "tokens": (e["report"].get("totals", {}).get("in", 0)
                                 + e["report"].get("totals", {}).get("out", 0))}
                     for e in entries if e["report"].get("available")],
    }
    if baseline_path and os.path.exists(baseline_path):
        with open(baseline_path) as f:
            dashboard["baseline"] = json.load(f)
    return dashboard


def auto_backup(runs_dir, dest_parent):
    """M15-1: create a timestamped backup of the namespace."""
    from backup import backup_namespace
    return backup_namespace(runs_dir, dest_parent)

# M15-2: auto-distillation — the distiller runs continuously (wire into
# the maintenance cycle below).

# M15-3: auto-budget tuning — the profiler adjusts budgets from measured
# costs (wire into the maintenance cycle below).

# M15-4: auto-chaos — chaos scenarios generated from real journal patterns
# (wire into the maintenance cycle below).


def maintenance_cycle(runs_dir, registry, backup_dest=None,
                      compact_threshold=65536, budget_headroom=1.2):
    """Run all autonomous maintenance operations in sequence. Returns a
    summary of what was done."""
    summary = {}

    # M15-0: auto-compaction
    summary["journals_compacted"] = auto_compact(
        runs_dir, threshold_bytes=compact_threshold)

    # M15-2: auto-distillation
    summary["skills_discovered"] = auto_distill(runs_dir, registry)

    # M15-3: auto-budget tuning
    summary["budget_suggestions"] = auto_tune_budgets(
        runs_dir, registry, headroom_factor=budget_headroom)

    # M15-4: auto-chaos scenarios
    summary["chaos_scenarios"] = auto_chaos_scenarios(runs_dir)

    # M15-1: auto-backup
    if backup_dest:
        from backup import backup_namespace
        report = backup_namespace(runs_dir, backup_dest)
        summary["backup"] = report["backup_dir"]

    return summary
