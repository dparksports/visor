# Instruction Ledger — the author's directives, as given

A review document: every instruction given to the agent in the
2026-10-25/26 sessions, quoted verbatim, with the context that prompted
it, how it was interpreted, and what it produced (commits and CI runs
are cited; full detail lives in PROGRESS.md). Agent-derived working
rules are labeled as such — they flowed from your approvals, but you
said them by approving, not by wording them.

## 1. The instructions, in order

### 1.1 — "resume"

- **Context:** fresh session; the repo's HANDOFF.md/PROGRESS.md left
  "review cards with journaled approve/reject" as the next item.
- **Interpretation:** continue the project from its own journal of
  record (PROGRESS.md outranked the stale HANDOFF).
- **Produced:** review-cards v1 (`visor-agent-panel` v1, `g6.review`
  gate, SPEC-preserving), including the vacuous-green find in v0's
  data path. Runs 40251111306 (green).

### 1.2 — "approve to implement all remaining, scheduled items one item at a time ; commit and push for each iteration ; and, what are remaining items?"

- **Context:** after 1.1 closed; the journal listed five open items.
- **Interpretation:** (a) enumerate what remained, (b) execute each
  item SEQUENTIALLY — never two in flight — with its own commit(s),
  push, and CI-green witness before starting the next.
- **Produced:** the five items closed in order — product-mode perms
  (three rounds; the Ledger-free read rule), Agent Hub + the live
  consent loop (two rounds; gate state-reset rule), Timeline v0,
  gallery commit-back, daily-driver prep (DAILY-DRIVER.md, README
  ladder, HANDOFF refresh). Runs 40255385838, 40258712952, 40260177206,
  40264132933, plus the red->green pairs journaled in PROGRESS.md.

### 1.3 — "did you need a uac powershell?" *(mid-iteration)*

- **Context:** asked while CI was running, in case elevation was
  needed on the Windows rig.
- **Interpretation/answer:** no — all work is user-space (repo edits,
  git/gh, CI); the offer was acknowledged and declined with the note
  that a real need would be stated explicitly with the exact command.
- **Produced:** nothing (no elevation ever needed, including through
  the live QEMU sessions, which run as the logged-in user).

### 1.4 — "what are the remaining items and how would you plan for the next set of iterations of a dozen?"

- **Context:** after 1.2's five items closed; G6's remainder + debts.
- **Interpretation:** produce a twelve-iteration plan, sequenced, with
  exit criteria and risk notes — planning only, no implementation.
- **Produced:** the four-phase dozen (livable machine → trust depth →
  appliance story → ecosystem/hygiene), delivered as a plan with a
  table of exit criteria and the standing per-iteration mechanics.

### 1.5 — "at which point, users will be able to daily drive it, at least on a hypervisor or qemu, graphically? ; approve to commence the iterations."

- **Context:** after the plan was presented.
- **Interpretation:** answer the "when is it daily-drivable" question
  precisely, and begin executing the dozen under the 1.2 cadence.
- **Answer given:** daily-drivable in QEMU after iteration 1 (this
  session); pleasant after Phase 1; Windows apps at #7; any-hypervisor
  drop-in at #8.
- **Produced:** Iteration 1 — CI boot-assets publication +
  `scripts/rig_session.sh` (live graphical boot, monitor screendump,
  clean powerdown), witnessed on the rig with four finds journaled
  (MSYS cmdline mangling, monitor hold-open timing, the
  heredoc-in-function oddity, wlroots under `-display none`).

### 1.6 — "what iterations are remained?" *(mid-iteration)*

- **Interpretation:** status question — answer, don't divert.
- **Produced:** the remaining-list answer, then completion of
  iteration 1's rehearsal half (desktop screendump witnessed).

### 1.7 — "resume"

- **Context:** after a tool wait was interrupted.
- **Interpretation:** continue the in-flight iteration exactly where
  it stood.
- **Produced:** iteration-1 close-out (run 40273449656 green).

### 1.8 — "what I see is the login prompt in a console, not the graphical desktop; approve to implement each iterations from 2 to 12; commit and push at each iteration completion."

- **Context:** the author looked at the live QEMU window and found
  tty1 at a shell — the "desktop live" screendump had been transient
  (labwc had died silently).
- **Interpretation:** (a) the observation is ground truth and a defect
  report — fix the dying session as part of the work; (b) explicit
  approval for iterations 2 through 12, each with commit+push at
  completion.
- **Produced:** iterations 2–12 in full. The session SUPERVISOR (crash
  = blink, logged), the explicit autostart chain, token-compiled
  taskbar with the agent-status module, consent dialog, kill drill,
  upstream re-vendor + harnessOS#1, egress hot-load (3 rounds), VM
  wizard, VERITY-PLAN + ro-root witness, agent store, gallery shapes,
  and the claw-back analysis closure. Iteration 8 scoped deliberately
  (the ESP layout migration) with groundwork shipped. Final state:
  eleven `g6.*` markers green, run 40294745217 success, gallery
  commit-back `464c322`.

### 1.9 — "resume" / 1.10 — "resume"

- **Context:** two later interruptions mid-dozen (one after a push,
  one after a watch died on a network error).
- **Interpretation:** continue; on the second, diagnose the gh auth
  loss discovered during resume.
- **Produced:** continued rounds; the auth loss was surfaced to you
  as the single blocker (git itself still worked).

### 1.11 — "gh auth logged in; what remained?"

- **Context:** after you re-authenticated gh.
- **Interpretation:** verify the final run's verdict properly, then
  give the remaining-work list.
- **Produced:** confirmation (40294745217 success) and the ordered
  remainder: ESP migration, dm-verity, your hardware day, the upstream
  socket, rig-side proofs, ubuntu-26 prep.

### 1.12 — "document all my previous instructions as a md file for review"

- **Interpretation:** this document — verbatim quotes, interpretations,
  outcomes, and the standing contract, for your review.
- **Status:** delivered here.

## 2. The standing operating contract (what your instructions established)

From 1.2 and 1.8, as applied throughout:

1. **One iteration at a time** — never two in flight; the next begins
   when the previous is witnessed green.
2. **Commit and push at each iteration completion** — separate commits
   per iteration; the push triggers the full CI chain (repo rule 1:
   boot is sacred).
3. **CI-green witness per iteration** — run IDs recorded; red runs are
   diagnosed to root cause and journaled before the fix round.
4. **Your observations are ground truth** (from 1.8) — the user-visible
   state outranks the agent's last screenshot.
5. Status questions get status answers (1.4, 1.6, 1.11); approvals
   (1.2, 1.5, 1.8) authorize implementation, not silence — findings
   and finds are reported as they land.

Agent-derived working rules (labeled — these flowed from the above,
not from your wording): rehearse on the host before pushing; every
stateful gate block resets its own state; never let a commit message
contain a skip marker unintentionally; one file touched by two
iterations gets split staging.

## 3. Inherited standing rules (pre-session, from the project you directed)

These predate this session and bound everything above — see
HANDOFF.md "The rules that must not drift" for the current text:
boot is sacred (CI boots every push); marker-contract changes are
version bumps; harnessOS is consumed, never forked (the Ledger-free
read surface and the sudo-lever pattern live under this rule); exit
codes 0/1/2; no telemetry, no accounts, no phone-home.

## 4. Open authorizations

- **None standing beyond this document.** The dozen (1.5/1.8) is
  closed; the ESP migration (iteration 8 proper) was offered, not yet
  approved; the hardware day (the real G6) is yours.
