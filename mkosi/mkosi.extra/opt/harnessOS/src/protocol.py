"""harnessOS protocol primitives — frozen by P0 (see SPEC.md).

Envelope validation, canonicalization, and hashing only. No I/O here.
"""

import hashlib
import json

PROTOCOL_VERSION = 1
GENESIS_PREV = "0" * 64

# Pass-by-reference thresholds (SPEC v2, V2). The journal is never truncated —
# these govern what enters the model context, not what is recorded.
INLINE_LIMIT = 2048   # bodies at or under this stay inline in receipts
PREVIEW_CHARS = 256   # handle-based bodies expose this many chars as preview

# Record types
RUN_STARTED = "run.started"
RUN_RESUMED = "run.resumed"
RUN_SPAWNED = "run.spawned"
MODEL_TURN = "model.turn"
INTENT_PROPOSED = "intent.proposed"
INTENT_ADMITTED = "intent.admitted"
INTENT_DENIED = "intent.denied"
EFFECT_EXECUTED = "effect.executed"
RUN_FINISHED = "run.finished"

# System-journal record types (the scheduler's own ledger — same envelope)
SCHED_ENQUEUED = "sched.enqueued"
SCHED_DEQUEUED = "sched.dequeued"
SCHED_COMPLETED = "sched.completed"

# Model-subsystem record types (M3)
REGISTRY_PUBLISHED = "registry.published"
TRAIN_STARTED = "train.started"
TRAIN_EPOCH = "train.epoch"
TRAIN_CHECKPOINT = "train.checkpoint"
TRAIN_FINISHED = "train.finished"

# Experience/learning record types (M4)
RUN_FORKED = "run.forked"

# Believe-pipe record types (M5)
CLAIM_OBSERVED = "claim.observed"
CLAIM_VERDICT = "claim.verdict"
INTENT_ASKED = "intent.asked"
RUN_WAITING = "run.waiting"
DECISION_HUMAN = "decision.human"

# Platform record types (M6)
GRANT_GRANTED = "grant.granted"
GRANT_REVOKED = "grant.revoked"

# Fast-path record types (M7)
RUN_REPLAYED = "run.replayed"
QUOTA_EXCEEDED = "quota.exceeded"
SCHED_PREEMPTED = "sched.preempted"

# Operations record types (M8)
JOURNAL_SNAPSHOT = "journal.snapshot"
JOURNAL_MIGRATED = "journal.migrated"

NEGOTIATION_PROPOSED = "negotiation.proposed"
NEGOTIATION_ACCEPTED = "negotiation.accepted"
NEGOTIATION_REJECTED = "negotiation.rejected"
AGENT_MESSAGE = "agent.message"

# Time record types (M23): schedules, triggers, parked runs
SCHEDULE_CREATED = "schedule.created"
SCHEDULE_FIRED = "schedule.fired"
SCHEDULE_DELETED = "schedule.deleted"
TRIGGER_CREATED = "trigger.created"
TRIGGER_FIRED = "trigger.fired"
TRIGGER_CURSOR = "trigger.cursor"
RUN_PARKED = "run.parked"

# Fleet record types (M28): cross-node dispatch
DISPATCH_SENT = "dispatch.sent"
DISPATCH_RECEIVED = "dispatch.received"

# Network record types (M33): the listening OS
API_REJECTED = "api.rejected"

# Engine record types (M39): conditional plans
WORKFLOW_PLAN = "workflow.plan"

# Edge-profile record types (SPEC v3, M51)
EFFECT_COMMIT = "effect.commit"        # durable fence before a non-idempotent effect
EFFECT_SUPERSEDED = "effect.superseded"  # committed fence, no receipt: never re-execute
NODE_MODE = "node.mode"                # the degradation ladder transition
UPDATE_APPLIED = "update.applied"      # A/B slot flip (self-update as an effect)
UPDATE_ROLLED_BACK = "update.rolled_back"

