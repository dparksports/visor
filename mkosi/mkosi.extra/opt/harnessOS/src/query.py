"""M35: the indexed ledger — the ledger stays queryable at scale.

`query(records, ...)` is the pure filter combinator. The index
(`build_index`) maps type->positions and run->positions as a derived
artifact whose content hash names the exact journal it was built from —
a stale index declares itself stale. Queries use a fresh index when one
exists and rebuild otherwise; results are identical either way.
"""

import hashlib
import json
import os


def _match(record, type=None, run_id=None, since=None, until=None,
           trace=None, payload_has=None):
    if type is not None and record.get("type") != type:
        return False
    payload = record.get("payload", {})
    if run_id is not None and payload.get("run_id") != run_id:
        return False
    if trace is not None and payload.get("trace_id") != trace:
        return False
    if since is not None and (record.get("ts") or "") < since:
        return False
    if until is not None and (record.get("ts") or "") > until:
        return False
    if payload_has:
        for key, value in payload_has.items():
            if payload.get(key) != value:
                return False
    return True


def query(records, count=False, **filters):
    """Filter records by type, run_id, since/until (ISO timestamps,
    inclusive), trace_id, and payload key/value equality. With count=True
    returns the number of matches instead of the records."""
    matches = [r for r in records if _match(r, **filters)]
    return len(matches) if count else matches


def journal_fingerprint(records):
    """The content hash naming the exact journal an index was built
    from — the index carries its own staleness."""
    return "sha256:" + hashlib.sha256(
        json.dumps([r["hash"] for r in records],
                   sort_keys=True).encode("utf-8")).hexdigest()


def build_index(records):
    """Type->positions and run->positions derived from the records."""
    by_type = {}
    by_run = {}
    for i, rec in enumerate(records):
        by_type.setdefault(rec["type"], []).append(i)
        run_id = rec.get("payload", {}).get("run_id")
        if run_id:
            by_run.setdefault(run_id, []).append(i)
    return {"journal_fingerprint": journal_fingerprint(records),
            "count": len(records),
            "by_type": by_type,
            "by_run": by_run}


def index_is_fresh(index, records):
    return index is not None and \
        index.get("journal_fingerprint") == journal_fingerprint(records)


def query_with_index(records, index, count=False, **filters):
    """A query accelerated by the index. Candidate positions come from
    the most selective available position list; the pure filter still
    decides every candidate — the index only narrows the scan."""
    if not index_is_fresh(index, records):
        return query(records, count=count, **filters)
    candidates = None
    if filters.get("type") is not None:
        candidates = index["by_type"].get(filters["type"], [])
    if filters.get("run_id") is not None:
        run_positions = index["by_run"].get(filters["run_id"], [])
        if candidates is None:
            candidates = run_positions
        else:
            wanted = set(run_positions)
            candidates = [p for p in candidates if p in wanted]
    if candidates is None:
        candidates = range(len(records))
    matches = [records[p] for p in candidates
               if _match(records[p], **filters)]
    return len(matches) if count else matches


def index_for_journal(journal_path, registry=None):
    """Build (or reuse) the index artifact for a journal. Without a
    registry, returns the in-memory index."""
    with open(journal_path) as f:
        records = [json.loads(line) for line in f if line.strip()]
    index = build_index(records)
    if registry is not None:
        name = f"journal-index:{os.path.basename(journal_path)}"
        existing = registry.by_name(name)
        if existing is None or \
                existing["content"].get("journal_fingerprint") != \
                index["journal_fingerprint"]:
            registry.register("journal_index", name, index,
                              created_by="query-engine")
    return index
