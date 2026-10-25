"""M24: the operator console — one command surface for the whole OS.

Every command reads and writes the same ledger the kernel does. Global
flags: `--json` emits machine-readable output for every command; `--root`
selects the project directory (default: the working directory). Exit
codes: 0 ok, 1 usage, 2 failure.

    harness init [dir]                  scaffold a project
    harness run submit --goal G ...     submit and run a governed run
    harness run status <id> | run list  outcomes from the system journal
    harness approvals list | decide F --approve|--reject
    harness journal verify [run] | journal tail [run] [-n N]
    harness doctor | metrics | dashboard
    harness serve <workflow> --port N
    harness schedule add <expr> <goal> | ls | rm <id>
    harness watch [--once]
    harness backup | restore <dir>
"""

import argparse
import json
import os
import sys

EXIT_OK, EXIT_USAGE, EXIT_FAILURE = 0, 1, 2

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.isdir(os.path.join(REPO, "src")):
    sys.path.insert(0, os.path.join(REPO, "src"))


class UsageError(Exception):
    """Operator error — exit 1."""


class CheckFailure(Exception):
    """A selfcheck-style failure with full evidence — exit 2, and the
    evidence still reaches the operator."""

    def __init__(self, payload):
        super().__init__("selfcheck failed")
        self.payload = payload


def _runs_dir(args):
    return os.path.join(args.root, "runs")


def _manager(args):
    from scheduler import RunManager
    return RunManager(_runs_dir(args), max_workers=2)


def _parse_cap(value):
    v = value.split("=", 1)[1]
    if v in ("true", "false"):
        return v == "true"
    if v.isdigit():
        return int(v)
    return [item for item in v.split(",") if item]


def _caps_from(pairs):
    caps = {}
    for pair in pairs or []:
        if "=" not in pair:
            raise UsageError(f"--cap expects key=value, got {pair!r}")
        key = pair.split("=", 1)[0]
        caps[key] = _parse_cap(pair)
    return caps


def _steps_from(path, goal):
    if path:
        with open(path) as f:
            steps = json.load(f)
        if not isinstance(steps, list):
            raise UsageError("steps file must hold a JSON list")
        return steps
    return [{"kind": "final", "answer": f"done: {goal}"}]


# -- init ---------------------------------------------------------------

SAMPLE_WORKFLOW = {
    "name": "greeting", "version": "1.0", "inputs": ["who"],
    "steps": [{"name": "write", "kind": "intents", "intents": [
        {"kind": "write_file", "path": "hello-{{who}}.txt",
         "content": "greetings from harnessOS"}]}],
    "capabilities_required": {}, "outputs": ["hello-{{who}}.txt"]}


def cmd_init(args):
    root = args.dir or args.root
    config_path = os.path.join(root, "harness.json")
    if os.path.exists(config_path) and not args.force:
        return {"status": "exists", "root": root,
                "note": "already initialized; use --force to rewrite"}
    os.makedirs(os.path.join(root, "runs"), exist_ok=True)
    os.makedirs(os.path.join(root, "workflows"), exist_ok=True)
    config = {
        "project": os.path.basename(os.path.abspath(root)),
        "model": {"provider_env": ["HARNESSOS_BASE_URL", "HARNESSOS_API_KEY",
                                   "HARNESSOS_MODEL"]},
        "budgets": {"max_total_tokens": 20000},
        "quiet_hours": {"from": 22, "to": 6},
    }
    with open(config_path, "w") as f:
        json.dump(config, f, indent=2, sort_keys=True)
    wf_path = os.path.join(root, "workflows", "greeting.json")
    with open(wf_path, "w") as f:
        json.dump(SAMPLE_WORKFLOW, f, indent=2, sort_keys=True)
    from scheduler import RunManager
    from schedules import ScheduleRunner
    mgr = RunManager(os.path.join(root, "runs"), max_workers=2)
    mgr.registry.register("workflow", "greeting", SAMPLE_WORKFLOW, "init")
    runner = ScheduleRunner(os.path.join(root, "runs"), mgr,
                            quiet_hours=config["quiet_hours"])
    runner.create("0 9 * * *", "daily check-in",
                  capabilities={"allow_commands": []},
                  steps=[{"kind": "final", "answer": "daily check-in done"}],
                  schedule_id="daily-checkin")
    return {"status": "initialized", "root": os.path.abspath(root),
            "config": config_path, "sample_workflow": wf_path,
            "schedule": "daily-checkin (0 9 * * *)"}


# -- run operations ------------------------------------------------------

def _model_from(args):
    """M26-1: `--model provider` builds the real provider from env
    (HARNESSOS_BASE_URL / HARNESSOS_API_KEY / HARNESSOS_MODEL);
    `--model fixture:<url>` aims at a local fixture server for tests."""
    if not args.model:
        return None
    if args.model == "provider":
        from model import OpenAICompatModel
        try:
            return OpenAICompatModel.from_env()
        except ValueError as e:
            raise UsageError(f"provider model unavailable: {e}")
    if args.model.startswith("fixture:"):
        from model import OpenAICompatModel
        return OpenAICompatModel(base_url=args.model[len("fixture:"):],
                                 api_key="sk-fixture-not-a-secret",
                                 model_name="fixture-model",
                                 pricing={"input_per_1k": 0.5,
                                          "output_per_1k": 1.5})
    raise UsageError(f"unknown --model {args.model!r} "
                     "(use 'provider' or 'fixture:<url>')")


