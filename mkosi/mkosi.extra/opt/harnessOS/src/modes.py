"""The degradation ladder (SPEC v3, M51): node modes as governed state,
not error paths.

    normal -> partitioned -> brownout -> recovery

An edge node loses its uplink, then its power margin. Each mode suspends a
declared set of intent kinds — the scheduler does not "fail" these runs,
the monitor denies them with the mode named in the reason, and every
transition is a journaled `node.mode` record in the system ledger. Mode
state is therefore derived, replayable, and auditable like everything else.

Rules:
  - downward (deeper) transitions are always allowed — degradation is
    never a governance question;
  - upward transitions climb one rung at a time, except cause="boot"
    (a fresh node starts wherever its policy says and says so);
  - `narrow()` is pure: the monitor consults the injected `_mode` key,
    capabilities themselves are untouched.
"""

from protocol import NODE_MODE

MODES = ("normal", "partitioned", "brownout", "recovery")
_LADDER = {name: i for i, name in enumerate(MODES)}

# What each mode suspends. Deeper modes are supersets of shallower ones
# (enforced by tests) — the ladder only ever removes capability.
SUSPENDED_INTENTS = {
    "normal": frozenset(),
    "partitioned": frozenset({
        "fetch_url", "spawn_run", "agent.negotiate", "agent.message",
        "update.apply",
    }),
    "brownout": frozenset({
        "fetch_url", "spawn_run", "agent.negotiate", "agent.message",
        "update.apply", "run_command", "train.start", "train.finetune",
        "model.merge", "device.command",
    }),
    "recovery": frozenset({
        "fetch_url", "spawn_run", "agent.negotiate", "agent.message",
        "update.apply", "run_command", "train.start", "train.finetune",
        "model.merge", "device.command", "write_file", "skill.run",
        "package.install",
    }),
}


def validate_ladder() -> list:
    """The ladder invariant: each mode's suspended set contains the
    previous mode's. Returns violation strings (empty = sound)."""
    violations = []
    for shallower, deeper in zip(MODES, MODES[1:]):
        missing = SUSPENDED_INTENTS[shallower] - SUSPENDED_INTENTS[deeper]
        if missing:
            violations.append(
                f"{deeper} does not suspend everything {shallower} does: "
                f"{sorted(missing)}")
    return violations


def suspended_in(mode: str) -> frozenset:
    return SUSPENDED_INTENTS.get(mode, SUSPENDED_INTENTS["recovery"])


def narrow(capabilities: dict, mode: str) -> dict:
    """Inject the mode as a private capability key. Underscore keys never
    enter the journaled public view (agent filters them)."""
    caps = dict(capabilities or {})
    if mode and mode != "normal":
        caps["_mode"] = mode
    return caps


def can_transition(frm: str, to: str, cause: str = "") -> bool:
    if frm not in _LADDER or to not in _LADDER:
        return False
    if to == frm:
        return False
    if _LADDER[to] > _LADDER[frm]:
        return True  # downward is always allowed
    # upward: one rung at a time, unless boot re-declares
    if cause == "boot":
        return True
    return _LADDER[frm] - _LADDER[to] == 1


def apply_mode(ledger, to: str, cause: str):
    """Transition the node mode, journaled. Derives `frm` from the ledger
    so the record is the whole truth. Raises ValueError on an illegal
    climb."""
    frm = current_mode(ledger.records)
    if not can_transition(frm, to, cause):
        raise ValueError(f"illegal mode transition {frm!r} -> {to!r} "
                         f"(cause {cause!r})")
    return ledger.append(NODE_MODE, {"from": frm, "to": to, "cause": cause})


def current_mode(records) -> str:
    """Derive the mode from journal records — the last transition wins,
    'normal' before any."""
    mode = "normal"
    for rec in records:
        if rec["type"] == NODE_MODE:
            mode = rec["payload"].get("to") or mode
    return mode
