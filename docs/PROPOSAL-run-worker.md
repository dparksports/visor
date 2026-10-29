# Proposal: an unprivileged run-worker execution path (upstream harnessOS)

visor's artifact of record for this proposal; to be filed upstream as an
issue against dparksports/harnessOS (FILED: harnessOS#3; companion to #2). Not a fork: nothing here is
implemented visor-side, and nothing changes until upstream ships it.
Aligned against upstream @ 70fce74 (post-Day-15); the premises were
re-verified there (Ledger still opens O_RDWR at src/ledger.py:131; the
approvals surface is still `approvals list | decide`).

## Motivation (from consuming harnessOS as a desktop trust service)

visor de-rooted its broker on Day 11 (it10: DynamicUser — caged root
became caged nobody). But RUNS still inherit the SUBMITTER's power,
because `run submit` is the client process: approved `run_command`
steps exec from the submitter's identity, wholesale.

Concretely on the visor desktop: the Agent Center raises its task
submit through a narrow sudo lever, so a run whose entire approved
intent is "write one note file" (`allow_commands=sh`, one argv)
nevertheless executes as root. Least privilege is violated at the exec
boundary — the capability grammar grants narrowly, but the execution
identity grants everything the submitter had. And the journal never
says so: it records WHAT was approved and THAT it ran, but the
privilege is implicit in who happened to submit — an audit gap, not
just a sandboxing gap.

## Proposed surface (upstream decides the shape)

- A broker-owned run worker: submission posts steps to the resident
  broker (watch) or a spool it already owns; a worker process executes
  `run_command` steps under a CONFIGURABLE IDENTITY (a dedicated static
  user, or a `DynamicUser=yes` unit on systemd hosts) — nobody by
  default, not the submitter.
- Privilege re-raised per capability, never wholesale: a grant that
  demands power (e.g. an allow_* mapping to an ambient capability or a
  file capability) elevates exactly that worker action; everything else
  stays unprivileged. The capability grammar is unchanged — only WHERE
  execution happens and WITH WHAT identity moves.
- The journal gains an execution-context record (worker identity,
  capability-derived elevations) so the privilege story is explicit on
  the record, not implicit in the submitter's uid.
- Backward compat: direct (non-broker) submits keep today's semantics,
  journaled as submitter-privileged.

## What this is not

- Not a sandbox spec — the cage is the consumer's job (visor's unit
  already sheds the filesystem/syscall surface; this is about identity).
- Not a capability-model change — allow_* stays as-is.

## Consumer impact (visor)

Together with the decision-socket proposal, the desktop stops being a
privilege-raising surface entirely: submits and decisions both go to
the broker over the socket, and approved commands run as nobody+grants
instead of root. The sudo levers retire; the audit trail states the
execution identity on every run.
