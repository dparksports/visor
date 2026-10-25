# harnessOS Protocol — v1 (frozen by P0)

Language-neutral protocol specification. Implementations are disposable; this
document is the contract. Reference implementation: `src/protocol.py` (Python 3.9,
stdlib only).

## Journal envelope

The journal is a JSON Lines file, one record per line, **append-only**. Every
record has exactly these fields:

| Field | Type | Meaning |
|---|---|---|
| `v` | int | Protocol version, currently `1` |
| `seq` | int | 0-based position in the journal |
| `ts` | str | ISO-8601 UTC timestamp (`+00:00` suffix) |
| `type` | str | One of the record types below |
| `payload` | object | Type-specific payload |
| `prev` | str | Hex sha256 of the previous record; genesis = 64 zeros |
| `hash` | str | Hex sha256 of this record (see hash rule) |

## Canonicalization

`canonicalize(value)` = UTF-8 JSON encoding with **recursively sorted object
keys**, separators `,` and `:`, no spaces, `ensure_ascii=false`. This is the byte
string that gets hashed.

## Hash rule

```
hash = sha256( canonicalize({v, seq, ts, type, payload, prev}) )
```

`prev` of the first record ("genesis") is `"0" * 64`. `verify_chain` checks, for
every record: envelope validity, `seq` numbering, `prev` linkage, and hash
recomputation. An append that returns is durable (`fsync` before return).

## Record types

| Type | Payload fields |
|---|---|
| `run.started` | `run_id`, `goal`, `capabilities` |
| `run.resumed` | `run_id`, `from_seq` (last durable seq before restart) |
| `model.turn` | `run_id`, `index` (0-based turn counter), `response` |
| `intent.proposed` | `run_id`, `intent_id`, `intent` |
| `intent.admitted` | `run_id`, `intent_id`, `capability`, `reason` |
| `intent.denied` | `run_id`, `intent_id`, `reason` |
| `effect.executed` | `run_id`, `intent_id`, `receipt` |
| `run.finished` | `run_id`, `answer` |

`intent_id` is deterministic: `intent-<model turn index + 1>`.

## Capability model

`capabilities = { "allow_commands": [program, ...] }` — the programs an
`run_command` intent may execute. File writes are grantable via the run
workspace root (any relative path inside it).

## Intents

- `write_file`: `{"kind": "write_file", "path": <relative path>, "content": str}`
- `run_command`: `{"kind": "run_command", "argv": [str, ...]}`

## Monitor decision procedure (pure function)

`decide(intent, capabilities)` returns
`{"decision": "admit", "capability": str, "reason": str}` or
`{"decision": "deny", "reason": str}`:

1. `write_file`: deny empty paths, absolute paths, or paths with `..` segments;
   otherwise admit with capability `workspace-root`.
2. `run_command`: deny empty/malformed `argv`; admit iff `argv[0]` is in
   `allow_commands` (capability `command:<program>`).
3. Anything else: deny with reason `unknown intent kind`.

Denied decisions are decisions too — they are journaled like admissions.

## Resume semantics

On restart the agent replays the journal and reprocesses dangling work:
an `intent.proposed` with no decision is decided and journaled; an
`intent.admitted` with no `effect.executed` is **re-executed** (at-least-once
effects — effectors must be safe to re-run). Effects are not guaranteed
exactly-once in v1.

## Determinism rules

Canned-model runs use a **logical clock** (`base epoch + seq * 1000 ms`) and a
fixed run ID, so two full runs produce **byte-identical journals**. Wall-clock
time is used only when a real (non-canned) model is configured.

## Tooling (added by v0.2 V0)

Everything runs through the project virtualenv: `.venv/bin/python` — never the
system interpreter. `bash scripts/test.sh` is the single acceptance entry point.
Dependencies only via pinned `requirements.txt` (`requests==2.32.3` was the
first). `.venv/` is gitignored.

## v2 capability model (SPEC v2 — additive, V1)

`capabilities = {"allow_commands": [...], "allow_read_paths": [...],
"allow_domains": [...], "allow_spawn": false}`

- `allow_read_paths`: absolute directories an absolute-path `read_file`/`list_dir`
  may touch (workspace-relative reads need no grant).
- `allow_domains`: hosts (`host` = ports 80/443, or `host:port`) a `fetch_url`
  may touch. Private/loopback/link-local hosts are denied **unless** an
  explicit entry matches — an explicit capability grant wins (fixtures need
  127.0.0.1).
