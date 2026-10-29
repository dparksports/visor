# visorOS — the remaining ladder, and why each rung earns its window

Working document (Day 11). Every item names its exit criterion, its
dependencies, and the reason it exists — the test for inclusion is
always the same: a gate that can go red, or a human proof that no gate
can substitute. Status words: LANDED / CODE-COMPLETE / BLOCKED /
QUEUED.

## 1. Land Layer 3 (it11 Agent Center + it13 scrubber) — CODE-COMPLETE

**What**: the branch `it11-agent-center` carries the desktop run-spawn
surface (Win+G, governed task allowlist, the validated `--run` lever,
ask-wait-resume UX), slide-in ask notifications (mako + the spool
watcher), the timeline scrubber, and their witnesses (`g6.center`
drives the real lever as the real desktop user; `g6.notify`; the
scrub `--check` in `g6.timeline`).

**Why it matters**: until now the consent loop could only be *observed*
in CI — a real user could not hand an agent a task from the desktop
(the hub is status/kill by design; run submission was root-side). The
Center is the last missing surface of the product's core sentence:
*ask, decide, act, record*. It also unblocks two human proofs (items 3
and 2) and delivers what docs/TEST-DRIVE.md already promises.

**Blocked on**: the rig's WSL NAT (Windows-level wedge; admin
`Restart-Service hns/winnat` or a reboot). One build + one 4-phase
witness lands it and ships `rig-latest`.

## 2. The daily-driver session — G6's real exit — QUEUED (needs 1)

**What**: a full work day ON the hardware per docs/DAILY-DRIVER.md,
journaled; the ladder row moves to DONE.

**Why**: G6's exit criterion is explicitly human — every CI-provable
marker is green; what is unproven is that a person can *live* in it.
It is also the only source of Layer 4's raw material: the friction
notes no gate can synthesize (what the hand reaches for, what confuses,
what the Timeline actually tells a tired reader at 4pm).

## 3. Live hub-kill drill — QUEUED (needs 1)

**What**: a real run spawned from the Center on a live, persisted
boot, killed through the hub's validated lever mid-run; journal keeps
the dangling story; resubmission resumes.

**Why**: the kill lever is proven every boot by `g6.kill`, but in test
posture. The operator's red button deserves one witnessed proof in
product mode — with state that survives the kill, on disk. (Day 11
scoped this honestly: it was impossible before the Center existed;
now it is one calm window.)

## 4. it9 rungs — the verified root becomes THE root — QUEUED (heavy)

**What**: (a) squashfs + writable overlay so the gates themselves run
on the dm-verity base instead of the rw parallel path; (b) per-slot
hash pinning in the ESP for the A/B disk (update = build + write +
pin + flip); (c) UKI signing when the Secure Boot story lands.

**Why**: today's verity boot proves the mechanism, but the product's
daily boot is still an unverified rw root — tamper-evidence as a
parallel proof, not a posture. Rung (a) closes that; (b) extends it to
updates (the current dd-copy slots are atomic but not tamper-evident);
(c) closes the one documented hole — the cmdline hash rides an
unsigned ESP, so an attacker who rewrites the ESP could re-pin the
hash; a signature makes the pin itself unforgeable. Sequence: (a)
unblocks nothing else but changes every gate (own window); (b) rides
G3's machinery; (c) needs a key/provisioning story first.

## 5. Upstream harnessOS #2/#3 — FILED, external cadence

**What**: the broker-owned decision socket (LIST/DECIDE over
SO_PEERCRED + an interactive-seat check) and the unprivileged
run-worker path (per-capability privilege, journaled execution
context). Artifacts: docs/PROPOSAL-*.md; issues harnessOS#2, #3.

**Why**: today a compromised desktop session holds sudo levers —
narrow, validated, but still a forge-the-audit-trail primitive — and
approved runs inherit the submitter's power wholesale. Both are
upstream protocol questions (consume-never-fork); landing them retires
the levers and de-roots execution. visor's part when they ship: adopt,
delete the levers, extend the gates to prove the socket posture.

## 6. Windows BYO-ISO drill — QUEUED (author's calm window)

**What**: real Windows install through the in-image VM wizard
(docs/WINDOWS-VM.md), fenced guest witnessed.

**Why**: the differentiator — "the pure Windows goods, not the bad
ones" — is the one leg CI can never prove (licenses, ISOs, hours of
install). Two ISOs are staged in Downloads; the CI half (fenced guest
boots, `-net none`) is green.

## 7. When Actions billing clears — housekeeping (user's lever)

Un-soften the live-smoke step (its first CI green gets witnessed),
deliberately migrate runners to ubuntu-26 (pinned to 24.04 today —
the migration must be chosen, not ambient), and let CI re-verify the
commits the local gate has carried alone.

## 8. Layer 4 — the plain-language phrase-book — QUEUED (needs 2)

**What**: intents expressed in human sentences, rendered to the
capability grammar.

**Why**: "no experience needed" is the test-drive's promise; the
phrase-book extends it from touring to living. It must be *derived*
from real daily-driver friction (item 2), not invented at a desk —
that ordering is the plan.

## Sequencing in one line

1 (machine lever) → 3 (fast, rides 1) → 2 (author's day) → 8 (feeds on
2); 4 in its own heavy windows; 5 external; 6 any calm window; 7 the
moment billing clears. Two levers sit with the owner throughout: the
WSL NAT fix and Actions billing.
