# Proposal: a broker-owned decision socket (upstream harnessOS)

visor's artifact of record for this proposal; to be filed upstream as an
issue against dparksports/harnessOS (FILED: harnessOS#2). Not a fork: nothing here is
implemented visor-side, and nothing changes until upstream ships it.

## Motivation (from consuming harnessOS as a desktop trust service)

visorOS runs harnessOS as a resident broker (`harness watch`, root) whose
state the desktop reads. Two frictions surfaced in production-mode use
(visor PROGRESS, Day 5–6):

1. **The operator-is-root read posture.** Any console command that
   touches a `Ledger` opens the journal `O_RDWR` (`run list`,
   `journal query`, `dashboard`). A non-root desktop session therefore
   cannot use them; visor restricts its UIs to the Ledger-free set
   (`approvals list`, `metrics`, `journal tail`, `journal verify`) and
   derives run listings client-side. Workable, but the desktop keeps
   re-implementing projections the console already has.
2. **Decisions via elevation.** `approvals decide` writes broker state,
   so the desktop raises it through narrow sudoers levers
   (`visor-agent-panel --decide *` as root). Correct decisions, journaled
   — but the desktop holds a root lever, and a compromised desktop
   session holds a forge-the-audit-trail primitive (any process can run
   the lever, not just the panel the human sees).

## Proposed surface

A broker-owned local socket (unix socket at the broker's runtime dir,
e.g. `/run/harnessos/broker.sock`), served by the resident broker
process — the same single-writer discipline as the journal:

- `LIST` → the approvals queue (read-only; today's `approvals list`)
- `DECIDE <ask> <approve|reject>` → today's `approvals decide`, executed
  BY THE BROKER (the monitor stays the sole writer of decisions)
- `READ <journal-query>` (optional, later) → safe projections of run
  state, so non-root consumers stop re-deriving listings

Authentication: `SO_PEERCRED`. Membership in a broker-declared group
grants LIST/READ; DECIDE additionally requires the peer to hold the
seat of an interactive (non-remote, non-service) session — the decision
is a HUMAN act, and the socket can check that property directly, which
sudoers never could.

## What this is not

- Not a change to the journal protocol or the envelope (serving surface,
  like `server.py`'s workflow API — upstream precedent).
- Not network exposure: unix socket, local peer credentials, no TCP.
- Not a second decision writer: the broker process runs the same
  `approvals decide` code path the CLI uses today.

## Consumer impact (visor)

The sudo levers retire; the panel/hub drop to plain group membership +
a seat. The fail-closed posture is unchanged: no broker, no decisions.