- `allow_spawn`: gates the `spawn_run` intent (M1-2). Never inherited by children.

## New intents (SPEC v2 — additive, V1)

- `read_file {path, offset?, length?}` — ranged read; workspace-relative by
  default, absolute only under `allow_read_paths`.
- `list_dir {path?}` — sorted entries with sizes.
- `fetch_url {url}` — HTTP/HTTPS GET, 10s timeout, body capped at 1 MB
  (over-cap → error receipt).

The monitor stays a pure function: URL parsing and private-range checks are
computation, not I/O.

## Pass-by-reference and the context budget (SPEC v2 — V2)

Constants: `INLINE_LIMIT = 2048`, `PREVIEW_CHARS = 256` (in `src/protocol.py`).
Any tool body (file reads, fetch bodies) at or under `INLINE_LIMIT` stays
inline in its receipt; larger bodies are stored whole under `artifacts/` and
the receipt carries a **handle**: `{ref, bytes, preview, truncated: true}`.
Stream outputs (`run_command` stdout/stderr) always land in artifacts (M0
behavior) and carry previews. The **journal is never truncated** — the limits
govern what enters the model context, not what is recorded.

`src/context.py` — context manager v0: `build_context(records, goal,
capabilities, budget=8192)` assembles the model's working set: pinned goal and
capabilities first, then newest-first journal lines (results before history),
handle-based results as `ref + preview`. Never exceeds the byte budget.
`model.turn` payloads carry the assembled `context` (additive field).

## The real model seam and budgets (SPEC v2 — V3)

`OpenAICompatModel` speaks any OpenAI-compatible `/chat/completions` endpoint,
configured via env (`HARNESSOS_MODEL_BASE_URL`, `HARNESSOS_MODEL_API_KEY`,
`HARNESSOS_MODEL_NAME`). The system prompt instructs the model to respond only
with `{"kind": "intent", ...}` or `{"kind": "final", "answer": ...}`;
`parse_model_response` strips fences, validates against the intent schema, and
allows **one** repair retry before returning a final error answer. No test
performs a live call to a non-localhost address; API keys are never journaled.

Budgets (separate from capabilities): `{max_turns: 20, max_total_tokens?}`.
`model.turn` payloads carry `usage: {input_tokens, output_tokens}` — API usage
when the provider reports it, else the deterministic estimate `ceil(chars/4)`.
The loop checks the projected total **before each turn**; a run over budget
finishes with `budget exhausted` (turns) / `budget exhausted` (tokens). A run
that exhausts its budget is descheduled, not warned. Because a turn's output
is unknown until it completes, the journaled total may overshoot the budget by
at most the final turn's actual usage.

## Claim scope (SPEC v9, M9-0)

Claims cover observations the run did **not** author: `fetch_url` bodies and
external `read_file` content. `run_command` stdout is **excluded by
design**: the process executed inside the sandbox under an admitted,
capability-checked intent — its output is the product of granted authority,
not an external observation. The execution itself is fully journaled
(argv, exit code, output artifact references). If a future backend executes
outside the sandbox, its outputs become claims.

## Language choice (recorded decision)

Stdlib-only Python 3.9 for Milestone 0: the only toolchain on the machine, zero
dependencies for the TCB. The wire format above is language-neutral; the TCB can
be rewritten in Rust later without changing this document.

## SPEC v3 — the edge profile (additive, M51)

Additive on v2; v1/v2 semantics are unchanged where not stated. The edge
profile adapts the frozen protocol to edge deployment: flash durability,
power loss as the normal case, no trusted clock, physical devices, an
egress boundary, and self-update as a governed effect.

### Durability modes and the window

`Ledger(path, durability="fsync"|"window", window_ms=W)`.

- `fsync` (default): the v1 invariant — an append that returns is durable.
- `window`: records are durable within `window_ms`; `append(..., sync=True)`
  flushes everything pending (including earlier appends) before returning;
  `flush()` is the explicit boundary; `durable_seq` is the resume cursor.

The unsynced tail of a window ledger is expected to be lost on power cut;
torn-tail repair on open is the normal path. **The window is sound for
effects only under fencing** (below) — an idempotent effect may re-run
after a lost tail (at-least-once, as v1); a non-idempotent effect may not,
and fencing is what prevents it.

### Fencing — at-most-once for non-idempotent effects

`NON_IDEMPOTENT_KINDS = {device.command, update.apply}` — effects the
world cannot un-happen. Everything else keeps v1 at-least-once semantics.

