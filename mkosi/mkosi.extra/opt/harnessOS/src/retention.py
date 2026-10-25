"""M46: the retention policy — the OS forgets on purpose.

A `retention` artifact declares trash_age_s and compact_threshold;
`apply_retention` permanently deletes trash entries older than the
window (journaled) and compacts journals past the threshold. The watch
loop applies it every maintenance pass.
"""

import json
import os
import time

from ledger import Ledger, compact_journal


def apply_retention(runs_dir, registry, now=None) -> dict:
    now = now or time.time()
    policy = _policy(registry)
    report = {"trash_deleted": 0, "journals_compacted": 0}
    trash_dir = os.path.join(runs_dir, "trash")
    trash_journal = os.path.join(trash_dir, "trash.journal.jsonl")
    age_s = policy.get("trash_age_s")
    if age_s is not None and os.path.isfile(trash_journal):
        kept = []
        for line in open(trash_journal):
            if not line.strip():
                continue
            rec = json.loads(line)
            ts = rec["ts"]
            from datetime import datetime, timezone
            try:
                rec_time = datetime.fromisoformat(ts).timestamp()
            except ValueError:
                kept.append(line)
                continue
            if now - rec_time > age_s:
                report["trash_deleted"] += 1
            else:
                kept.append(line)
        with open(trash_journal, "w") as f:
            f.writelines(kept)
    threshold = policy.get("compact_threshold")
    if threshold:
        for name in sorted(os.listdir(runs_dir)):
            jp = os.path.join(runs_dir, name, "journal.jsonl")
            if os.path.isfile(jp) and \
                    os.path.getsize(jp) > threshold:
                compact_journal(jp, keep_tail=20)
                report["journals_compacted"] += 1
    return report


def _policy(registry) -> dict:
    arts = registry.all("retention")
    return arts[-1]["content"] if arts else {}
