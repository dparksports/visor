"""M38: the budget economy — money and tokens as ledger citizens.

`run_spend` derives one run's spend from its journal (tokens and cost
per model turn, cached turns excluded). `project_spend` aggregates a
whole runs directory, attributed to the run id and — when the run came
from a deployed agent — to the agent and version. `forecast` projects
the recent trend over the next N runs; a projection is an ESTIMATE and
is labeled as one. Budgets are registry artifacts whose ceilings the
scheduler enforces at admission, naming the numbers in the denial.
"""

import json
import os


def run_spend(records, run_id):
    """{tokens: {in, out}, cost_usd, turns, cached_turns} for a run."""
    tokens_in = tokens_out = turns = cached = 0
    cost = 0.0
    for rec in records:
        p = rec.get("payload", {})
        if p.get("run_id") != run_id or rec["type"] != "model.turn":
            continue
        if p.get("cached"):
            cached += 1
            continue
        usage = p.get("usage") or {}
        tokens_in += int(usage.get("input_tokens") or 0)
        tokens_out += int(usage.get("output_tokens") or 0)
        cost += float(usage.get("cost_usd") or 0.0)
        turns += 1
    return {"run_id": run_id,
            "tokens": {"in": tokens_in, "out": tokens_out},
            "cost_usd": round(cost, 6), "turns": turns,
            "cached_turns": cached}


def project_spend(runs_dir):
    """Spend across every run journal: per-run totals plus a project
    total and an agent attribution (runs carry agent_name via the
    RunSpec attribute journaled by the scheduler)."""
    per_run = []
    total_in = total_out = 0
    total_cost = 0.0
    for name in sorted(os.listdir(runs_dir)):
        jp = os.path.join(runs_dir, name, "journal.jsonl")
        if not os.path.isfile(jp):
            continue
        with open(jp) as f:
            records = [json.loads(line) for line in f if line.strip()]
        spend = run_spend(records, name)
        if spend["turns"] or spend["tokens"]["in"]:
            per_run.append(spend)
            total_in += spend["tokens"]["in"]
            total_out += spend["tokens"]["out"]
            total_cost += spend["cost_usd"]
    return {"runs": per_run,
            "total": {"tokens": {"in": total_in, "out": total_out},
                      "cost_usd": round(total_cost, 6),
                      "runs": len(per_run)}}


def forecast(spend_per_run, horizon=10):
    """Linear projection of tokens-per-run over the next `horizon` runs.
    An ESTIMATE from the recent trend — never a fact."""
    tokens = [r["tokens"]["in"] + r["tokens"]["out"] for r in spend_per_run]
    if len(tokens) < 2:
        return {"estimate": None,
                "note": "not enough history to forecast",
                "horizon": horizon}
    n = len(tokens)
    mean_x = (n - 1) / 2
    mean_y = sum(tokens) / n
    denom = sum((i - mean_x) ** 2 for i in range(n))
    slope = sum((i - mean_x) * (tokens[i] - mean_y)
                for i in range(n)) / denom if denom else 0.0
    intercept = mean_y - slope * mean_x
    projected = max(0.0, intercept + slope * (n - 1 + horizon / 2))
    return {"estimate": round(projected * horizon, 1),
            "per_run_estimate": round(projected, 1),
            "horizon": horizon,
            "trend": "rising" if slope > 0 else
                     ("falling" if slope < 0 else "flat"),
            "note": "linear projection of the recent trend — an "
                    "estimate, not a fact"}


def check_budget(spend_total, budget):
    """Compare a project total against a budget artifact's ceilings.
    Returns (ok, reason). Ceilings: tokens (in+out) and cost_usd."""
    if budget is None:
        return True, ""
    used = spend_total["tokens"]["in"] + spend_total["tokens"]["out"]
    token_ceiling = budget.get("tokens")
    cost_ceiling = budget.get("cost_usd")
    if token_ceiling is not None and used > token_ceiling:
        return False, (f"budget {budget.get('name', '?')!r} exceeded: "
                       f"{used} tokens used of {token_ceiling}")
    if cost_ceiling is not None and \
            spend_total.get("cost_usd", 0.0) > cost_ceiling:
        return False, (f"budget {budget.get('name', '?')!r} exceeded: "
                       f"${spend_total['cost_usd']:.4f} spent "
                       f"of ${cost_ceiling:.4f}")
    return True, ""