RECORD_TYPES = frozenset({
    RUN_STARTED, RUN_RESUMED, RUN_SPAWNED, MODEL_TURN,
    INTENT_PROPOSED, INTENT_ADMITTED, INTENT_DENIED,
    EFFECT_EXECUTED, RUN_FINISHED,
    SCHED_ENQUEUED, SCHED_DEQUEUED, SCHED_COMPLETED,
    REGISTRY_PUBLISHED, TRAIN_STARTED, TRAIN_EPOCH, TRAIN_CHECKPOINT,
    TRAIN_FINISHED, RUN_FORKED,
    CLAIM_OBSERVED, CLAIM_VERDICT, INTENT_ASKED, RUN_WAITING, DECISION_HUMAN,
    GRANT_GRANTED, GRANT_REVOKED, RUN_REPLAYED, QUOTA_EXCEEDED,
    JOURNAL_SNAPSHOT, JOURNAL_MIGRATED, SCHED_PREEMPTED,
    NEGOTIATION_PROPOSED, NEGOTIATION_ACCEPTED, NEGOTIATION_REJECTED,
    AGENT_MESSAGE,
    SCHEDULE_CREATED, SCHEDULE_FIRED, SCHEDULE_DELETED,
    TRIGGER_CREATED, TRIGGER_FIRED, TRIGGER_CURSOR, RUN_PARKED,
    DISPATCH_SENT, DISPATCH_RECEIVED, API_REJECTED, WORKFLOW_PLAN,
    EFFECT_COMMIT, EFFECT_SUPERSEDED, NODE_MODE,
    UPDATE_APPLIED, UPDATE_ROLLED_BACK,
})


def claim_id(source_kind: str, source_ref: str, content: str) -> str:
    """Content address of an observation: provenance is part of the identity —
    the same bytes from a different source are a different claim."""
    digest = hashlib.sha256(canonicalize({
        "source_kind": source_kind, "source_ref": source_ref,
        "content": content})).hexdigest()
    return f"sha256:{digest}"

INTENT_KINDS = frozenset({
    "write_file", "read_file", "list_dir", "run_command", "fetch_url",
    "spawn_run", "train.start", "train.finetune", "eval.run", "model.infer",
    "model.route", "memory.recall", "skill.run", "run.fork",
    "package.install", "model.merge", "agent.negotiate", "agent.message",
    "run.wait",
    # SPEC v3 (edge profile)
    "device.command", "device.read", "update.apply",
})


def validate_intent(intent) -> None:
    """Shape-check any intent kind (used by the model response parser)."""
    if not isinstance(intent, dict):
        raise ValueError("intent must be an object")
    kind = intent.get("kind")
    if kind not in INTENT_KINDS:
        raise ValueError(f"unknown intent kind: {kind!r}")
    if kind in ("write_file", "read_file"):
        if not isinstance(intent.get("path"), str) or not intent.get("path"):
            raise ValueError(f"{kind} requires a non-empty path")
    if kind == "run_command":
        argv = intent.get("argv")
        if not isinstance(argv, list) or not argv or \
                not all(isinstance(a, str) for a in argv):
            raise ValueError("run_command requires a non-empty argv of strings")
    if kind == "fetch_url":
        if not isinstance(intent.get("url"), str) or not intent.get("url"):
            raise ValueError("fetch_url requires a url")
    if kind == "spawn_run":
        if not isinstance(intent.get("child_goal"), str) or \
                not intent.get("child_goal"):
            raise ValueError("spawn_run requires child_goal")
        if not isinstance(intent.get("child_capabilities"), dict):
            raise ValueError("spawn_run requires child_capabilities")
    if kind in ("train.start", "train.finetune"):
        if not isinstance(intent.get("dataset_name"), str) or \
                not intent.get("dataset_name"):
            raise ValueError(f"{kind} requires dataset_name")
        if not isinstance(intent.get("model_name") or
                          intent.get("adapter_name"), str):
            raise ValueError(f"{kind} requires model_name or adapter_name")
    if kind == "train.start" and not isinstance(intent.get("spec"), dict):
        raise ValueError("train.start requires a spec object")
    if kind == "train.finetune" and \
            not isinstance(intent.get("suite_name"), str):
        raise ValueError("train.finetune requires suite_name")
    if kind == "eval.run":
        for field in ("model_name", "suite_name"):
            if not isinstance(intent.get(field), str) or not intent.get(field):
                raise ValueError(f"eval.run requires {field}")
    if kind in ("model.infer", "model.route"):
        if "x" not in intent:
            raise ValueError(f"{kind} requires x")
        name_field = "model_name" if kind == "model.infer" else "router_name"
        if not isinstance(intent.get(name_field), str) or \
                not intent.get(name_field):
            raise ValueError(f"{kind} requires {name_field}")
    if kind == "memory.recall":
        if not isinstance(intent.get("query"), str) or not intent.get("query"):
            raise ValueError("memory.recall requires a query")
    if kind == "skill.run":
        if not isinstance(intent.get("skill_name"), str) or \
                not intent.get("skill_name"):
            raise ValueError("skill.run requires skill_name")
        if not isinstance(intent.get("params"), dict):
            raise ValueError("skill.run requires a params object")
    if kind == "run.fork":
        if not isinstance(intent.get("source_run_id"), str) or \
                not intent.get("source_run_id"):
            raise ValueError("run.fork requires source_run_id")
        if not isinstance(intent.get("from_seq"), int) or \
                isinstance(intent.get("from_seq"), bool):
            raise ValueError("run.fork requires an integer from_seq")
    if kind == "package.install" and not isinstance(intent.get("package"),
                                                    dict):
        raise ValueError("package.install requires a package object")
    if kind == "agent.negotiate":
        for field in ("target_agent", "task_description"):
            if not isinstance(intent.get(field), str) or not intent.get(field):
                raise ValueError(f"agent.negotiate requires {field}")
    if kind == "agent.message":
        for field in ("target_agent", "message"):
            if not isinstance(intent.get(field), str) or not intent.get(field):
                raise ValueError(f"agent.message requires {field}")
    if kind == "run.wait":
        if not isinstance(intent.get("event"), str) or not intent.get("event"):
            raise ValueError("run.wait requires a non-empty event name")
    if kind == "model.merge":
        for field in ("base_name", "merged_name", "suite_name"):
            if not isinstance(intent.get(field), str) or not intent.get(field):
                raise ValueError(f"model.merge requires {field}")
        adapters = intent.get("adapter_names")
        if not isinstance(adapters, list) or len(adapters) < 2:
            raise ValueError("model.merge requires >= 2 adapter_names")
    if kind == "device.command":
        for field in ("device", "command"):
            if not isinstance(intent.get(field), str) or not intent.get(field):
                raise ValueError(f"device.command requires {field}")
        if not isinstance(intent.get("args"), dict):
            raise ValueError("device.command requires an args object")
    if kind == "device.read":
        for field in ("device", "reading"):
            if not isinstance(intent.get(field), str) or not intent.get(field):
                raise ValueError(f"device.read requires {field}")
    if kind == "update.apply":
        manifest = intent.get("manifest")
        if not isinstance(manifest, dict) or \
                not isinstance(manifest.get("version"), str) or \
                not manifest.get("version"):
            raise ValueError("update.apply requires a manifest with version")


