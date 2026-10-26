# The daily-driver checklist (G6's real exit criterion)

CI proves the machine on every push; G6 closes when the author works a
full day ON the hardware and journals the session. This is that
procedure. Nothing here is new machinery — every step exercises surfaces
the gates already assert (see PROGRESS.md for the marker each one rides
on).

## Pre-flight (once)

1. Build the appliance disk where CI builds it (mkosi, Linux) and write
   it to the target disk. The G3 layout ships on it: root-A, root-B
   (factory twins), data (NTFS), meta (slot flag).
2. If the Windows leg is in scope for the day: stage the licensed ISO
   per [WINDOWS-VM.md](WINDOWS-VM.md) — bring-your-own-license is the
   product shape, not a gap.
3. Boot it. First boot runs `visor-firstboot` (appliance user, data
   partition format, sudoers mode) — it is idempotent; later boots skip.

## The session checklist

Every line names the surface and what "good" looks like:

| # | Do | Good looks like |
|---|---|---|
| 1 | Boot to the desktop | labwc session on tty1, autologin, waybar up |
| 2 | Win+K (review cards) | panel renders; pending count matches reality |
| 3 | Win+H (Agent Hub) | broker metrics live; runs list with grants-at-start |
| 4 | Win+T (Timeline) | latest run's journal renders; cut points marked |
| 5 | Firefox: `about:policies` | Active: DisableTelemetry=true (the platform policy) |
| 6 | `nft list ruleset` | the `visor` table, forward/input policy drop — default-deny live |
| 7 | Give an agent a task that needs permission | an amber card appears in Win+K; approve it; the run resumes to completion (`g6.loop` is this exact story, in-CI) |
| 8 | Open the Timeline for that run | `run.resumed`, `capability=human-approved`, the executed effect — the decision you made, on the record |
| 9 | Windows VM session (optional) | fenced guest per WINDOWS-VM.md; no egress path |
| 10 | Update drill (optional) | `visor-update.sh`, reboot to slot B, `visor-rollback.sh`, back on A |
| 11 | Reboot mid-day | session state (journal, approvals) survives; desktop returns |

## What breaks the day (and therefore G6)

- Any phone-home: the image has no telemetry paths; if you find one,
  that's a bug, not a feature.
- A decision that isn't journaled: if a review card acts without a
  `decision.human` record, stop — that's a trust-kernel break.
- Egress that isn't default-deny.

## Closing G6

Journal the session in PROGRESS.md (what worked, what friction, what
broke) and move the README ladder's G6 row to DONE with the date. The
gallery (docs/iteration-gallery.md, regenerated every CI run) is the
quantitative record of the machine the day was driven on.