Protocol: on admission of a non-idempotent intent the loop journals
`effect.commit {run_id, intent_id, fence}` with **sync=True** — durable
BEFORE execution — then executes, then journals `effect.executed` with the
same `fence`. `fence = "fence-" + sha256(run_id, intent_id)[:16]` —
deterministic, unique per (run, intent); a re-proposal under a new intent
id gets a new fence (that is how the model asks again).

Resume rule for a dangling admitted intent (pure, derived from the journal):

- no `effect.commit` → execute now (fenced)
- `effect.commit` without a receipt → **supersede**: journal
  `effect.superseded` and DO NOT re-execute; the effect may have happened,
  it will not happen twice. The model sees the supersede and re-proposes
  under a new intent id if it still wants the effect.
- receipt or supersede present → done

The abstract protocol (phases, crash points, resume) is exhaustively
model-checked in `src/fencing.py:modelcheck` — every interleaving up to
the crash depth, zero violations required.

### Grant attenuation — budgets, never wall time

`capabilities["grant"] = {"max_effects": N, "max_tokens": T}` (optional).
The caller injects journal-derived usage as `_usage` (private, never
journaled); the monitor denies when the projected next effect exceeds the
grant. A partitioned node has no trusted clock; it always has its ledger.
Spawned children may carry a `grant` that must fit inside the parent's
remaining budget (escalation denied, like every other capability).

### The degradation ladder

`normal → partitioned → brownout → recovery` (`src/modes.py`). Each mode
suspends a declared set of intent kinds (deeper = superset, enforced by
test); the monitor denies suspended kinds with the mode named in the
reason. Transitions journal `node.mode {from, to, cause}` in the system
ledger; mode is derived state (`current_mode(records)`). Downward is
always allowed; upward climbs one rung at a time unless `cause="boot"`.

### Typed device capabilities

Devices are declarations: commands with param schemas, reversibility,
reading bounds, and an optional cross-check partner. Intents:
`device.command {device, command, args}` and `device.read {device,
reading}`, gated by `allow_devices` + the injected catalog (`_devices`).
Irreversible commands are DENIED by default and reach the human only via
`ask_on.intents` — irreversible physical effects are approved, never
assumed. Sensor readings enter the believe pipe as claims (source kind
`sensor`): `plausibility` (declared bounds ride with the claim) and
`cross_sensor` (the partner is read from the bus, never from the claim)
verify or reject; verdicts journal like every other claim.

### Egress — the grant compiled into reachability

`egress.compile_acl(allow_domains)` produces a default-deny ACL artifact;
`render_proxy_conf` emits the deployable config (an OS-level proxy on a
gateway is the intended enforcement point). In-process, the compiled ACL
is wired into the effector as configuration (like read_roots): a fetch to
a host not in the ACL never opens a socket. Decision-time (monitor) and
reachability-time (egress) read the same grant — two locks on one door.

### Self-update as a governed effect

`update.apply {manifest}` gated by `allow_update`, NON-idempotent
(fenced). The manifest carries versioned artifacts with sha256s; the
effect flips the A/B slot and journals `update.applied`; `update.rolled_back`
records the flip back. The previously active slot is kept verbatim — that
IS the rollback.

### Portability (recorded decisions)

- The kernel imports on any host: `fcntl` is optional; without it the
  cross-process lock is a no-op valid only under the single-writer
  contract (one process owns one journal).
- On win32, journal fds open with `O_BINARY` — the CRT silently translates
  `\n`→`\r\n` otherwise, corrupting byte offsets (a real find: the suite
  ran on Windows for the first time under M51).
- A failed `Ledger.open()` leaks no descriptor.
- Torn tails include partial UTF-8 codepoints (`ensure_ascii=false`); they
  repair to the last full line, then verify_chain judges the rest.

### Edge evaluation harness

- `src/modelcheck.py` logic lives in `fencing.modelcheck` — exhaustive
  interleavings, not samples.
- `src/powercut.py` — truncation at EVERY byte offset (flash tears
  mid-write), repair, chain verify, no-double-fire assertion.
- `src/os_tax.py` — the governance tax measured: append µs (fsync and
  window), record bytes, decision µs. Reference numbers (dev host, NTFS,
  Python 3.13): append ≈ 2100–3100 µs fsync vs ≈ 28–50 µs window (W=50 ms)
  — the durability window is a ~75× tax cut; decide ≈ 0.7 µs — the
  monitor is free; ≈ 316 B/record — flash wear math starts here.
  Target-SoC numbers belong in `docs/EDGE-EVALUATION.md` when measured.
