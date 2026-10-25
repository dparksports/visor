"""Model tiering (M7-2): big.LITTLE for agent steps.

Pure classification: routine steps (small context, by the deterministic
estimate) go to the small tier; everything else to the large tier. Tiering
never changes WHAT a step does — only WHO computes it.
"""


def classify(context_tokens: int, policy: dict) -> str:
    rule = policy or {}
    threshold = rule.get("max_context_tokens")
    if threshold is None:
        return "complex"
    return "routine" if context_tokens <= threshold else "complex"
