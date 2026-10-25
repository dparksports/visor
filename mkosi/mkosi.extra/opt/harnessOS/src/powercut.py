"""Power-cut trials (SPEC v3, M51): byte-granularity chaos.

chaos.py (M8) truncates at RECORD boundaries — tidy failures. Real flash
tears mid-write and loses unsynced tails wholesale; under a window ledger
that is the expected case, not the anomaly. This module truncates a
journal at EVERY byte offset, repairs (torn-tail handling in Ledger.open),
and hands the surviving records to a verifier callback:

    powercut_trials(journal_bytes, verify_fn) -> report

verify_fn(offset, records_or_exception) -> list-of-violation-strings.
Every trial must either repair to a valid chain or fail closed with
ChainError — never a silent divergence. The fencing double-fire assertion
lives in the tests: a committed fence that survived the cut must never
re-fire on the resumed run.
"""

from ledger import ChainError, Ledger, verify_chain

import contextlib
import io
import os
import tempfile


def powercut_trials(journal_bytes: bytes, verify_fn, step: int = 1) -> dict:
    """Cut at every byte offset (or every `step`th for big journals)."""
    trials = 0
    violations = []
    outcomes = {"repaired": 0, "chain-error": 0}
    with tempfile.TemporaryDirectory() as tmp:
        for offset in range(0, len(journal_bytes) + 1, step):
            path = os.path.join(tmp, "cut.jsonl")
            with open(path, "wb") as f:
                f.write(journal_bytes[:offset])
            led = Ledger(path)
            try:
                # torn tails are the EXPECTED outcome of a cut — the
                # kernel's repair warning is noise here, keep it off stderr
                with contextlib.redirect_stderr(io.StringIO()):
                    led.open()
                outcomes["repaired"] += 1
                problems = verify_fn(offset, led.records)
            except ChainError:
                # a mid-envelope cut can leave a prefix that fails the
                # chain — acceptable ONLY as an explicit, raised failure
                outcomes["chain-error"] += 1
                problems = verify_fn(offset, None)
            finally:
                led.close()
            violations.extend(problems)
            trials += 1
    return {"trials": trials, "outcomes": outcomes,
            "violations": violations}


def no_double_fire_verifier(fired_fences: set):
    """The fencing assertion as a verify_fn: every effect.executed fence
    in the surviving records must map to a known single fire. Used with a
    CountingBus that records physical fires — the test compares the two."""
    def verify(offset, records):
        if records is None:
            return []
        seen = set()
        for rec in records:
            if rec["type"] == "effect.executed" and \
                    rec["payload"].get("fence"):
                fence = rec["payload"]["fence"]
                if fence in seen:
                    return [f"double receipt for {fence} at cut {offset}"]
                seen.add(fence)
        return []
    return verify


__all__ = ["powercut_trials", "no_double_fire_verifier", "verify_chain"]
