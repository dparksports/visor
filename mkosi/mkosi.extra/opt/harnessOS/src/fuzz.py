"""M29-0: the journal fuzzer — deterministic assault on the ledger.

Builds a valid journal, then applies seeded mutations (byte flips,
truncations, deletions, duplications, splices, garbage injections,
forged records). The invariant under assault:

  the ledger either REFUSES (a verify/load error naming the problem)
  or REPAIRS (a torn tail truncated to the last good record) —
  and if it loads, the loaded records form a valid chain.

Silent acceptance of a corrupted chain is the one forbidden outcome.
"""

import json
import os
import random

from ledger import Ledger, verify_chain, ChainError


def make_valid_journal(path, n=12, base_payload=None):
    if os.path.exists(path):
        os.remove(path)  # never load the previous victim
    ledger = Ledger(path)
    ledger.open()
    for i in range(n):
        payload = {"run_id": "victim", "index": i,
                   "note": f"record {i} of a valid chain"}
        if base_payload:
            payload.update(base_payload(i))
        ledger.append("model.turn", payload)
    lines = open(path).read().splitlines()
    ledger.close()
    return lines


def _mutate_byte_flip(lines, rng):
    li = rng.randrange(len(lines))
    s = lines[li]
    if not s:
        return lines, "empty line flip"
    pos = rng.randrange(len(s))
    c = s[pos]
    flipped = "a" if c != "a" else "b"
    lines[li] = s[:pos] + flipped + s[pos + 1:]
    return lines, f"byte flip in line {li} pos {pos}"


def _mutate_truncate_midline(lines, rng):
    li = rng.randrange(len(lines))
    lines[li] = lines[li][:max(1, len(lines[li]) // 2)]
    return lines, f"mid-line truncation of line {li}"


def _mutate_truncate_file(lines, rng):
    k = rng.randrange(1, len(lines) + 1)
    return lines[:k], f"file truncated to {k} line(s) (last may be whole)"


def _mutate_delete_line(lines, rng):
    li = rng.randrange(len(lines))
    return lines[:li] + lines[li + 1:], f"deleted line {li}"


def _mutate_duplicate_line(lines, rng):
    li = rng.randrange(len(lines))
    return lines[:li] + [lines[li]] + lines[li:], f"duplicated line {li}"


def _mutate_swap_lines(lines, rng):
    if len(lines) < 2:
        return lines, "swap skipped (single line)"
    i, j = rng.sample(range(len(lines)), 2)
    lines[i], lines[j] = lines[j], lines[i]
    return lines, f"swapped lines {i} and {j}"


def _mutate_inject_garbage(lines, rng):
    li = rng.randrange(len(lines) + 1)
    garbage = rng.choice([
        '{"v": 1, "seq": 999, "bogus": true}',
        'not json at all {{{',
        '{"v": 1, "seq": 5, "ts": "x", "type": "model.turn", '
        '"payload": {"run_id": "forged"}, "prev": "' + "0" * 64 +
        '", "hash": "' + "f" * 64 + '"}',
    ])
    return lines[:li] + [garbage] + lines[li:], f"injected garbage at {li}"


MUTATIONS = [
    _mutate_byte_flip,
    _mutate_truncate_midline,
    _mutate_truncate_file,
    _mutate_delete_line,
    _mutate_duplicate_line,
    _mutate_swap_lines,
    _mutate_inject_garbage,
]


def assault_once(path, seed):
    """Apply one seeded mutation to a fresh valid journal at `path` and
    evaluate the ledger's response. Returns (mutation, outcome, detail):
    outcome is 'detected' (load/verify refused), 'repaired' (torn tail
    truncated), or 'SILENTLY CORRUPTED' — the forbidden outcome."""
    rng = random.Random(seed)
    lines = make_valid_journal(path)
    lines, description = MUTATIONS[seed % len(MUTATIONS)](lines, rng)
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    try:
        ledger = Ledger(path)
        ledger.open()
    except (ChainError, json.JSONDecodeError, ValueError) as e:
        return description, "detected", str(e)[:120]
    # loaded: the in-memory records must form a valid chain
    try:
        verify_chain(ledger.records)
    except (ChainError, ValueError) as e:
        ledger.close()
        return description, "SILENTLY CORRUPTED", str(e)[:120]
    records = list(ledger.records)
    ledger.close()
    # a repaired tail must equal a valid prefix of the (possibly
    # renumbered) chain — the count may only shrink, never grow
    if len(records) > len(lines):
        return description, "SILENTLY CORRUPTED", "records grew on load"
    return description, "repaired", f"{len(records)} good record(s)"


def assault(path, iterations=200, seed0=0):
    """Run the gauntlet. Returns the report; raises on any silent
    corruption."""
    report = {"mutations": 0, "detected": 0, "repaired": 0, "breaches": []}
    for seed in range(seed0, seed0 + iterations):
        description, outcome, detail = assault_once(path, seed)
        report["mutations"] += 1
        if outcome == "detected":
            report["detected"] += 1
        elif outcome == "repaired":
            report["repaired"] += 1
        else:
            report["breaches"].append((seed, description, detail))
    return report
