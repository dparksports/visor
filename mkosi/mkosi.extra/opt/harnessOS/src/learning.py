"""The learning curve (M4-5, efficiency Stage 5's exit criterion).

Measurement only: given profiler reports for a manual run and a skill-based
run of the same task shape, quantify the cost decay. The tests enforce that
both runs performed the same effects — a cheaper run that did less is a bug,
not a decay.
"""


def cost_curve(manual: dict, skill: dict) -> dict:
    manual_tokens = (manual.get("totals", {}).get("in", 0)
                     + manual.get("totals", {}).get("out", 0))
    skill_tokens = (skill.get("totals", {}).get("in", 0)
                    + skill.get("totals", {}).get("out", 0))
    decay = (round(skill_tokens / manual_tokens, 4)
             if manual_tokens else None)
    return {
        "manual_turns": manual.get("turns", 0),
        "manual_tokens": manual_tokens,
        "skill_turns": skill.get("turns", 0),
        "skill_tokens": skill_tokens,
        "decay_ratio": decay,
    }