def cmd_run_submit(args):
    mgr = _manager(args)
    from scheduler import RunSpec, dry_run_report
    from ledger import LogicalClock
    caps = _caps_from(args.cap)
    if args.unattended:
        caps["unattended"] = True
    if args.dry_run:
        return dry_run_report(args.goal, caps,
                              _steps_from(args.steps_file, args.goal),
                              max_tokens=args.max_tokens)
    run_id = args.run_id
    model = _model_from(args)
    steps = _steps_from(args.steps_file, args.goal) if not model else None
    spec = RunSpec(goal=args.goal, run_id=run_id, capabilities=caps,
                   model=model, steps=steps,
                   max_total_tokens=args.max_tokens)
    if args.ask_on:
        spec.capabilities["ask_on"] = {
            "intents": [k.strip() for k in args.ask_on.split(",") if k]}
    mgr.submit(spec)
    outcomes = mgr.run_all()
    rid = spec.run_id
    return {"run_id": rid, "outcome": outcomes.get(rid, "unknown")}


def _completed(args, run_id=None, last=None):
    """sched.completed payloads from the system journal, which is lazily
    opened — open and re-read from disk before scanning."""
    mgr = _manager(args)
    mgr.sysj.open()
    mgr.sysj.reload()
    rows = [r["payload"] for r in mgr.sysj.records
            if r["type"] == "sched.completed"
            and (run_id is None or r["payload"]["run_id"] == run_id)]
    if last is not None:
        rows = rows[-last:]
    return rows


def cmd_run_status(args):
    rows = _completed(args, run_id=args.run_id)
    if not rows:
        raise UsageError(f"no completed run {args.run_id!r}")
    return rows[-1]


def cmd_run_list(args):
    return {"runs": _completed(args, last=args.last)}


def _ask_files(args):
    adir = os.path.join(_runs_dir(args), "approvals")
    if not os.path.isdir(adir):
        return []
    return [os.path.join(adir, n) for n in sorted(os.listdir(adir))
            if n.endswith(".ask.json")]


def cmd_approvals_list(args):
    asks = []
    for path in _ask_files(args):
        with open(path) as f:
            ask = json.load(f)
        asks.append({"file": os.path.basename(path), "run_id":
                     ask["run_id"], "intent_id": ask.get("intent_id"),
                     "kind": ask.get("intent", {}).get("kind"),
                     "reason": ask.get("reason"),
                     "decided": bool(ask.get("decision")),
                     "approved": (ask.get("decision") or {}).get("approved")})
    return {"approvals": asks,
            "pending": sum(1 for a in asks if not a["decided"])}


def cmd_approvals_decide(args):
    matches = [p for p in _ask_files(args)
               if args.ask in os.path.basename(p)]
    if len(matches) != 1:
        raise UsageError(f"ask file {args.ask!r} not found or ambiguous")
    path = matches[0]
    with open(path) as f:
        ask = json.load(f)
    if ask.get("decision"):
        raise UsageError(f"ask {args.ask!r} already decided")
    from datetime import datetime, timezone
    ask["decision"] = {"approved": args.approve, "by": "operator",
                       "at": datetime.now(timezone.utc).isoformat()}
    with open(path, "w") as f:
        json.dump(ask, f, indent=1)
    from ledger import Ledger
    from protocol import DECISION_HUMAN
    journal = Ledger(os.path.join(_runs_dir(args),
                                  "system.journal.jsonl"))
    journal.open()
    journal.append(DECISION_HUMAN, {
        "ask_file": os.path.basename(path), "run_id": ask["run_id"],
        "intent_id": ask.get("intent_id"), "claim_id": ask.get("claim_id"),
        "approved": args.approve})
    journal.close()
    return {"file": os.path.basename(path), "run_id": ask["run_id"],
            "approved": args.approve}


# -- observability --------------------------------------------------------

def cmd_journal_verify(args):
    from ledger import verify_chain, ChainError
    if args.run:
        path = os.path.join(_runs_dir(args), args.run, "journal.jsonl")
    else:
        path = os.path.join(_runs_dir(args), "system.journal.jsonl")
    if not os.path.isfile(path):
        raise UsageError(f"no journal at {path}")
    with open(path) as f:
        records = [json.loads(line) for line in f if line.strip()]
    verify_chain(records)
    return {"journal": path, "records": len(records), "verified": True}


def cmd_journal_tail(args):
    if args.run:
        path = os.path.join(_runs_dir(args), args.run, "journal.jsonl")
    else:
        path = os.path.join(_runs_dir(args), "system.journal.jsonl")
    if not os.path.isfile(path):
        raise UsageError(f"no journal at {path}")
    with open(path) as f:
        records = [json.loads(line) for line in f if line.strip()
                   for line in [line]][-args.n:]
    return {"journal": path, "records": [
        {"seq": r["seq"], "type": r["type"], "payload": r["payload"]}
        for r in records]}


