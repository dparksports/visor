"""The chaos matrix (M8-2): systematic crash-and-resume at every seq
position.

Positions are induced deterministically: the run journal is seeded with the
reference prefix — byte-identical to the file as it exists immediately after
record k is appended — and the run is resumed to completion. A live SIGKILL
sample is covered separately (the M3-2 test); the matrix covers EVERY
position without timing races. Equivalent = same finished answer, same
ordered effect signatures; journal bytes may differ (timestamps, resumed
marks, at-least-once re-executions are permitted by the design).
"""

import json
import os


def effects_signature(records) -> list:
    sig = []
    for rec in records:
        if rec["type"] != "effect.executed":
            continue
        r = rec["payload"]["receipt"]
        key = (r.get("path") or " ".join(r.get("argv", []) or [])
               or r.get("url") or r.get("kind"))
        sig.append(f"{r.get('kind')}:{key}")
    return sig


def finished_answer(records):
    return next((r["payload"].get("answer") for r in records
                 if r["type"] == "run.finished"), None)


def chaos_matrix(reference_records, reference_lines, resume_fn):
    """resume_fn(k, seed_lines) -> (records, lines): executes a resume from
    a journal seeded with the reference prefix. Returns the matrix report."""
    ref_answer = finished_answer(reference_records)
    ref_effects = effects_signature(reference_records)
    report = []
    for k in range(len(reference_records)):
        records, _lines = resume_fn(k, reference_lines[:k + 1])
        answer = finished_answer(records)
        identical = (answer == ref_answer
                     and effects_signature(records) == ref_effects)
        report.append({"position": k, "identical": identical,
                       "answer": answer,
                       "effects": effects_signature(records)})
    diverged = [r["position"] for r in report if not r["identical"]]
    return {"positions": len(report), "report": report,
            "diverged": diverged, "ref_answer": ref_answer,
            "ref_effects": ref_effects}
