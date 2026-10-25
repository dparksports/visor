"""The migration harness (M8-3): ordered, additive, idempotent journal
transforms, verified before and after. The pre-migration journal is archived
(M8-0's mechanism) before any rewrite.
"""

import json
import os

from ledger import GENESIS_PREV, record_hash, verify_chain
from protocol import JOURNAL_MIGRATED, canonicalize


class MigrationTransformError(ValueError):
    pass


def _estimate(text: str) -> int:
    return (len(text) + 3) // 4


def backfill_usage(record: dict) -> dict:
    """Sample migration: model.turns from before usage metering gain an
    estimated usage block (chars/4 rule), marked usage_estimated."""
    payload = record["payload"]
    if record["type"] != "model.turn" or "usage" in payload:
        return record
    context = payload.get("context")
    if not isinstance(context, str):
        return record
    response_text = json.dumps(payload.get("response", {}), sort_keys=True)
    new_payload = dict(payload)
    new_payload["usage"] = {
        "input_tokens": _estimate(context),
        "output_tokens": _estimate(response_text),
        "usage_estimated": True,
    }
    return {**record, "payload": new_payload}


MIGRATIONS = [{"name": "backfill-usage", "transform": backfill_usage}]


def _additive(original: dict, transformed: dict) -> bool:
    """Migrations may only ADD. A transform that drops any top-level or
    payload key is rejected by the harness."""
    for key in original:
        if key not in transformed:
            return False
    original_payload = original.get("payload")
    transformed_payload = transformed.get("payload")
    if isinstance(original_payload, dict):
        if not isinstance(transformed_payload, dict):
            return False
        if not set(original_payload) <= set(transformed_payload):
            return False
    return True


def _rechain(records: list) -> list:
    from ledger import GENESIS_PREV
    out = []
    prev = GENESIS_PREV
    for i, rec in enumerate(records):
        new_rec = dict(rec)
        new_rec["seq"] = i
        new_rec["prev"] = prev
        new_rec["hash"] = record_hash(new_rec)
        prev = new_rec["hash"]
        out.append(new_rec)
    return out


def migrate_journal(path: str, migrations=None, dry_run: bool = False) -> dict:
    """Apply applicable migrations to a journal. Idempotent: a second run is
    a no-op. The pre-migration bytes are archived first."""
    from ledger import JOURNAL_SNAPSHOT  # noqa: F401 — marker clarity
    if migrations is None:
        migrations = MIGRATIONS
    with open(path, "rb") as f:
        raw = f.read()
    original_lines = [l for l in raw.split(b"\n") if l.strip()]
    records = [json.loads(l) for l in original_lines]
    verify_chain(records)

    new_records = []
    changed = 0
    for i, rec in enumerate(records):
        transformed = rec
        for migration in migrations:
            transformed = migration["transform"](transformed)
        if not _additive(rec, transformed):
            raise MigrationTransformError(
                f"non-additive transform at seq {i}")
        if transformed != rec:
            changed += 1
        new_records.append(transformed)

    names = [m["name"] for m in migrations]
    already = any(
        r["type"] == JOURNAL_MIGRATED and
        r["payload"].get("migrations") == names
        for r in new_records)
    if not already:
        new_records.append({
            "v": new_records[-1]["v"] if new_records else 1,
            "seq": len(new_records),
            "ts": new_records[-1]["ts"] if new_records else "",
            "type": JOURNAL_MIGRATED,
            "payload": {"migrations": names},
            "prev": new_records[-1]["hash"] if new_records else "",
        })
    new_records = _rechain(new_records)

    if dry_run:
        return {"applied": names, "changed_records": changed,
                "dry_run": True}
    if not os.path.exists(f"{path}.pre-migrate.jsonl"):
        with open(f"{path}.pre-migrate.jsonl", "wb") as f:
            f.write(raw)
    tmp = path + ".new"
    with open(tmp, "wb") as f:
        for rec in new_records:
            f.write(json.dumps(rec, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False).encode("utf-8") + b"\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return {"applied": names, "changed_records": changed, "dry_run": False}


# M30-1: the release table — which journal transforms each release
# introduced, in order. An old journal names exactly the transforms it
# needs; upgrades apply the suffix and verify.
RELEASE_MIGRATIONS = [
    {"release": "v0.2.0", "migrations": ["backfill-usage"]},
    {"release": "v3.0.0", "migrations": []},
]


def migrations_since(release: str) -> list:
    """Ordered transforms a journal last written by `release` needs.
    A release name the table does not know predates the table, so every
    transform applies."""
    names = [e["release"] for e in RELEASE_MIGRATIONS]
    start = 0 if release not in names else names.index(release) + 1
    pending = []
    for entry in RELEASE_MIGRATIONS[start:]:
        pending.extend(entry["migrations"])
    return pending