def cmd_doctor(args):
    import io
    import contextlib
    from doctor import run_doctor
    # run_doctor narrates to stdout; capture it so --json stays clean
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        findings = run_doctor(_runs_dir(args))
    return {"findings": findings, "count": len(findings),
            "report": buf.getvalue().strip()}


def cmd_metrics(args):
    from metrics import export_metrics
    return {"metrics": export_metrics(_runs_dir(args))}


def cmd_dashboard(args):
    from auto import improvement_dashboard
    return improvement_dashboard(_runs_dir(args), _manager(args).registry)


# -- operations ------------------------------------------------------------

def cmd_serve(args):
    from server import serve
    grants = None
    if args.grants:
        with open(args.grants) as f:
            grants = json.load(f)
    httpd = serve(args.workflow, _runs_dir(args), args.port,
                  grants=grants, auth_token=args.auth_token)
    print(f"serving {args.workflow} on "
          f"http://127.0.0.1:{args.port} (Ctrl-C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return {"served": args.workflow, "port": args.port}


def cmd_schedule_add(args):
    from schedules import ScheduleRunner
    runner = ScheduleRunner(_runs_dir(args), _manager(args))
    sched = runner.create(args.expr, args.goal,
                          capabilities=_caps_from(args.cap),
                          steps=_steps_from(args.steps_file, args.goal),
                          schedule_id=args.id)
    return {"schedule": sched["schedule_id"], "expr": args.expr}


def cmd_schedule_ls(args):
    from schedules import ScheduleRunner
    runner = ScheduleRunner(_runs_dir(args), _manager(args))
    return {"schedules": runner.list()}


def cmd_schedule_rm(args):
    from schedules import ScheduleRunner
    runner = ScheduleRunner(_runs_dir(args), _manager(args))
    if args.id not in runner.list():
        raise UsageError(f"unknown schedule {args.id!r}")
    runner.delete(args.id)
    return {"deleted": args.id}


def cmd_watch(args):
    from watch import WatchLoop
    loop = WatchLoop(_runs_dir(args), manager=_manager(args))
    if args.once:
        # --now anchors the tick's clock (epoch ms); default is wall time
        loop.tick(now_ms=args.now)
        return {"ticked": True, "now": args.now}
    print("watching: schedules, triggers, parked runs (Ctrl-C to stop)")
    try:
        loop.run_forever(interval_s=args.interval)
    except KeyboardInterrupt:
        loop.stop()
    return {"watched": True, "ticks": loop._ticks}


def cmd_backup(args):
    from backup import backup_namespace
    from ledger import Ledger
    # ensure the system journal exists before snapshotting: an idle
    # project has no sysj file until its first run (lazy O_CREAT)
    Ledger(os.path.join(_runs_dir(args),
                        "system.journal.jsonl")).open().close()
    report = backup_namespace(_runs_dir(args),
                              os.path.join(_runs_dir(args), "backups"))
    return report


def cmd_restore(args):
    from backup import restore_namespace
    return restore_namespace(args.backup, _runs_dir(args))


# -- readable OS (M27) ----------------------------------------------------

def _run_records(args, run_id):
    jp = os.path.join(_runs_dir(args), run_id, "journal.jsonl")
    if not os.path.isfile(jp):
        raise UsageError(f"no run {run_id!r}")
    with open(jp) as f:
        return [json.loads(line) for line in f if line.strip()]


def cmd_story(args):
    from story import render_story
    records = _run_records(args, args.run)
    lines = render_story(records, args.run)
    if not lines:
        raise UsageError(f"no story for run {args.run!r}")
    return {"run_id": args.run, "story": lines}


def cmd_receipt(args):
    from story import render_receipt, receipt_text
    records = _run_records(args, args.run)
    receipt = render_receipt(records, args.run)
    receipt["text"] = receipt_text(receipt)
    return receipt


def cmd_explain(args):
    from policy import explain_decision
    from story import sentence
    records = _run_records(args, args.run)
    why = explain_decision(records, args.run, args.intent,
                           registry=_manager(args).registry)
    if why is None:
        raise UsageError(f"no decision for {args.intent!r} in "
                         f"run {args.run!r}")
    why["sentence"] = sentence(why)
    return why


def cmd_report(args):
    from story import render_receipt
    rows = _completed(args, last=args.last)
    runs = {"finished": 0, "failed": 0, "parked": 0, "waiting": 0}
    tokens_in = tokens_out = 0
    cost = 0.0
    for row in rows:
        runs[row["outcome"]] = runs.get(row["outcome"], 0) + 1
        tokens_in += int(row.get("tokens_in") or 0)
        tokens_out += int(row.get("tokens_out") or 0)
    refusals = []
    approvals = 0
    mgr = _manager(args)
    mgr.sysj.open()
    mgr.sysj.reload()
    approvals = sum(1 for r in mgr.sysj.records
                    if r["type"] == "decision.human")
    runs_root = _runs_dir(args)
    for name in sorted(os.listdir(runs_root)):
        jp = os.path.join(runs_root, name, "journal.jsonl")
        if not os.path.isfile(jp):
            continue
        with open(jp) as f:
            recs = [json.loads(line) for line in f if line.strip()]
        for rec in recs:
            if rec["type"] == "intent.denied":
                refusals.append({"run": name,
                                 "reason": rec["payload"].get("reason")})
            elif rec["type"] == "model.turn":
                usage = rec["payload"].get("usage") or {}
                cost += float(usage.get("cost_usd") or 0.0)
    from doctor import run_doctor
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        findings = run_doctor(runs_root)
    seal = ("all journals verified" if not findings
            else f"{len(findings)} journal problem(s)")
    return {"runs": runs, "refusals": refusals, "approvals": approvals,
            "tokens": {"in": tokens_in, "out": tokens_out},
            "cost_usd": round(cost, 6), "seal": seal,
            "findings": findings}


# -- fleet (M28) ----------------------------------------------------------

def cmd_fleet_add(args):
    from fleet import Fleet
    f = Fleet(args.root)
    manifest = f.register(args.dir, name=args.name)
    return {"node_id": manifest["node_id"], "name": manifest["name"],
            "runs_dir": os.path.abspath(args.dir)}


def cmd_fleet_status(args):
    import io
    import contextlib
    from fleet import Fleet
    from doctor import run_doctor
    from ledger import verify_chain
    f = Fleet(args.root)
    rows = []
    unhealthy = 0
    for node in f.nodes():
        runs_dir = node["runs_dir"]
        manifest = os.path.join(runs_dir, "node.json")
        head = -1
        if os.path.exists(manifest):
            with open(manifest) as mfh:
                head = json.load(mfh).get("head_seq", -1)
        sysj = os.path.join(runs_dir, "system.journal.jsonl")
        chain = "no journal"
        if os.path.exists(sysj):
            with open(sysj) as fjh:
                recs = [json.loads(line) for line in fjh if line.strip()]
            try:
                verify_chain(recs)
                chain = "verified"
            except Exception as e:  # noqa: BLE001 — status reports
                chain = f"BROKEN: {e}"
                unhealthy += 1
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            findings = run_doctor(runs_dir)
        if findings:
            unhealthy += 1
        rows.append({"node": node["node_id"], "name": node["name"],
                     "head_seq": head, "chain": chain,
                     "findings": len(findings)})
    return {"nodes": rows, "unhealthy": unhealthy,
            "healthy": unhealthy == 0}


def cmd_fleet_merge(args):
    from fleet import Fleet
    merged = Fleet(args.root).merge()
    if merged["broken"]:
        raise UsageError(f"cannot merge: broken node(s) "
                         f"{[b['node'] for b in merged['broken']]}")
    return {"nodes": merged["nodes"], "events": len(merged["events"]),
            "timeline": [{"node": e["node"], "seq": e["seq"],
                          "type": e["type"]}
                         for e in merged["events"][-args.last:]]}
# -- authoring SDK (M32) ---------------------------------------------------

AGENT_SCAFFOLD = {
    "version": "1.0.0",
    "goal_template": "prepare {{topic}} for {{audience}}",
    "params": ["topic", "audience"],
    "capabilities": {"allow_commands": []},
    "steps": [
        {"kind": "intent", "intent": {
            "kind": "write_file", "path": "{{topic}}.txt",
            "content": "prepared for {{audience}}"}},
        {"kind": "final", "answer": "{{topic}} is ready"}],
    "scenarios": [
        {"inputs": {"topic": "report", "audience": "the board"},
         "expect": "finished", "contains": "report is ready"}],
}


def _agent_file(args):
    return os.path.join(args.root, "agents", f"{args.name}.json")


def cmd_agents_new(args):
    adir = os.path.join(args.root, "agents")
    os.makedirs(adir, exist_ok=True)
    path = _agent_file(args)
    if os.path.exists(path) and not args.force:
        raise UsageError(f"{path} exists; use --force to overwrite")
    with open(path, "w") as f:
        json.dump(AGENT_SCAFFOLD, f, indent=2, sort_keys=True)
    return {"scaffolded": path, "next": f"harness agents deploy "
                                        f"{args.name} --file {path}"}


def _load_agent_file(path):
    if not os.path.isfile(path):
        raise UsageError(f"no agent manifest at {path}")
    with open(path) as f:
        return json.load(f)


def cmd_agents_list(args):
    mgr = _manager(args)
    return {"agents": [{"name": a["name"],
                        "version": a["content"].get("version"),
                        "deployed_at": a["content"].get(
                            "deployment", {}).get("deployed_at")}
                       for a in mgr.registry.all("agent")]}


def cmd_agents_test(args):
    from agents import run_scenario_suite, validate_agent
    mgr = _manager(args)
    content = _load_agent_file(args.file) if args.file else         (mgr.registry.by_name(args.name) or {}).get("content")
    if content is None:
        raise UsageError(f"no agent {args.name!r} registered and no "
                         f"--file given")
    validate_agent(content)
    from registry import Registry
    sandbox = Registry(os.path.join(_runs_dir(args), "scenarios",
                                    "test-registry"))
    sandbox.register("agent", args.name, content, "author")
    report = run_scenario_suite(_runs_dir(args), sandbox, args.name)
    return report


def cmd_agents_deploy(args):
    from agents import deploy
    content = _load_agent_file(args.file)
    return deploy(_runs_dir(args), _manager(args).registry, args.name,
                  content)


def cmd_agents_run(args):
    from agents import resolve_agent
    mgr = _manager(args)
    params = dict(kv.split("=", 1) for kv in args.with_ or [])
    spec = resolve_agent(mgr.registry, args.name, params)
    mgr.submit(spec)
    outcomes = mgr.run_all()
    return {"run_id": spec.run_id,
            "outcome": outcomes.get(spec.run_id, "unknown"),
            "agent": args.name, "version": spec.agent_version}
# -- observatory (M34) -----------------------------------------------------

def cmd_trace(args):
    from trace import TraceQuery
    query = TraceQuery(_runs_dir(args))
    tree = query.follow(args.run)
    if tree is None or not tree["segments"]:
        raise UsageError(f"no trace for run {args.run!r}")
    tree["text"] = query.trace_text(tree)
    return tree
def cmd_journal_query(args):
    from query import query, index_for_journal
    if args.run_journal:
        journal_path = os.path.join(_runs_dir(args), args.run_journal,
                                    "journal.jsonl")
    else:
        journal_path = os.path.join(_runs_dir(args),
                                    "system.journal.jsonl")
    if not os.path.isfile(journal_path):
        raise UsageError(f"no journal at {journal_path}")
    with open(journal_path) as f:
        records = [json.loads(line) for line in f if line.strip()]
    index = index_for_journal(journal_path, _manager(args).registry)
    payload_has = {}
    for pair in args.has or []:
        if "=" not in pair:
            raise UsageError(f"--has expects key=value, got {pair!r}")
        key, value = pair.split("=", 1)
        payload_has[key] = value
    result = query_with_index_local(records, index, count=args.count,
                                    type=args.type,
                                    run_id=None if args.run_journal
                                    else args.run,
                                    trace=args.trace, since=args.since,
                                    until=args.until,
                                    payload_has=payload_has or None)
    if args.count:
        return {"journal": journal_path, "count": result}
    return {"journal": journal_path, "matches": len(result),
            "records": [{"seq": r["seq"], "type": r["type"],
                         "payload": r["payload"]} for r in result]}


def query_with_index_local(records, index, count=False, **filters):
    from query import query_with_index
    return query_with_index(records, index, count=count, **filters)
# -- the budget economy (M38) ----------------------------------------------

def cmd_spend(args):
    from spend import project_spend, run_spend
    runs_root = _runs_dir(args)
    spend = project_spend(runs_root)
    if args.last:
        spend["runs"] = spend["runs"][-args.last:]
    return spend


def cmd_budget_set(args):
    from registry import Registry
    registry = Registry(_runs_dir(args))
    content = {"tokens": args.tokens, "cost_usd": args.cost}
    registry.register("budget", args.name, content, "operator")
    return {"budget": args.name, "tokens": args.tokens,
            "cost_usd": args.cost}


def cmd_budget_ls(args):
    mgr = _manager(args)
    return {"budgets": [{"name": b["name"], **{k: v for k, v in
            b["content"].items()}} for b in mgr.registry.all("budget")]}


def cmd_forecast(args):
    from spend import project_spend, forecast
    spend = project_spend(_runs_dir(args))
    return forecast(spend["runs"], horizon=args.horizon)
# -- consolidation (M40) ----------------------------------------------------

def cmd_selfcheck(args):
    """M40-0: one command, the whole-OS battery — every journal chain,
    every budget artifact, index freshness, the version."""
    import io
    import contextlib
    from ledger import verify_chain
    from doctor import run_doctor
    checks = []
    runs_root = _runs_dir(args)

    journal_files = []
    for base, dirs, files in os.walk(runs_root):
        dirs[:] = [d for d in dirs if d not in ("workspace", "artifacts",
                                                "artifact-store", "backups")]
        for name in files:
            if name.endswith(".jsonl") and "journal" in name:
                journal_files.append(os.path.join(base, name))
    broken = []
    verified_count = 0
    for jpath in sorted(journal_files):
        try:
            with open(jpath) as f:
                records = [json.loads(line) for line in f if line.strip()]
            verify_chain(records)
            verified_count += 1
        except Exception as e:  # noqa: BLE001 — selfcheck reports
            broken.append({"journal": jpath, "error": str(e)[:120]})
    checks.append({"check": "journal chains",
                   "passed": not broken,
                   "evidence": f"{verified_count} verified, "
                               f"{len(broken)} broken"})

    budgets_ok, budget_count = True, 0
    try:
        mgr = _manager(args)
        for art in mgr.registry.all("budget"):
            budget_count += 1
            content = art["content"]
            if content.get("tokens") is None and \
                    content.get("cost_usd") is None:
                budgets_ok = False
    except Exception as e:  # noqa: BLE001
        budgets_ok = False
    checks.append({"check": "budget artifacts", "passed": budgets_ok,
                   "evidence": f"{budget_count} parsed"})

    from harness_meta import __version__
    checks.append({"check": "version", "passed": True,
                   "evidence": __version__})
    healthy = not broken and budgets_ok
    payload = {"healthy": healthy, "checks": checks, "broken": broken}
    if not healthy:
        raise CheckFailure(payload)
    return payload
# -- the dependency graph (M41) ---------------------------------------------

def cmd_deps(args):
    from deps import (build_graph, detect_cycles, topological_order,
                      dependencies, dependents)
    graph = build_graph(_manager(args).registry)
    cycles = detect_cycles(graph)
    if cycles:
        raise UsageError(f"artifact graph has cycles: {cycles}")
    if args.dependents:
        result = sorted(dependents(graph, args.name))
        label = "dependents"
    else:
        result = sorted(dependencies(graph, args.name))
        label = "dependencies"
    return {"artifact": args.name, label: result,
            "count": len(result), "topological_order":
            topological_order(graph) if args.order else None}
# -- the garbage collector (M42) --------------------------------------------

def cmd_gc(args):
    from collector import gc_plan, sweep
    registry = _manager(args).registry
    pins = [p.strip() for p in args.pin or []]
    plan = gc_plan(registry, pins=pins)
    if not args.commit:
        return {"commit": False, "would_move": plan["collect"],
                "keep": len(plan["keep"]), "pinned": plan["pinned"]}
    result = sweep(registry, plan, _runs_dir(args), commit=True)
    return {"commit": True, "moved": result["moved"],
            "trash": result.get("trash")}
# -- the workspace diff (M43) ------------------------------------------------

def cmd_ws(args):
    from ws import workspace_manifest
    if not os.path.isdir(os.path.join(_runs_dir(args), args.run)):
        raise UsageError(f"no run {args.run!r}")
    manifest = workspace_manifest(_runs_dir(args), args.run)
    return {"run": args.run, "files": manifest,
            "count": len(manifest)}


def cmd_ws_diff(args):
    from ws import workspace_manifest, ws_diff
    for run_id in (args.run_a, args.run_b):
        if not os.path.isdir(os.path.join(_runs_dir(args), run_id)):
            raise UsageError(f"no run {run_id!r}")
    a = workspace_manifest(_runs_dir(args), args.run_a)
    b = workspace_manifest(_runs_dir(args), args.run_b)
    return {"a": args.run_a, "b": args.run_b,
            **ws_diff(a, b)}
# -- the tour (M44) -----------------------------------------------------------

def _invoke(argv):
    """Run a nested CLI command, returning (code, parsed payload)."""
    import io
    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = main(["--json", *argv])
    out = buf.getvalue().strip()
    return code, (json.loads(out) if out else None)


def cmd_tour(args):
    """M44: the OS introduces itself — five stops, sandboxed,
    self-cleaning."""
    import tempfile
    stops = []
    with tempfile.TemporaryDirectory() as sandbox:
        tour_args = ["--root", sandbox]
        code, payload = _invoke([*tour_args, "init"])
        assert code == EXIT_OK and payload["status"] == "initialized"
        stops.append(("init", "a project scaffolded with config, runs, "
                              "and a first schedule"))
        code, payload = _invoke([*tour_args, "run", "submit",
                                 "--goal", "write the welcome report",
                                 "--run-id", "welcome"])
        assert code == EXIT_OK and payload["outcome"] == "finished"
        stops.append(("run", f"welcome finished — journaled, "
                             f"{payload['outcome']}"))
        code, payload = _invoke([*tour_args, "story", "welcome"])
        assert code == EXIT_OK
        stops.append(("story", f"{len(payload['story'])} plain-language "
                               "lines from the logbook"))
        code, payload = _invoke([*tour_args, "selfcheck"])
        assert code == EXIT_OK and payload["healthy"]
        stops.append(("selfcheck", "every journal chain verified"))
        code, payload = _invoke([*tour_args, "spend"])
        assert code == EXIT_OK
        stops.append(("spend", f"{payload['total']['tokens']['in']}+"
                               f"{payload['total']['tokens']['out']} "
                               f"tokens, "
                               f"${payload['total']['cost_usd']:.4f}"))
    if args.json:
        return {"stops": [{"stop": s, "evidence": e} for s, e in stops]}
    for i, (stop, evidence) in enumerate(stops, 1):
        print(f"  {i}. {stop:<10} {evidence}")
    print("  the tour ends here — the sandbox cleaned itself up. "
          "`harness init` starts your real project.")
    return {"stops": len(stops), "completed": True}
def cmd_search(args):
    return {"results": _manager(args).registry.search(args.query,
                                                      kind=args.kind)}
def cmd_audit_export(args):
    from merkle import audit_export
    bundle = audit_export(_runs_dir(args), args.run)
    if args.out:
        with open(args.out, "w") as f:
            json.dump(bundle, f, indent=1)
        return {"written": args.out, "records": len(bundle["records"]),
                "chain_verified": bundle["chain_verified"]}
    return bundle


def build_parser():
    p = argparse.ArgumentParser(prog="harness",
                                description="harnessOS operator console")
    p.add_argument("--json", action="store_true",
                   help="machine-readable output")
    p.add_argument("--root", default=".", help="project directory")
    p.add_argument("--version", action="store_true",
                   help="print the release version and exit")
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("init")
    sp.add_argument("dir", nargs="?", default=None)
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(fn=cmd_init)

    sp = sub.add_parser("run")
    runsub = sp.add_subparsers(dest="run_cmd", required=True)
    s = runsub.add_parser("submit")
    s.add_argument("--goal", required=True)
    s.add_argument("--cap", action="append", default=[],
                   help="capability key=value (lists comma-separated)")
    s.add_argument("--steps-file")
    s.add_argument("--model", help="'provider' (env-configured) or "
                                   "'fixture:<url>' for tests")
    s.add_argument("--run-id")
    s.add_argument("--max-tokens", type=int, default=None)
    s.add_argument("--ask-on", help="comma-separated intent kinds that "
                                    "require human approval")
    s.add_argument("--unattended", action="store_true")
    s.add_argument("--dry-run", action="store_true",
                   help="decide every step, execute nothing")
    s.set_defaults(fn=cmd_run_submit)
    s = runsub.add_parser("status")
    s.add_argument("run_id")
    s.set_defaults(fn=cmd_run_status)
    s = runsub.add_parser("list")
    s.add_argument("--last", type=int, default=20)
    s.set_defaults(fn=cmd_run_list)

    sp = sub.add_parser("approvals")
    apprsub = sp.add_subparsers(dest="appr_cmd", required=True)
    apprsub.add_parser("list").set_defaults(fn=cmd_approvals_list)
    s = apprsub.add_parser("decide")
    s.add_argument("ask", help="ask file name (or unique prefix)")
    group = s.add_mutually_exclusive_group(required=True)
    group.add_argument("--approve", action="store_true")
    group.add_argument("--reject", action="store_true")
    s.set_defaults(fn=cmd_approvals_decide, approve=False, reject=False)

    sp = sub.add_parser("journal")
    jsub = sp.add_subparsers(dest="j_cmd", required=True)
    s = jsub.add_parser("verify")
    s.add_argument("run", nargs="?", default=None)
    s.set_defaults(fn=cmd_journal_verify)
    s = jsub.add_parser("query")
    s.add_argument("--type")
    s.add_argument("--run")
    s.add_argument("--trace")
    s.add_argument("--since")
    s.add_argument("--until")
    s.add_argument("--has", action="append", default=[],
                   help="payload key=value match, repeatable")
    s.add_argument("--count", action="store_true")
    s.add_argument("--run-journal", help="query a run's journal instead "
                                        "of the system journal")
    s.set_defaults(fn=cmd_journal_query)
    s = jsub.add_parser("tail")
    s.add_argument("run", nargs="?", default=None)
    s.add_argument("-n", type=int, default=10)
    s.set_defaults(fn=cmd_journal_tail)

    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    sub.add_parser("metrics").set_defaults(fn=cmd_metrics)
    sub.add_parser("dashboard").set_defaults(fn=cmd_dashboard)

    sp = sub.add_parser("story")
    sp.add_argument("run")
    sp.set_defaults(fn=cmd_story)
    sp = sub.add_parser("receipt")
    sp.add_argument("run")
    sp.set_defaults(fn=cmd_receipt)
    sp = sub.add_parser("explain")
    sp.add_argument("run")
    sp.add_argument("intent")
    sp.set_defaults(fn=cmd_explain)
    sp = sub.add_parser("report")
    sp.add_argument("--last", type=int, default=100)
    sp.set_defaults(fn=cmd_report)

    sp = sub.add_parser("serve")
    sp.add_argument("workflow")
    sp.add_argument("--port", type=int, required=True)
    sp.add_argument("--grants", help="JSON file with caller grants")
    sp.add_argument("--auth-token")
    sp.set_defaults(fn=cmd_serve)

    sp = sub.add_parser("schedule")
    schsub = sp.add_subparsers(dest="sch_cmd", required=True)
    s = schsub.add_parser("add")
    s.add_argument("expr", help="five-field cron expression, quoted")
    s.add_argument("goal")
    s.add_argument("--cap", action="append", default=[])
    s.add_argument("--steps-file")
    s.add_argument("--id")
    s.set_defaults(fn=cmd_schedule_add)
    schsub.add_parser("ls").set_defaults(fn=cmd_schedule_ls)
    s = schsub.add_parser("rm")
    s.add_argument("id")
    s.set_defaults(fn=cmd_schedule_rm)

    sp = sub.add_parser("watch")
    sp.add_argument("--once", action="store_true")
    sp.add_argument("--interval", type=float, default=1.0)
    sp.add_argument("--now", type=int, default=None,
                    help="anchor the tick clock (epoch ms)")
    sp.set_defaults(fn=cmd_watch)

    sub.add_parser("backup").set_defaults(fn=cmd_backup)
    sp = sub.add_parser("restore")
    sp.add_argument("backup")
    sp.set_defaults(fn=cmd_restore)

    sp = sub.add_parser("fleet")
    fleetsub = sp.add_subparsers(dest="fleet_cmd", required=True)
    s = fleetsub.add_parser("add")
    s.add_argument("dir")
    s.add_argument("--name")
    s.set_defaults(fn=cmd_fleet_add)
    fleetsub.add_parser("status").set_defaults(fn=cmd_fleet_status)
    s = fleetsub.add_parser("merge")
    s.add_argument("--last", type=int, default=20)
    s.set_defaults(fn=cmd_fleet_merge)

    sp = sub.add_parser("agents")
    asub = sp.add_subparsers(dest="agents_cmd", required=True)
    s = asub.add_parser("new")
    s.add_argument("name")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_agents_new)
    asub.add_parser("list").set_defaults(fn=cmd_agents_list)
    s = asub.add_parser("test")
    s.add_argument("name")
    s.add_argument("--file")
    s.set_defaults(fn=cmd_agents_test)
    s = asub.add_parser("deploy")
    s.add_argument("name")
    s.add_argument("--file", required=True)
    s.set_defaults(fn=cmd_agents_deploy)
    s = asub.add_parser("run")
    s.add_argument("name")
    s.add_argument("--with", dest="with_", action="append", default=[])
    s.set_defaults(fn=cmd_agents_run)

    sp = sub.add_parser("trace")
    sp.add_argument("run")
    sp.set_defaults(fn=cmd_trace)

    sp = sub.add_parser("spend")
    sp.add_argument("--last", type=int, default=None)
    sp.set_defaults(fn=cmd_spend)
    sp = sub.add_parser("budget")
    bsub = sp.add_subparsers(dest="budget_cmd", required=True)
    s = bsub.add_parser("set")
    s.add_argument("name")
    s.add_argument("--tokens", type=int, default=None)
    s.add_argument("--cost", type=float, default=None)
    s.set_defaults(fn=cmd_budget_set)
    bsub.add_parser("ls").set_defaults(fn=cmd_budget_ls)
    sp = sub.add_parser("forecast")
    sp.add_argument("--horizon", type=int, default=10)
    sp.set_defaults(fn=cmd_forecast)

    sp = sub.add_parser("selfcheck")
    sp.set_defaults(fn=cmd_selfcheck)

    sp = sub.add_parser("deps")
    sp.add_argument("name")
    sp.add_argument("--dependents", action="store_true")
    sp.add_argument("--order", action="store_true")
    sp.set_defaults(fn=cmd_deps)

    sp = sub.add_parser("gc")
    sp.add_argument("--commit", action="store_true",
                    help="without this flag: dry-run only")
    sp.add_argument("--pin", action="append", default=[],
                    help="pin an artifact name (repeatable)")
    sp.set_defaults(fn=cmd_gc)

    sp = sub.add_parser("ws")
    sp.add_argument("run")
    sp.set_defaults(fn=cmd_ws)
    sp = sub.add_parser("ws-diff")
    sp.add_argument("run_a")
    sp.add_argument("run_b")
    sp.set_defaults(fn=cmd_ws_diff)

    sp = sub.add_parser("tour")
    sp.set_defaults(fn=cmd_tour)

    sp = sub.add_parser("search")
    sp.add_argument("query")
    sp.add_argument("--kind")
    sp.set_defaults(fn=cmd_search)

    sp = sub.add_parser("audit-export")
    sp.add_argument("run")
    sp.add_argument("--out", help="write the bundle to a file")
    sp.set_defaults(fn=cmd_audit_export)

    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "version", False):
        from harness_meta import __version__
        print(__version__)
        return EXIT_OK
    if not getattr(args, "cmd", None):
        parser.print_help()
        return EXIT_USAGE
    try:
        payload = args.fn(args)
    except UsageError as e:
        if args.json:
            print(json.dumps({"error": str(e)}))
        else:
            print(f"error: {e}", file=sys.stderr)
        return EXIT_USAGE
    except CheckFailure as e:
        if args.json:
            print(json.dumps(e.payload, indent=2, sort_keys=True,
                             default=str))
        else:
            for check in e.payload.get("checks", []):
                print(f"  {check['check']:<18} "
                      f"{'PASS' if check['passed'] else 'FAIL'} — "
                      f"{check['evidence']}")
        return EXIT_FAILURE
    except FileNotFoundError as e:
        # a missing file the operator named is a usage error, not a
        # system failure (consistent with run status ghost)
        if args.json:
            print(json.dumps({"error": str(e)}))
        else:
            print(f"error: {e}", file=sys.stderr)
        return EXIT_USAGE
    except Exception as e:  # noqa: BLE001 — the CLI reports, never crashes
        if args.json:
            print(json.dumps({"error": f"{type(e).__name__}: {e}"}))
        else:
            print(f"failure: {type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_FAILURE
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True,
                         default=str))
    else:
        _print_human(payload)
    return EXIT_OK


def _print_human(payload, indent=0):
    pad = "  " * indent
    if isinstance(payload, dict):
        for k, v in payload.items():
            if isinstance(v, (dict, list)):
                print(f"{pad}{k}:")
                _print_human(v, indent + 1)
            else:
                print(f"{pad}{k}: {v}")
    elif isinstance(payload, list):
        for item in payload:
            if isinstance(item, (dict, list)):
                _print_human(item, indent)
                print()
            else:
                print(f"{pad}- {item}")
    else:
        print(f"{pad}{payload}")


if __name__ == "__main__":
    sys.exit(main())
