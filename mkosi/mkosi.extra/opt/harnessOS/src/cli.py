#!/usr/bin/env python3
"""Audit CLI: python3 src/cli.py replay <journal.jsonl>

Read-only. Verifies the hash chain, prints the record table, then the audit
trail: every effect traced to its admission and capability grant, every denial
with its reason. Exit 0 = chain valid.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ledger import ChainError, verify_chain  # noqa: E402
from profiler import MARKERS, profile_journal  # noqa: E402
from protocol import (  # noqa: E402
    EFFECT_EXECUTED, INTENT_ADMITTED, INTENT_DENIED, INTENT_PROPOSED,
    MODEL_TURN, RUN_FINISHED, RUN_RESUMED, RUN_STARTED, RUN_SPAWNED,
    SCHED_COMPLETED, SCHED_DEQUEUED, SCHED_ENQUEUED,
)


def cmd_profile(path, records):
    report = profile_journal(records)
    if not report["available"]:
        print(f"profile: {path} — {report['reason']}")
        return
    print(f"profile: {path}  ({report['turns']} turns, "
          f"effects={report['effects']}, denials={report['denials']})")
    print(f"{'turn':>4} {'in':>6} {'out':>6}   "
          + "  ".join(f"{m + '%':>9}" for m in MARKERS))
    for turn in report["per_turn"]:
        attr = turn["attr"]
        total = sum(attr.values()) or 1
        shares = "  ".join(f"{attr[m] * 100 // total:>8}%" for m in MARKERS)
        print(f"{turn['index']:>4} {turn['in']:>6} {turn['out']:>6}   {shares}")
    print(f"totals: in={report['totals']['in']} out={report['totals']['out']}")
    print("category totals: "
          + ", ".join(f"{m}={v}" for m, v in report["category_totals"].items()))
    print(f"top lever: {report['top_lever']}")
    if report.get("prefix_share") is not None:
        print(f"prefix share: {report['prefix_share']}")


def summarize(rec):
    p = rec["payload"]
    if rec["type"] == RUN_STARTED:
        return f"run={p['run_id']} goal={p['goal'][:60]}"
    if rec["type"] == RUN_RESUMED:
        return f"run={p['run_id']} from_seq={p['from_seq']}"
    if rec["type"] == MODEL_TURN:
        usage = p.get("usage") or {}
        tail = (f" in={usage.get('input_tokens')} "
                f"out={usage.get('output_tokens')}"
                if usage.get("input_tokens") is not None else "")
        return f"turn={p['index']} kind={p['response'].get('kind')}{tail}"
    if rec["type"] == INTENT_PROPOSED:
        intent = p["intent"]
        detail = (intent.get("path") or " ".join(intent.get("argv", []) or [])
                  or intent.get("url", ""))
        return f"{p['intent_id']} {intent['kind']}: {detail[:60]}"
    if rec["type"] == INTENT_ADMITTED:
        return f"{p['intent_id']} capability={p['capability']}"
    if rec["type"] == INTENT_DENIED:
        return f"{p['intent_id']} reason={p['reason']}"
    if rec["type"] == EFFECT_EXECUTED:
        return f"{p['intent_id']} {effect_detail(p['receipt'])}"
    if rec["type"] == RUN_SPAWNED:
        return f"child={p['child_run_id']} goal={p['child_goal'][:40]}"
    if rec["type"] == SCHED_ENQUEUED:
        parent = f" parent={p['parent_run_id']}" if p.get("parent_run_id") else ""
        return f"run={p['run_id']}{parent}"
    if rec["type"] == SCHED_DEQUEUED:
        return f"run={p['run_id']} worker={p['worker']}"
    if rec["type"] == SCHED_COMPLETED:
        return (f"run={p['run_id']} outcome={p['outcome']} "
                f"tokens={p.get('tokens_in', 0)}/{p.get('tokens_out', 0)}")
    if rec["type"] == RUN_FINISHED:
        return f"answer={p['answer']}"
    return ""


def effect_detail(r):
    kind = r.get("kind")
    if "bytes_written" in r:
        return f"receipt={kind} ({r['bytes_written']} bytes written)"
    if "exit_code" in r:
        detail = f"exit={r['exit_code']}"
        if r.get("stdout_ref"):
            detail += f" out={r['stdout_ref']} ({r.get('stdout_bytes', '?')}B)"
        return f"receipt={kind} ({detail})"
    if r.get("truncated"):
        return (f"receipt={kind} ({r.get('ref')} <- {r.get('bytes')} bytes, "
                f"handle)")
    if "bytes_read" in r:
        return f"receipt={kind} ({r.get('bytes_read')} bytes inline)"
    if "bytes" in r:
        return f"receipt={kind} ({r.get('bytes')} bytes inline)"
    if "error" in r:
        return f"receipt={kind} (error: {r['error']})"
    return f"receipt={kind}"


def audit_trail(records):
    started = {}
    proposed = {}
    lines = []
    for rec in records:
        t, p = rec["type"], rec["payload"]
        if t == RUN_STARTED:
            started[p["run_id"]] = rec
        elif t == INTENT_PROPOSED:
            proposed[(p["run_id"], p["intent_id"])] = p["intent"]
        elif t == INTENT_ADMITTED:
            run_id, intent_id = p["run_id"], p["intent_id"]
            intent = proposed.get((run_id, intent_id), {})
            detail = (intent.get("path") or " ".join(intent.get("argv", []) or [])
                      or intent.get("url", ""))
            lines.append(
                f"effect trace: intent {intent_id} ({detail}) in run "
                f"{run_id} <- admitted by grant {p['capability']!r} "
                f"({p['reason']}) [run.started seq "
                f"{started[run_id]['seq'] if run_id in started else '?'}]")
        elif t == INTENT_DENIED:
            lines.append(f"denied: intent {p['intent_id']} in run "
                         f"{p['run_id']} <- {p['reason']}")
    return lines


def main():
    import sys as _sys
    print("DEPRECATED: the `harnessos` entry point is superseded by `harness` — same ledger, better surface.", file=_sys.stderr)
    args = sys.argv[1:]
    if not args or args[0] not in ("replay", "profile", "search",
                                   "cost-curve", "approvals", "approve",
                                   "reject", "facts", "serve", "ps", "logs",
                                   "cat", "grant", "revoke", "projects",
                                   "compact", "backup", "restore", "doctor",
                                   "stats"):
        sys.exit("usage: python3 src/cli.py replay|profile <journal.jsonl> | "
                 "search <query> [runs_dir] | "
                 "cost-curve <manual_journal> <skill_journal> | "
                 "approvals [runs_dir] | approve|reject <ask_file> | "
                 "facts [runs_dir]")
    if args[0] == "compact":
        from ledger import compact_journal
        keep_tail = int(args[args.index("--keep-tail") + 1]) \
            if "--keep-tail" in args else 1
        report = compact_journal(args[1], keep_tail=keep_tail)
        print(json.dumps(report, indent=1))
        sys.exit(0)
    if args[0] == "backup":
        from backup import backup_namespace
        print(json.dumps(backup_namespace(args[1], args[2]), indent=1))
        sys.exit(0)
    if args[0] == "restore":
        from backup import restore_namespace
        print(json.dumps(restore_namespace(args[1], args[2]), indent=1))
        sys.exit(0)
    if args[0] == "doctor":
        from doctor import run_doctor
        failures = run_doctor(args[1] if len(args) > 1 else "runs")
        if failures:
            for f in failures:
                print(f"FAIL {f}")
            sys.exit(1)
        print("doctor: all components PASS")
        sys.exit(0)
    if args[0] == "stats":
        from doctor import namespace_stats
        for line in namespace_stats(args[1] if len(args) > 1 else "runs"):
            print(line)
        sys.exit(0)
    if args[0] == "facts":
        from registry import Registry
        runs_dir = args[1] if len(args) > 1 else "runs"
        facts = Registry(runs_dir).all("fact")
        print(f"facts: {len(facts)} verified claims")
        for art in facts:
            content = art["content"]
            print(f"  {art['name'][:34]}  source={content.get('source_ref')} "
                  f"method={content.get('method')}")
        sys.exit(0)
    if args[0] == "approvals":
        runs_dir = args[1] if len(args) > 1 else "runs"
        adir = os.path.join(runs_dir, "approvals")
        if not os.path.isdir(adir):
            print("approval queue: empty")
            sys.exit(0)
        pending = 0
        for name in sorted(os.listdir(adir)):
            if not name.endswith(".ask.json"):
                continue
            with open(os.path.join(adir, name)) as f:
                ask = json.load(f)
            decided = ask.get("decision")
            status = (f"decided: approved={decided['approved']}"
                      if decided else "PENDING")
            print(f"{name}  run={ask['run_id']} intent={ask['intent_id']} "
                  f"[{ask['intent'].get('kind')}] {status} "
                  f"reason={ask['reason']}")
            if not decided:
                pending += 1
        print(f"approval queue: {pending} pending")
        sys.exit(0)
    if args[0] in ("approve", "reject"):
        if len(args) != 2:
            sys.exit(f"usage: python3 src/cli.py {args[0]} <ask_file>")
        path = args[1]
        runs_dir = os.path.dirname(os.path.dirname(os.path.abspath(path)))
        with open(path) as f:
            ask = json.load(f)
        from datetime import datetime, timezone
        ask["decision"] = {"approved": args[0] == "approve", "by": "operator",
                           "at": datetime.now(timezone.utc).isoformat()}
        with open(path, "w") as f:
            json.dump(ask, f, indent=1)
        from ledger import Ledger
        from protocol import DECISION_HUMAN
        journal = Ledger(os.path.join(runs_dir, "system.journal.jsonl"))
        journal.open()
        journal.append(DECISION_HUMAN, {
            "ask_file": os.path.basename(path), "run_id": ask["run_id"],
            "intent_id": ask.get("intent_id"),
            "claim_id": ask.get("claim_id"),
            "approved": ask["decision"]["approved"]})
        journal.close()
        target = ask.get("intent_id") or f"claim {ask.get('claim_id', '')[:21]}"
        print(f"{args[0]}d ask for run {ask['run_id']} target {target}")
        sys.exit(0)
    if args[0] == "serve":
        from server import serve
        manifest_name = args[1]
        port = int(args[args.index("--port") + 1]) if "--port" in args \
            else 8910
        runs_dir = args[args.index("--runs-dir") + 1] \
            if "--runs-dir" in args else "runs"
        serve(manifest_name, runs_dir, port).serve_forever()
        sys.exit(0)
    if args[0] == "ps":
        runs_dir = args[1] if len(args) > 1 else "runs"
        sysj_path = os.path.join(runs_dir, "system.journal.jsonl")
        runs = {}
        if os.path.exists(sysj_path):
            with open(sysj_path) as f:
                for line in f:
                    if not line.strip():
                        continue
                    rec = json.loads(line)
                    p = rec["payload"]
                    if rec["type"] == "sched.completed":
                        runs[p["run_id"]] = p
        total_in = total_out = 0
        for run_id, p in sorted(runs.items()):
            print(f"{run_id:<28} {p.get('outcome', '?'):<12} "
                  f"tokens={p.get('tokens_in', 0)}/{p.get('tokens_out', 0)}")
            total_in += p.get("tokens_in", 0)
            total_out += p.get("tokens_out", 0)
        print(f"totals: {len(runs)} runs, tokens={total_in}/{total_out}")
        sys.exit(0)
    if args[0] == "logs":
        path = os.path.join(args[1], "journal.jsonl")
        with open(path) as f:
            records = [json.loads(line) for line in f if line.strip()]
        for rec in records:
            print(f"{rec['seq']:>4}  {rec['type']:<17} {summarize(rec)}")
        sys.exit(0)
    if args[0] == "cat":
        artifact = args[2]
        if ".." in artifact or artifact.startswith("/"):
            sys.exit("refusing path escape")
        path = os.path.join(args[1], "workspace", artifact)
        with open(path) as f:
            print(f.read())
        sys.exit(0)
    if args[0] in ("grant", "revoke"):
        runs_dir = args[1]
        run_id = args[2]
        from ledger import Ledger
        from protocol import GRANT_GRANTED, GRANT_REVOKED
        journal = Ledger(os.path.join(runs_dir, "system.journal.jsonl"))
        journal.open()
        if args[0] == "grant":
            capabilities = json.loads(args[3])
            journal.append(GRANT_GRANTED, {"run_id": run_id,
                                           "capabilities": capabilities,
                                           "by": "operator"})
            print(f"granted {capabilities} to {run_id}")
        else:
            journal.append(GRANT_REVOKED, {"run_id": run_id,
                                           "capability_key": args[3],
                                           "by": "operator"})
            print(f"revoked {args[3]} from {run_id}")
        journal.close()
        sys.exit(0)
    if args[0] == "projects":
        runs_dir = args[1] if len(args) > 1 else "runs"
        base = os.path.join(runs_dir, "projects")
        if not os.path.isdir(base):
            print("projects: none")
            sys.exit(0)
        for name in sorted(os.listdir(base)):
            pdir = os.path.join(base, name)
            count = sum(1 for n in os.listdir(pdir)
                        if os.path.isfile(os.path.join(
                            pdir, n, "journal.jsonl")))
            print(f"{name}: {count} runs")
        sys.exit(0)
    if args[0] == "search":
        from memory import MemoryIndex
        query = args[1]
        runs_dir = args[2] if len(args) > 2 else "runs"
        index = MemoryIndex(runs_dir).rebuild()
        hits = index.search(query)
        print(f"search: {query!r} — {len(hits)} hits (index rebuilt "
              f"from {runs_dir})")
        for hit in hits:
            print(f"  run={hit['run_id']} seq={hit['seq']} "
                  f"score={hit['score']}: {hit['snippet']}")
        sys.exit(0)
    if args[0] == "cost-curve":
        from learning import cost_curve
        from profiler import profile_journal as pj

        def load(path):
            with open(path) as f:
                return [json.loads(line) for line in f if line.strip()]

        manual = pj(load(args[1]))
        skill = pj(load(args[2]))
        curve = cost_curve(manual, skill)
        print(f"cost curve: manual {curve['manual_turns']} turns / "
              f"{curve['manual_tokens']} tokens; skill "
              f"{curve['skill_turns']} turns / {curve['skill_tokens']} "
              f"tokens; decay_ratio={curve['decay_ratio']}")
        sys.exit(0)
    if len(args) != 2:
        sys.exit("usage: python3 src/cli.py replay|profile <journal.jsonl>")
    command, path = args[0], args[1]
    if not os.path.exists(path):
        sys.exit(f"no such journal: {path}")

    with open(path) as f:
        records = [json.loads(line) for line in f if line.strip()]

    try:
        verify_chain(records)
    except ChainError as e:
        sys.exit(f"CHAIN BROKEN: {e}")

    if command == "profile":
        cmd_profile(path, records)
        sys.exit(0)

    print(f"journal: {path}  ({len(records)} records, chain OK)")
    print()
    print(f"{'seq':>4}  {'type':<17} detail")
    for rec in records:
        print(f"{rec['seq']:>4}  {rec['type']:<17} {summarize(rec)}")

    print()
    print("audit trail:")
    for line in audit_trail(records):
        print(f"  {line}")

    effects = sum(1 for r in records if r["type"] == EFFECT_EXECUTED)
    denials = sum(1 for r in records if r["type"] == INTENT_DENIED)
    print(f"\nsummary: {effects} effects traced to capability grants, "
          f"{denials} denials on the record")
    sys.exit(0)


if __name__ == "__main__":
    main()