ENVELOPE_FIELDS = frozenset({"v", "seq", "ts", "type", "payload", "prev", "hash"})


def canonicalize(value) -> bytes:
    """UTF-8 JSON with recursively sorted keys, compact separators."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def record_hash(record: dict) -> str:
    body = {k: record[k] for k in ("v", "seq", "ts", "type", "payload", "prev")}
    return hashlib.sha256(canonicalize(body)).hexdigest()


def _is_hex64(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and \
        all(c in "0123456789abcdef" for c in value)


def validate_record(record) -> None:
    """Raise ValueError on any envelope violation (shape only; chain
    verification recomputes hashes)."""
    if not isinstance(record, dict):
        raise ValueError("record must be an object")
    fields = set(record)
    missing = ENVELOPE_FIELDS - fields
    if missing:
        raise ValueError(f"missing envelope fields: {sorted(missing)}")
    extra = fields - ENVELOPE_FIELDS
    if extra:
        raise ValueError(f"unknown envelope fields: {sorted(extra)}")
    if record["v"] != PROTOCOL_VERSION:
        raise ValueError(f"unsupported protocol version: {record['v']!r}")
    if not isinstance(record["seq"], int) or isinstance(record["seq"], bool) \
            or record["seq"] < 0:
        raise ValueError("seq must be a non-negative integer")
    if not isinstance(record["ts"], str) or not record["ts"]:
        raise ValueError("ts must be a non-empty string")
    if record["type"] not in RECORD_TYPES:
        raise ValueError(f"unknown record type: {record['type']!r}")
    if not isinstance(record["payload"], dict):
        raise ValueError("payload must be an object")
    if not _is_hex64(record["prev"]):
        raise ValueError("prev must be 64 hex chars")
    if not _is_hex64(record["hash"]):
        raise ValueError("hash must be 64 hex chars")


# --- M22-4: secrets discipline ------------------------------------------
# Secret-shaped strings never enter the journal: Ledger.append redacts
# payloads on write. The heuristic is deliberately conservative — it
# matches bearer/API-key shapes and well-known secret FIELD names, not
# arbitrary long strings.

_SECRET_VALUE_PATTERN = r"(sk-[A-Za-z0-9_-]{12,}|Bearer\s+[A-Za-z0-9._\-]{12,})"
REDACTED = "[REDACTED]"
SECRET_FIELD_NAMES = {"api_key", "api-key", "authorization", "token",
                      "secret", "password", "bearer"}


def redact(obj):
    """Deep-copy obj with secret-shaped values replaced by [REDACTED].
    Structurally innocent values pass through unchanged."""
    import re
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in SECRET_FIELD_NAMES \
                    and isinstance(v, str):
                out[k] = REDACTED
            else:
                out[k] = redact(v)
        return out
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, str):
        return re.sub(_SECRET_VALUE_PATTERN, REDACTED, obj)
    return obj
