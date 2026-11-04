# PROGRESS — the build journal

Day-close discipline: every working session ends with what was witnessed,
what failed, what is next. Evidence paths are relative to the repo root.

## Day 0 — 2026-10-24 — Iteration 0: the boot leg goes green

**Witnessed:** on the rig (Windows, QEMU 11.1.0, WHPX):

```
BOOT LEG: PASS
uptime-to-marker 0.38 s   wall 1.37 s   accel whpx
mem_total_kb 468172   mem_available_kb 432652   (≈ 34.7 MiB in use)
clean poweroff ("reboot: Power down" at kernel t=0.41 s)
```

Evidence: `build/boot.log`, `build/metrics.json`.

Built today:

- `scripts/fetch_assets.py` — Debian kernel (6.1.0-50-amd64, bookworm line)
  pulled from the pool as a .deb and extracted in pure Python (ar + tar.xz,
  no binutils on this host); Alpine 3.24.3 minirootfs.
- `scripts/mkinitramfs.py` — tar→cpio/newc stream transform (no extraction
  to disk: the rig has no symlink/mknod privileges and no cpio), with the
  Rust init as `/init` and a busybox-sh fallback implementing the same
  marker contract.
- `init/` — Rust static-pie init, zero crates, cross-built from the Windows
  host with rust-lld against x86_64-unknown-linux-musl (378 KiB). PID 1
  mounts proc/sysfs/devtmpfs, reads uptime/meminfo, prints markers, powers
  off via the reboot syscall.
- `scripts/boot_test.py` — QEMU driver + marker parser + `build/metrics.json`;
  exit-code contract 0/1/2.
- `SPEC-BOOT.md` v1 frozen; `DESIGN.md` v0.1 frozen; gate ladder in README.

Finds on the way:

1. Debian pool kernel debs are `-amd64-unsigned` now; first fetch regex
   missed them. Fixed.
2. `mount(2)` takes 5 args — the 4-arg wrapper left garbage in `r8` and
   every mount failed EFAULT-style while markers still printed. This is why
   G1 gets a guest-side assertion leg, not just marker parsing.
3. `kernel_version` is null under `quiet loglevel=3` (noted as a v1 gap in
   SPEC-BOOT.md; fix in v2 via uname).

Open items (next session, in order):

- G1: apply sysctl + nftables + cmdline hardening inside the image; add the
  guest-side check script; add init parity test (Rust vs busybox markers).
- Wire `test/` with the G0 exit-criterion assertions (script exists, runs
  boot_test, asserts uptime < 5 s and mem budget).
- mkosi full-image job in CI (ubuntu) — first desktop bring-up (G2):
  labwc + waybar + wofi + firefox-esr with `config/firefox/policies.json`.
- Publish: gh repo create dparksports/visor --private, push, watch Actions.

Numbers to beat (Day 0 baseline): uptime 0.38 s, in-use 34.7 MiB, wall 1.37 s.

## Day 0 addendum — CI green on both legs; repo pushed

**Witnessed:** `github.com/dparksports/visor` (private), run
`40164442105` — all three jobs green:

- `boot-leg-ubuntu` 44 s — KVM permission-denied on the runner, accel
  ladder fell back to **tcg (pure emulation): BOOT LEG PASS, uptime 3.22 s,
  in-use 33.3 MiB, GATE G0 PASS**. Software emulation inside budget.
- `boot-leg-windows` 2m20s — clean runner reproduced the rig path end to
  end: musl cross-build → initramfs → WHPX boot, uptime 1.59 s, PASS.
- `appliance-image` — soft gate (`|| exit 0` by design until G2 lands).

Find #4 of the day: the first CI run failed on ubuntu with exit 1 — my
accel loop only retried on *exceptions*, not QEMU non-zero exits, so
`-accel whpx` (Windows-only) crashed the script on Linux instead of falling
back. Fixed: `_AccelUnavailable` on non-zero exit, platform accel lists
(`whpx,tcg` / `kvm,tcg`). Rig re-verified after the fix (0.37 s).

Three environments, one marker contract, all green: rig 0.37 s (whpx),
windows CI 1.59 s (whpx), ubuntu CI 3.22 s (tcg). Gate G0 is closed.

Next session starts at G1 (see HANDOFF.md ordering).

## Day 1 — 2026-10-25 — Iteration 1: the G1 hardening leg goes green

**Witnessed** (rig, WHPX):

```
GATE G1: PASS
gate_g1: parity identical over 15 checks
gate_g1: rust: VISOR G1 HARDENING PASS, uptime 0.99s, in-use 31.4 MiB
gate_g1: sh:   VISOR G1 HARDENING PASS, uptime 1.00s, in-use 31.1 MiB
```

Evidence: `build/g1-rust.log`, `build/g1-sh.log`, `build/metrics-g1.json`.

What is now enforced on every boot (and on both inits, identically):

- kernel cmdline: `lockdown=confidentiality init_on_alloc=1 init_on_free=1
  slab_nomerge page_alloc.shuffle=1 vsyscall=none module.sig_enforce=1 panic=-1`
- lockdown LSM verified in-guest via securityfs (`[confidentiality]`)
- 11 sysctls ratcheted (kptr_restrict=2, dmesg_restrict=1,
  perf_event_paranoid≥3, unprivileged_bpf_disabled=1,
  unprivileged_userns_clone=0, max_user_namespaces=0, kexec_load_disabled=1,
  randomize_va_space=2, suid_dumpable=0, core_pattern=|/bin/false)
- `modules_disabled=1` one-way door: readback=1 AND write-0 refused
- net posture: zero routes, zero listeners (default-deny by absence;
  nftables ruleset enforcement moves to the image at G2+)

Built today:

- Rust init G1 block (ratchet-only semantics; at-least for paranoid)
- busybox-sh parity init implementing the identical 15 checks
- `mkinitramfs.py --init rust|sh|auto --out PATH`
- `boot_test.py --initrd/--log/--metrics` (defaults unchanged) + hardened APPEND
- `test/gate_g1.py`: the parity oracle — boots BOTH inits, requires
  byte-identical G1 blocks, v1 contract intact, budgets held
- SPEC-BOOT.md → v1.1 (additive; G1 block + cmdline frozen into the contract)
- CI: ubuntu leg now cross-builds the Rust init too and runs gate_g1 on
  both legs

Finds on the way:

1. The parity oracle earned its keep on its very first run: the Rust
   listener counter missed that the `/proc/net/tcp` header begins with
   spaces (`"  sl: ..."`), so `starts_with("sl")` never matched and two
   headers were counted as sockets — rust said `net.listeners=2 fail`
   while sh said `0 ok`. Two implementations caught in one run what one
   would have shipped as a false FAIL (or worse, masked a real listener).
   Fix: trim before matching.

Costs recorded honestly:

- uptime marker 0.37 s → 0.99 s. That is the price of init_on_alloc+free,
  slab_nomerge, page_alloc.shuffle and the in-guest hardening/verification
  work itself. Still 5× inside the 5 s budget; in-use unchanged ~31 MiB.
  The speed pillar now means "sub-second *with* hardening on" — G3's
  measured-boot work will try to claw some of this back (deferred
  hardening after marker, stricter budgets).

Open items (next session, in order):

- G2: mkosi image bring-up in CI (ubuntu): labwc + waybar + wofi +
  firefox-esr + policies.json install path; boot the image headless in
  CI QEMU; assert desktop session reaches "ready" marker ≤ 512 MiB.
  The appliance-image job graduates from soft-gate to required once green.
- SPEC-BOOT v2 candidate: `kernel=<release>` line from uname in the G1
  block (closes the null kernel_version gap).
- Then G3 (squashfs + A/B), G4 (Windows VM leg), G5 (harnessOS broker leg).

### Day 1 addendum — G1 witnessed in CI on both legs

Run `40165437210`: `GATE G1: PASS` on ubuntu (tcg: rust 2.66 s / sh 2.82 s,
parity identical, in-use 31.1 MiB) and on windows (whpx: 3.36 s / 3.05 s,
parity identical, 31.4 MiB). One CI fix needed: the new ubuntu cargo step
ran at repo root instead of `init/` (the windows leg's `working-directory`
was right; mine wasn't) — fixed, re-pushed, green. G1 is closed across all
three environments. Day 1 work continues into G2 (mkosi round 1).

## Day 1 (cont.) — G2: the desktop image builds, boots, and passes — REQUIRED

**Witnessed** (run `40171279640`, ubuntu CI, tcg, 2 GiB guest):

```
VISOR G2 USERSPACE READY
uptime=35.39
mem_total_kb=2020964   mem_available_kb=1816128    (in-use ≈ 199 MiB)
g2.firefox_policy ok
g2.nft_default_drop ok
g2.compositor ok        (labwc, headless, survived 5 s)
g2.waybar ok            (taskbar alive under labwc)
VISOR G2 HARDENING PASS (sysctl posture re-asserted in the real image)
VISOR G2 READY
GATE G2: PASS  (job graduated from soft-gate to REQUIRED + 512 MiB budget)
```

Evidence: `build-g2-serial.log` (artifact), run history.

The G2 leg now proves, on every push: a Debian trixie mkosi image carrying
the Fluent-styled labwc/waybar shell, Firefox ESR with the telemetry-off
policy, live nftables default-deny (audit showed `table=visor` registered),
and the hardening sysctl posture — boots headless in CI, runs the compositor
and taskbar, reports, powers off, under budget. In-use at check time:
**≈199 MiB** (full systemd desktop stack + compositor + taskbar).

The 11 rounds it took (each an honest find, journaled):

1. postinst copied config/ files that don't exist in the mkosi sandbox →
   moved ALL config into the `mkosi.extra/` tree.
2. `mkosi | tee` masked mkosi's exit (ubuntu steps lack pipefail) →
   `set -o pipefail`.
3. `ukify` missing (noble mkosi vs Bootable UKI path) → apt tools +
   (later) sidestepped entirely.
4. `Checksum`/`Bootable` were in swapped mkosi sections → fixed.
5. `bootctl kernel-identify` (systemd 256+) missing on noble's bootctl 255
   → Bootable=no + CI-side bootctl shim + boot via extracted kernel
   (`qemu -kernel`), our cmdline.
6. `fonts-selawik` dropped from trixie → `fonts-inter` (the token stack
   already fell back to Inter).
7. mkosi's bwrap sandbox has **no /dev/null** → my `id visor >/dev/null`
   broke and useradd couldn't create home → **no postinst at all**: service
   enablement via wants-dir symlinks (CI-created), appliance user created
   at first boot by `visor-firstboot.service`.
8. git doesn't track the empty wants dir → `mkdir -p` in CI.
9. mkosi sets `INITRD=No` when Bootable=no → `initramfs-tools` in-image +
   chroot `update-initramfs` in CI before kernel extraction.
10. `-drive` on q35 is SATA → root is `/dev/sda1`, not `vda1`; the initrd
    waited for a disk that didn't exist and dropped to its shell.
11. Debian's interactive `systemd-firstboot` wizard blocked the boot at a
    console prompt → masked (`/dev/null` symlink). This round also
    confirmed round-10's quiet milestone: **nftables default-deny loaded
    live in the image**.

Budgets: G2 gate asserts all seven markers + in-use < 512 MiB. Current:
199 MiB. Boot-leg budgets: 8 s (runner jitter, see above), in-use 120 MiB.

## Day 2 — 2026-10-25 — G3: the appliance leg goes green

**Witnessed** (run `40202778835`, `GATE G3: PASS`, metrics-g3.json):

```
boot A: slot=A version=1  data_ntfs ok   hardening PASS
update:  g3.update_done   flag -> 'B'    (in-image dd copy + version bump)
boot B: slot=B version=2  rollback_done  flag -> 'A'
boot A: slot=A version=1                  (factory restored)
cycle complete: A(v1) -> update -> B(v2) -> rollback -> A(v1)
```

Built:

- `scripts/mk_appliance.py` — carves the GPT appliance disk from the G2
  image: root-A, root-B (byte-identical factory copies), data (250 MiB,
  firstboot formats NTFS), meta (1 MiB; byte 0 = active-slot flag 'A').
  Pure python + sfdisk on files; no loop mounts, no root.
- `visor-update.sh` (in-image): dd active→inactive root, mount inactive,
  bump /etc/visor-version, flip the meta flag. `visor-rollback.sh`: one
  flag byte. The gate plays the bootloader's single role — read the flag,
  boot the named slot — so the update/rollback loop is entirely in-image
  code. (Real bootloader reads the same byte at G3.1.)
- g2check gained the g3 block (slot/version/ntfs/update/rollback markers),
  gated on the meta partition existing so the G2 single-partition image
  still passes its own gate.

Rounds it took (honest finds):

1. The g3 block ran on the G2 image too — no sda3 there → overall FAIL
   dragged G2's gate down. Gated the block on sda4 existing.
2. Data partition never formatted: `! blkid /dev/sda3` is the wrong
   condition — blkid exits 0 even without a signature. Decide by probe
   OUTPUT (`blkid -o value -s TYPE | grep -q .`).
3. The tty1 autologin labwc raced the headless labwc mid-check (serial
   showed `localhost login:` between markers; waybar died waiting for a
   socket). Test mode now skips session-start in .profile; g2check waits
   for the compositor socket and exports WAYLAND_DISPLAY by name.

Ladder note: next is **G5 (harnessOS broker leg) before G4** — reordering
rationology: G4's Windows half needs the user's ISO regardless (bring-your-
own-license is inherent), while G5 is fully CI-provable now (harnessOS is
stdlib-only Python). G4's CI half (fenced VM runtime with a free guest)
follows.

### Day 2 addendum — G5 and G4(CI half) green; gallery live

Run `40206275229` — the full required chain on every push:

```
GATE G2: PASS                    (desktop image, 7 markers + budget)
GATE G3: PASS                    (A/B + update/rollback cycle)
GATE G5: PASS                    (three-beats + chain verified IN-IMAGE,
                                 in-use 188.3 MiB, uptime 31.7 s)
GATE G4 (CI half): PASS          (fenced guest booted by in-image qemu,
                                 -net none, outer uptime 36.96 s)
[gallery] 3 rows -> docs/iteration-gallery.md (artifact)
```

**G5 — the broker leg.** The harnessOS frozen kernel is vendored into the
image (`/opt/harnessOS`, commit `de5108d` recorded in VENDORED.md) and the
appliance proves the trust kernel runs inside it: the upstream three-beat
exit criterion (admit+execute, deny, real SIGKILL, resume-from-journal)
plus `harness journal verify` chain check, both executed by the image
itself on every push. Rounds: r1 missed that `journal verify` lives in
`harness_cli.py` (console surface), not `cli.py`; fixed in r2. Broker as a
resident daemon + review-card UI over the journal = the G6 desktop work.

**G4 — the fenced VM leg, CI half.** The image ships qemu; the gate boots
our own boot leg (pool kernel + busybox initramfs) as a guest *inside* the
running appliance under nested emulation, with `-net none` (structural
egress fence) on top of the G2-proven forward-drop ruleset. Windows itself
is bring-your-own-ISO per docs/WINDOWS-VM.md (rig-witnessed procedure:
provisioning wizard, host-enforced fence, disposable overlays riding the
G3 machinery). First-round green.

**G6 — partial.** `scripts/build_gallery.py` renders every metrics file
into `docs/iteration-gallery.md`, regenerated and uploaded each run. What
remains for the product gate: commit-back or pages publish of the gallery,
the agent desktop surfaces (panel, review cards, Agent Hub) over the
journal, and — the real G6 — the author's daily-driver session on hardware.

## Day 3 (plan Day 1) — resident broker + SPEC-BOOT v1.2 — GREEN

Run green on all jobs. `visor-broker.service` now runs `harness watch` as a
resident service at boot (StateDirectory=visor; the 200/CHDIR find: systemd
chdirs to WorkingDirectory BEFORE ExecStartPre — StateDirectory creates it).
`g6.broker ok` rides in every image-boot gate. SPEC-BOOT v1.2: `kernel=`
line in the G1 block, both inits, parity held (16 checks, rig-verified).
Wine question settled in-thread: optional sandboxed tier at most, never the
base — containment is the product. Windows Home/Pro RemoteApp friction
documented in docs/WINDOWS-VM.md scope. Next (plan Day 2): agent panel
skeleton (Win+K over the journal).

## Day 4 (plan Day 2) — agent panel v0 — GREEN

`visor-agent-panel` (Win+K, foot window): runs + pending approvals straight
from the broker root via harness_cli; `g6.panel ok` rides every image gate
(data-path check; empty listings are legal states, only Traceback fails).
Find: harness_cli exit codes on empty listings made the first --status
brittle — semantics fixed in r2. Next (plan Day 3): review cards with
journaled approve/reject.

## Day 5 (plan Day 3) — review cards v1 — journaled approve/reject

`visor-agent-panel` v1: pending asks render as numbered review cards
(amber; argv/path detail, run/intent ids, escalation reason), decisions go
through `harness approvals decide` — one action path for the interactive
commands (`approve N` / `reject N`) and the machine path (`--decide N
--approve|--reject`), so every decision writes the ask-file decision AND a
`decision.human` record into `runs/system.journal.jsonl` (upstream console
surface; the panel never writes broker state). New gate marker `g6.review
ok` (test boots only): files two asks per the upstream operator-demo
pattern (the ask file IS the queue's contract), drives approve on card 1
and reject on the renumbered card 1, asserts the out-of-range guard
refuses, asserts both `decision.human` records (true/false) by ask_file,
and `journal verify` stays green.

**Witnessed on the rig host** (full rehearsal against the vendored
harnessOS with a temp broker root; image run rides CI as ever):

```
status exit 0 → approve card 1 (green, approved=true) → reject card 1
(green, approved=false, card b renumbered to 1) → guard "no pending card 9
(1-0)" exit 1 → journal: decision.human ×2 (true/false by ask_file) →
chain verified (3 records) → MARK: g6.review ok, FAIL=0
negative rehearsal (ask removed): AssertionError + g6.review fail, FAIL=1
```

Two honest finds, both caught by the local rehearsal before CI:

1. **v0's data path was dead in-image and its gate marker passed
   vacuously.** `"$H" cmd` — a *quoted* string var — is one giant command
   name (exit 127, "No such file or directory"), and that text contains no
   `Traceback`, so `--status` exited 0 while the panel never once talked
   to harness_cli (the interactive loop just showed its "(no runs yet)"
   fallbacks). Fix: harness_cli is invoked through shell *functions*
   (`hc`/`hcj`), never string vars; `--status` now requires both listings
   to exit 0 (127/absent console = broken data path, not an empty-but-
   legal state) and then checks for Traceback. The vacuous green is
   structurally impossible now.
2. `python3 - <<EOF` fed the program AND consumed stdin, so piping JSON
   into the same invocation delivered EOF to `json.load` (first dry-run
   round: JSONDecodeError on every card). Fix: python blocks take their
   data as a file argument (mktemp), the heredoc carries only the program.

Open items (next session, in order):

- Product-mode perms: g2check drives the panel as root; the desktop user
  via foot needs read access to /var/lib/visor/runs (StateDirectory group
  or a broker read API over the seam) — decide before the Agent Hub work.
- Agent Hub (status/grants/kill views over the journal) — plan Day 4.
- Timeline/undo projection (`run.resumed`, overlay seq ranges) after that.

### Day 5 addendum — witnessed in CI (run `40251111306`, all jobs green)

Serial log markers from the image boot: `g6.broker ok`, `g6.panel ok`
(now under the non-vacuous --status semantics — the console really ran),
`g6.review ok` — approve/reject both journaled, guard refused, chain
verified, in-image. boot-leg-ubuntu, boot-leg-windows, appliance-image
(G2+G3+G5+G4 chain) all success. Review cards v1 is closed.

## Day 5 (cont.) — product-mode perms — the desktop user reads and decides

The journal's open question ("StateDirectory group or a broker read API")
is settled: **group**. The vendored server surface has no approvals/decide
endpoint, and adding one is a fork of the frozen protocol (upstream
proposal territory, not visor code). So:

- **Read**: `visor-broker.service` gained `Group=visor` — systemd chowns
  the StateDirectory to root:visor, so everything the broker writes is
  group-readable and the desktop panel/hub views read the broker root with
  no elevation. The broker now also orders `After=visor-firstboot.service`
  (the visor group must exist before Group= can resolve — it didn't
  before; the race just never mattered until now).
- **Decide** (the write): one narrow sudoers lever,
  `/etc/sudoers.d/visor-panel` — `visor ALL=(root) NOPASSWD:
  /usr/local/bin/visor-agent-panel --decide *`. The panel re-invokes
  itself under sudo for decisions when not root; arguments are validated
  by the panel either way, and the decision still journals decision.human
  through harnessOS. Everything else (reads) stays unprivileged. sudo
  ships in the image already; firstboot enforces the 0440 sudoers mode
  every boot (git packs 0644; sudo ignores world-readable sudoers).
- `g6.perms ok` rides the image gate, proven AS user visor: `--status`
  as the desktop user, then `--decide 1 --approve` as the desktop user,
  then the decision.human record asserted and the chain verified.

Host rehearsal: decide path + perms assertion PASS; interactive loop now
survives bad input (`set -u` killed it on a bare `approve` — $2 unbound;
usage is shown instead). Tradeoff recorded honestly: the desktop user can
now WRITE broker state through exactly one validated lever, but cannot
touch the journal except through that lever's journaled path; full
desktop-compromise hardening (broker-owned decision socket) is an upstream
protocol proposal, not a visor-side patch.

### Day 5 perms r2 — the read surface must be Ledger-free (run 40254447327 red)

First CI round failed `g6.perms fail` → `VISOR G2 FAIL`. Evidence dump
(added this round — r1 swallowed its own failures with `>/dev/null`):
sudoers loaded, ask filed, but the desktop-user `--status` died. Root
cause: `run list` (and any `_manager` command) opens the system journal
`O_RDWR` (`Ledger._open_locked` — operator-is-root posture upstream; the
console assumes it). A non-root reader gets EPERM on the root-owned
journal. Not fixable visor-side without forking vendored code, and
group-writable journals would let any compromised desktop process forge
the audit trail — rejected.

**The rule that comes out of this: the desktop-user read surface is the
Ledger-free command set** — `approvals list`, `metrics`, `journal tail`,
`journal verify` (plain file reads). Every `run list`/`journal query`
style need is derived client-side from `journal tail` projections.
Writes stay exactly where they were: the sudo levers (root), whose paths
journal through harnessOS. Panel `--status` and the runs view now obey
this; the Agent Hub (next) is built on it from the start.

### Day 5 perms r3 — witnessed in CI (run `40255385838`, all green)

`g6.perms ok` in the serial log: `--status` and `--decide 1 --approve`
both proven AS user visor (Ledger-free reads + sudo lever), decision.human
asserted, chain verified. Product-mode perms are closed.

## Day 5 (cont. 2) — Agent Hub v0 + the live consent loop

`visor-agent-hub` (Win+H, foot): broker metrics, pending-review count,
latest run completions WITH the capabilities granted at start (read from
each run's own journal — a projection, never a second source), and the
live agent process listing. All reads Ledger-free per the perms rule.
One write: `kill PID` — validated against the hub's own listing (never
the resident broker), raised through its own narrow sudoers lever when
not root. `g6.hub ok` rides every image boot (data path).

`g6.loop ok` (test boots) — the human-in-the-loop story end to end,
discovered while designing the hub: `run submit --steps-file --ask-on
run_command` parks on a MONITOR-escalated ask (a real ask, not a
manufactured file — first time in-gate), the panel decides it, and
resubmitting resumes the journaled run to completion:

```
submit → intent.asked (program 'echo' not in allow_commands) → run.waiting
panel --decide 1 --approve → decision.human (system journal)
submit → run.resumed (from_seq) → intent.admitted capability=human-approved
       → effect.executed (echo, exit 0) → run.finished; both chains verify
```

Host rehearsal: the loop block verbatim (two path-substitution artifacts
chased — wrong broker root in a copied panel, and Windows python can't
open MSYS /tmp paths inside heredocs; in-image paths are fine), hub kill
validation (refuses unlisted/non-numeric pids, interactive loop survives
bare `kill`). A real SIGKILL drill through the hub lever is rig work, not
CI — noted open.

r2 find (run `40256723524` red, then green): the FIRST boot of the image
passed everything (`g6.hub ok`, `g6.loop ok`), but the G5 gate's boot of
the same image failed `g6.loop` with `ask never appeared (pend=0)` — gate
boots share the image's persisted broker state, and the previous boot's
approved decision let the resubmitted run finish without ever parking.
Every gate block must reset its own state first: `rm -rf runs/g6loop` +
its ask file before submit. Same reason g6.review/g6.perms rm their asks
— now applied to the loop too. Witnessed green across every gate boot in
run `40258712952` (`g6.hub ok` + `g6.loop ok` in the first boot AND the
G5-gate boot). Agent Hub + live consent loop: closed.

## Day 5 (cont. 3) — Timeline v0 — the journal as a scrub axis

`visor-timeline` (Win+T): a run's journal rendered in seq order with the
cut points marked (`run.resumed ── cut recovered, replay from seq N`),
asks amber, human approvals green, denials red. `u N` renders the
fork-from-N view — what a `run.fork` would replay, at-least-once noted —
RENDER ONLY (executing a fork is a broker-side intent; the desktop never
executes). `--render RUN` is the one-shot machine path. Ledger-free
reads (`journal tail`), data via file argv (the `python3 - <<EOF` stdin
trap bit me once more mid-build — caught in host rehearsal before push).
`g6.timeline ok` rides test boots, greping the g6loop timeline for both
the cut point and the human approval. Witnessed green in run `40260177206`
— all seven g6 markers now ride every image boot: broker, panel, hub,
review, perms, loop, timeline.

## Day 5 (cont. 4) — gallery commit-back (G6's publish half)

The iteration gallery regenerates every run; now it also commits itself
back to main as `visor-ci` when the run is a green push to main
(`contents: write` on the appliance-image job; `[skip ci]` on the
gallery commit — a gallery-only push has nothing to boot). PR runs keep
the artifact-only behavior. The gallery becomes part of the repo's
living record instead of a perishable artifact.

What remains of G6 after this: the author's daily-driver session on
hardware — docs/DAILY-DRIVER.md is the procedure; CI cannot do this one
for us.

### Day 5 close-out — the [skip ci] trap, and the day's ledger

Find: the gallery commit-back push (ce1d982) triggered ZERO runs — its
own commit message contained the literal marker string (documenting the
gallery commits), and GitHub honors skip markers in the HEAD commit
message of a push. The workflow change shipped unverified; the next
clean-message push is its first execution. Recorded in HANDOFF rule 1.

The scheduled items this session, each its own green iteration:
perms (r1 red → r3 green, the Ledger-free read rule), Agent Hub + live
consent loop (r2: gate state reset across image boots), Timeline v0,
gallery commit-back, daily-driver prep (DAILY-DRIVER.md + README ladder
+ HANDOFF refresh). Seven g6 markers ride every image boot. What is left
is metal: the author's day on the machine.

Next: Timeline/undo projection (plan Day 5), then gallery commit-back.




## Day 6 — Iteration 1: the live session — visorOS boots to a DESKTOP

**Witnessed on the rig** (WHPX, windowed, run 40267683458's image +
boot-assets artifacts; screendump evidence in build/session/session.png):

```
CI image + kernel/initrd → qemu -kernel, NO visor.test flag
→ systemd → getty@tty1 autologin → .profile exec labwc
→ DESKTOP LIVE: labwc compositor + waybar (clock 18:36, tray, layout)
```

The image was always a live machine waiting to be booted without the
test flag; now the path is one command: `scripts/rig_session.sh up`
(windowed; --headless; --persist; shot/down via the telnet monitor).
CI publishes the boot assets every green run, so any host with QEMU
can do this. Daily-driving in QEMU starts here.

Four finds, all rehearsed into fixes before the witness:

1. **MSYS path conversion mangles the kernel cmdline** — Git Bash
   converted `root=/dev/sda1` inside `-append` to a Windows path; the
   initramfs tried to mount `C:/Program` and dropped to its shell.
   CI (Linux) and boot_test.py (python list-args, no shell) never hit
   it. Fix: `MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*"` on the exec,
   qemu runs with cwd=build/session and relative paths only.
2. **Telnet monitor needs the connection held open** — closing right
   after send drops the command before QEMU executes it (screendump
   silently never happened). Fix: 1.5 s hold, then poll for the file.
3. **A heredoc inside a shell FUNCTION called in a subshell silently
   no-ops under Git Bash** — mon() as written produced no file and no
   error while the byte-identical inline form worked. shot() now uses
   the inline body. Unexplained; recorded.
4. **Headless `-display none` starves wlroots** — autologin exec'd
   labwc, which died for lack of a connector (getty respawn loop on
   serial). Windowed SDL boot: connector present, desktop lives. The
   headless rehearsal mode boots to the tty only — fine for serial
   evidence, useless for desktop evidence.

Next: Iteration 2 — Fluent desktop substance (waybar agent module,
wofi, swaybg, tokens live-read; CI screenshots).

## Day 6 (cont.) — Iteration 2: a session that survives + a desktop with substance

Honest correction first: the Day-6 "desktop live" witness was TRANSIENT —
the author found tty1 sitting at a bare shell (labwc had died silently
after the screendump; serial shows getty respawns). One-shot `exec labwc`
in .profile meant any compositor death ends the session. Fixed:

- `~/.local/bin/visor-session` — the session SUPERVISOR (.profile execs
  it): labwc is restarted after a beat on exit, every death logged to
  ~/.local/state/visor/session.log. A crash is now a blink, not a
  console.
- `~/.config/labwc/autostart` — the explicit session chain: compile
  waybar's stylesheet from tokens.json, raise swaybg, start waybar. The
  live desktop's bar no longer depends on who-feels-like-starting-it.
- `waybar-style.py` — tokens.json → style.css at session start (one token
  file drives the shell; Personalize → restart restyles everything).
- `visor-module.sh` — the taskbar agent-status module: pending review
  count from the Ledger-free console surface, amber when a decision
  waits, click opens the review cards. Rehearsed idle + pending.
- The G2 gate now proves the REAL session path: labwc comes up via the
  same autostart chain the live desktop uses (`g2.autostart` — compiled
  stylesheet + swaybg + waybar alive), not a hand-rolled stand-in.
- Desktop evidence in CI: grim screenshot inside the guest, marker-
  fenced base64 on serial, unpacked to a `g2-desktop.png` artifact (soft
  marker this round; graduates once proven across runners).

Next: Iteration 3 — consent dialog v0 (grants rendered at run start).

## Day 6 (cont. 2) — Iteration 3: the consent dialog

`visor-consent` (Win+C): the capability grant recorded at `run.started`,
rendered in consent language — "may run: echo, ls", "net, only:
arxiv.org", amber "needs your approval before: run_command", or green
"nothing — no commands, no reads, no net, no spawn" — plus a live
chain-verified line. The ask-side (may THIS action run?) remains the
review cards; this is the what-did-I-agree-to projection. Ledger-free
(the run's own journal); `--render RUN` is the machine path. Rehearsed
against ask-only, grants-rich, and missing runs.

`g6.consent ok` rides test boots: renders the g6loop fixture's grant and
requires the approval line, the grant header, and a verified chain.

Iteration 2 r2 (same push): the first CI screenshot round showed the
compositor + swaybg but NO bar in frame while `g2.waybar ok` passed —
process-alive is not bar-mapped (the module's first python call delays
the first render under tcg). Settle raised to 10 s; waybar now logs to
~/.local/state/visor/waybar.log with a tail riding the serial; and the
CI extractor strips the guest's CRLF before fencing (the first round's
anchored grep never matched — ONLCR; found by decoding the block by
hand and by a YAML-breaking CR byte that double-unescaping planted in
the workflow — fixed escape-free).

### Iteration 3 witnessed (run 40277148429, red on waybar only)

`g6.consent ok` on its first ride (with g6.timeline, g6.loop, all seven
g6 markers green). The run failed ONLY on `g2.waybar fail` — r2's log
redirect needed ~/.local/state/visor, which the session supervisor
mkdirs in live boots; test boots bypass the supervisor (g2check starts
labwc directly), so waybar's `>>` failed on a missing directory and the
line never launched. Find: an autostart chain must own its
preconditions — `mkdir -p` now rides the autostart itself (r3). The
live path was never broken; the gate caught the divergence, which is
the gate doing its job.

## Day 6 (cont. 3) — Iteration 4: the kill drill

`g6.kill ok` (test boots): a ten-second run is submitted in the
background, its live process is found by the hub's own listing pattern,
the hub's guard must REFUSE an unlisted pid, the real pid is killed
THROUGH `visor-agent-hub --kill` (SIGKILL), the journal must show no
run.finished (dangling by design — the drill's race assert), and
resubmission resumes to completion with the chain verified. The
operator's red button, exercised end-to-end in CI; assertions
rehearsed on synthetic journals before the push.

r2 (run 40278055735 find): the drill's FIRST CI round killed too early
— pgrep saw the submit at spawn, the SIGKILL landed during python
startup, before run.started existed; the "resume" was really a fresh
run (no run.resumed; both asserts failed correctly). The drill now
waits for `intent.admitted` in the run's journal before killing — a
mid-effect kill with genuinely dangling state — and asserts the journal
exists. Everything else in the round was green (r3's waybar fix held;
g2.waybar ok).

Next: Iteration 5 — upstream re-vendor (70fce74) + the decision-socket
proposal.

## Day 6 (cont. 4) — Iterations 4-5 closed

**Kill drill GREEN** (run `40278882980`): `g6.kill ok` — live run,
admitted and mid-effect, killed through the hub lever (guard refused the
unlisted pid), journal dangling by design, resumed to completion, chain
verified. The desktop artifact finally carries the full shell too:
Start button, the "Agents: idle" status module, clock and tray, over
the swaybg background — the token-compiled taskbar, objectively in CI.

**Iteration 5 — upstream sync + proposal**: vendored src/ re-vendor at
upstream `70fce74` (H Day 15 close-out, LIVE agent). Delta vs de5108d:
`src/context.py` only (additive inline-content previews in read/fetch
receipts); SPEC.md and everything else byte-identical — recorded in
VENDORED.md. The decision-socket proposal is filed upstream as
harnessOS issue #1 (unix socket + SO_PEERCRED; DECIDE executed by the
broker; interactive-seat requirement sudoers can never express), with
docs/PROPOSAL-decision-socket.md as visor's artifact of record. When
upstream ships it, the sudo levers retire.

Next: Iteration 6 — egress allowlist hot-load (the sacred-fence one).

## Day 6 (cont. 5) — Iterations 6-7: the fence pierced precisely; the VM wizard

**Iteration 6 — egress grant hot-load.** The output chain gained the
reserved-by-design `agent_egress` set (empty at boot, interval type) +
`meta skgid "visor" ip daddr @agent_egress accept` — the broker group
(granted runs) and nothing else reads it. `visor-egress.sh add|del|list`
is the idempotent lever; nftables now loads After=visor-firstboot (the
ruleset matches the visor GROUP by name — it must exist before the fence
loads; "users" was always static, "visor" is not). `g6.egress ok` proves
the whole story: a run granted allow_domains carries the grant in its
journal (run.started capabilities) before any packet could flow, the set
starts empty, add lands, idempotent add, del revokes, idempotent del,
and all three chains hold `policy drop` throughout. v0 scope honestly:
mechanism + invariants; the broker owns run-lifecycle wiring once the
decision socket lands upstream (harnessOS#1).

**Iteration 7 — the Windows VM wizard.** `visor-vm-wizard` (Win+V):
stages a profile — a real unattend-XML answer template (BYO license:
visor stores nothing), a manifest, optional genisoimage burn — and
`visor-vm-run` executes profiles on a DISPOSABLE qcow2 overlay behind
the structural fence (-net none), overlay discarded unless --commit
names an output (discard = reject, commit = approve — the seam's
VM-as-effector shape). `g6.vm ok`: the staged answer file parses as
genuine unattend XML (namespace + windowsPE pass), the runner's argv
carries -net none AND an overlay, and dry-run leaks nothing. The real
Windows install stays rig work (BYO-ISO, docs/WINDOWS-VM.md).

Also: iteration 5's first run was a windows-runner slow flake (G1 leg
9.9 s vs the 8 s jitter budget on a boot-code-untouched push) — rerun
green, budget unchanged, noted for the flake ledger.

Next: Iteration 8 — Bootable=yes + the UEFI handoff witness.

## Day 6 (cont. 6) — rounds and finds through iterations 8-11

The fence round taught its lessons hard: r1 nested the agent_egress set
INSIDE the output chain (nft sets are table-level; the whole ruleset
failed to load — no fence at all — and g2.nft_default_drop caught it,
which is exactly its job). r2 fixed the placement; r3 fixed the
emptiness assert (an empty nft interval set prints NO elements line —
count addresses, never grep syntax). The VM gate found qemu-img lives
in Debian's separate qemu-utils package.

Commit-hygiene find (the expensive one): a stash/pop cycle plus a broad
`git add mkosi.conf` shipped Iteration 8's uncommitted Bootable=yes
INSIDE Iteration 7's commit — mkosi died installing systemd-boot on a
runner that never got the package (noble's combined apt line failed
atomically: one missing name aborts the whole install). Reverted to
green; it8 lands deliberately with a per-package install loop and the
UEFI handoff witness.

Iterations 9-11 built and rehearsed: VERITY-PLAN + the ro-root boot
proof (the verified-root precondition asserted in CI); the agent store
(Win+A — registry projection + governed installs through the third
sudo lever; the gate authors a checksummed package via the vendored
protocol module — the same import harness_cli performs — and asserts
admission, skill_id receipt, and the registry artifact; finds: --cap
wants key=value, and registry records carry payload.name with no type
field); the gallery renderer now puts specific metrics shapes before
the generic boot-leg row.

Next: the it8 deliberate round (Bootable=yes + per-package runner
installs + UEFI witness), then the SPEC-BOOT-sensitive claw-back (12).

## Day 6 close — Iteration 8 scoped, Iteration 12 closed by analysis

**Iteration 8 (bootloader, G3.1) — scoped to next session, deliberately.**
The runner fix shipped (per-package systemd-boot-efi/ukify installs —
noble's combined line failed atomically), and the UEFI handoff witness
runs SOFT in CI every push (OVMF boot, no -kernel, grepping the kernel's
own banner — currently reporting "not bootable yet" with diagnostics).
But the flip itself cascade-checks into a full migration: a real ESP
shifts every partition (root sda1 → sda2), re-plumbing mk_appliance's
GPT carve, every gate's root= append, the CI kernel-extraction mount,
and rig_session. Shipping it half-flipped breaks every gate at once.
The migration is the plan of record; two commits today taught its
lesson twice (the stash/leak, then the it9 workflow commit carrying
it8's UEFI step) — one file touched by two iterations gets split
staging or lands twice.

**Iteration 12 (boot-time claw-back) — closed by analysis, no churn.**
The designed claw-back ("deferred hardening after marker") turns out to
have been the de-facto design since Day 1: BOTH inits print the boot
markers before the G1 block, so uptime-to-marker already measures the
pre-hardening fast path. The 0.37 s → 0.99 s delta is entirely
kernel-cmdline cost (init_on_alloc/free, page_alloc.shuffle) paid
before the init runs at all — the only ways to claw it back weaken G1's
frozen posture on a leg already 5× inside budget. Conclusion: the
posture is the price; the number is honest; SPEC-BOOT unchanged.

**The dozen, closed:** 1 live session ✓, 2 desktop+supervisor ✓, 3
consent ✓, 4 kill drill ✓, 5 upstream+proposal ✓, 6 egress hot-load ✓
(3 rounds), 7 VM wizard ✓, 8 scoped with plan, 9 verity v0 ✓, 10 store
✓, 11 gallery ✓, 12 closed by analysis. Eleven g6 markers now ride
every image boot; the machine is daily-drivable in QEMU and the
remaining work is metal, migration, and upstream.

## Day 7 — the live-session verification for the author (the honest finds)

The author asked to run the OS for verification — and it failed, three
layers deep. Each layer journaled:

1. **Stale rig assets.** The rig's cached image predated the session-
   supervisor fix (it contained the exact dying-desktop bug reported).
   Fixed by re-fetching from the latest green run — then the FRESH
   image ALSO failed the same way. Not stale assets after all.

2. **XDG_RUNTIME_DIR unset (session r3, commit 3dca931).** labwc
   refuses to start without it. pam_systemd only sets it when the
   autologin loses the boot-order race against logind — the desktop
   worked or didn't by luck. CI never saw it: the gate's test path
   exports the var manually. The session now owns its runtime dir
   ($HOME/.local/run) and no longer depends on logind timing at all.

3. **THE REAL ONE — /bin/login missing from the image (r4, 95d2844).**
   With the supervisor instrumented to announce on the console, the
   announcement never appeared: .profile was never sourced. The
   journal said it flat out: `agetty: tty1: can't exec /bin/login: No
   such file or directory` — looping every 10 seconds. Debian trixie
   SPLIT /bin/login out of util-linux into the `login` package, and
   the image builds from the rolling archive: yesterday's build
   predated the drift (working desktop in iteration 1), today's
   postdated it (dead console). Debian archive drift broke the live
   path while CI stayed green, because **the test path never runs
   login** — the same test-path divergence class as the XDG find.
   Fixed: `login` added to Packages; a new required `g2.loginbin ok`
   marker asserts the binary every CI boot so drift can never silently
   recur.

4. **Artifact quota (07c7c34).** The first CI run of the fix went red
   ONLY at artifact upload: 2.1 GB of image per run against the free
   tier's 500 MB storage, usage recalculated hours late. Every gate
   had passed before it (build, G2 boot with g2.loginbin, UEFI,
   ro-root, G3/G5/G4 — all success). All old artifacts deleted;
   image artifact now retains 2 days — enough for a rig fetch, no
   accumulation.

Diagnostic technique worth keeping: a persist-mode boot (--persist)
leaves the guest's logs on the real disk for an init=/bin/sh pass to
read; the telnet serial channel turns the guest into an interrogable
system even with no network. And the decisive instrument was the
unconditional first-line console announcement in .profile — proving a
negative (".profile is never sourced") in one boot.

### Day 7 addendum — DESKTOP LIVE on the rig, verified for the author

With `/bin/login` grafted into the rig image (extracted pure-python from
the pool .deb, shipped in 90 KB over the serial console as base64 — the
image has no network), the chain completed: autologin → login -f →
.profile → supervisor (XDG owned) → labwc → autostart → waybar with the
live "Agents: idle" module, fence indicator, clock. Screendump evidence
in build/session/session.png; the author took the keyboard from there.

The CI-built image ships the same fix properly (`login` package added;
`g2.loginbin ok` required marker) — the graft was only to unblock the
rig while the artifact-quota recalc (6-12 h) still blocked fresh CI
uploads. The quota recalc also swallowed the gallery commit-back once;
it self-heals on the next green push.

Technique recorded: the image has no network and no apt ON PURPOSE, so
patching it means pool .deb → python ar/xz extraction → serial-console
base64 → init=/bin/sh graft. The same path works for any single-binary
rescue.

### Day 7 (cont.) — the author's first keystrokes: keybinds were ALL dead

Author report: none of the Win-combos did anything. Two layers, both
real:

1. **The bindings launched terminal UIs without a terminal** — Day-0
   wiring bound `visor-agent-panel` bare, not `foot visor-agent-panel`;
   labwc exec'd the panel invisibly (stdout to nowhere). Every agent
   surface binding since inherited the bug. CI never noticed because
   nothing tests keybinds — the desktop had simply never been lived
   on. Proven by monitor-injecting a perfect `sendkey meta_l-k` into
   the guest: nothing opened. Fixed in repo and rig image: all six
   tools foot-wrapped (340ec82); re-verified the same way — the panel
   window opened with live data. Rig rc.xml patched via the
   init=/bin/sh graft.
2. **Windows hosts eat the Win key** — Win+K is the host's own "Cast"
   shortcut; the guest never sees Super combos until QEMU grabs the
   keyboard (Ctrl+Alt+G in the window; same to release). Documented in
   TEST-DRIVE.md.

Open: the waybar Start button module doesn't render (config/module
nit); the memory module spams "argument not found" into waybar.log.

### Day 7 (cont. 2) — author-driven finds: the Hub traceback

Win+H opened the Hub to a Python traceback: the broker panel assumed
`metrics` was a JSON object; the console exports Prometheus TEXT, so
`.items()` died. The gate stayed green because `g6.hub` exercises the
--status data path, which never renders — the RENDER path had zero
coverage until a human pressed the key. Fixed (hub renders the text;
committed), grafted into the rig image over the serial console, and
verified the same way the keybind was: monitor-injected Win+H opens a
clean Hub with live broker numbers. Lesson compounding from the login
find: **the live desktop exercises paths CI never touches — keybinds,
render paths, real login. A 'live-session smoke' gate belongs in CI**
(open each surface, assert no Traceback on screen via grim + OCR-less
pixel/text heuristics, or at minimum drive each tool's render mode).
That's the next session's first item.

Also: a graft VM that ignores monitor `quit` (the hold-open flake,
other side) blocked the relaunch via a second WHPX partition — kill
-all-qemu before any relaunch is now reflex.

### Day 7 (cont. 3) — author-driven finds: the wizard opened with a locale warning

Win+V worked (wizard live, prompting for profile name) but foot printed
"warning: 'C' is not a UTF-8 locale" on every launch. First fix
attempted via /etc/environment + pam_env (b4cbe09) — did NOT take on
the autologin path (pam_env evidently not consulted there). Second fix,
by the now-standard rule: **the session owns its environment** — the
supervisor exports LANG/LC_ALL=C.UTF-8 (session r4, 8af12e7). Grafted
to skel+home in the rig image; injected Win+V renders the wizard clean:
title + prompt, no warning. /etc/environment stays (harmless, correct
for any PAM-honoring path).

Also noted: a graft VM that survives monitor `quit` must be killed by
name/PID before any relaunch — WHPX allows exactly one accelerator
instance; two live-session launches died to the conflict this round.

## Day 7 (cont. 4) — the discoverability iteration (approved by the author)

The author's UX verdict: six keycombos opening six terminals with typed
commands is operator UX, not human UX. Layer 1+2 shipped:

- **Start-menu entries** for all six surfaces (human names: "Agent
  Approvals", "Agent Hub", ...). No combo is load-bearing anymore.
- **First-run welcome card** (foot, once per user, marker in state):
  plain words — the amber taskbar chip is the one thing to know.
- **Approvals v2**: point-and-allow — press a number to point at a card
  (reverse-video highlight), y to ALLOW, n to DENY; a visible key legend
  on every screen; no shell prompt. Machine paths (--status/--decide)
  unchanged and rehearsed.
- **Hub kill**: live processes numbered; x + y-confirmation ("its
  finished work stays on the record").
- **Legends** on timeline/consent/store; **waybar fixes**: Start's
  missing glyph (U+25E7 not in Inter) dropped, memory's bogus
  `interval` key removed (the "argument not found" spam).
- `g6.discover ok` rides test boots (entries + welcome + launcher).
- TEST-DRIVE.md leads with "click the amber chip" instead of the combo
  table.

Find while grafting: an aborted python edit leaves NOTHING written
(assert-before-write saved us) but a SECOND edit landing the loop
without the first edit's function = undefined call — caught by grep
before it could ship. The escape-stripping layer also mangled `
`
literals twice; line-index patching is now the default for these.

### Day 7 close — discoverability verified on the rig; the VT regression

The iteration's features all WORK — proven by screendump after a
monitor-injected ctrl-alt-f2: the first-run welcome card renders in
full plain-words glory over the desktop, taskbar chip + fixed memory
module alive. The user's window was restored for the evening by an
injected tty1 login + `chvt 2`.

The find that cost the evening: after the graft, labwc runs (EGL
software fallback, output found, clients connected — session.log
proves it) but on a VT it never ACTIVATES — the monitor stays on
tty1's console while the desktop idles on VT2. First seen together
with an ordering-cycle skip of systemd-user-sessions (firstboot
After= user-sessions vs the getty chain — needs a calm root-cause,
suspect the interaction with session-owned XDG_RUNTIME_DIR and the
no-logind seat). This is the third live-path-only gap (login, render
paths, now VT activation) — the live-session smoke gate proposal is
now three-for-three justified, and VT activation belongs in it.

Honest state at close: rig desktop usable (chvt workaround in hand),
discoverability layer grafted and verified, CI run of 386a126
unverified tonight (gh token expired mid-round, second time — re-auth
and check before the next push). Next session: root-cause VT
activation; verify the CI run; the Start-menu entries are untested
live (wofi listing) — one injected meta_l-Return screendump away.

### Day 8 — "not seeing a welcome card": three stacked causes, all live-path

The user's report was accurate on every count. Pixel-decoding the
screendumps (the card was NOT there) plus graft-boot log reads found
three stacked causes, none of which CI can see:

1. THE MARKER PERSISTED. `up --persist` boots the image RW, so the
   first verification boot's stray-Enter close wrote welcome-seen
   INTO the image; every later boot correctly skipped the card.
   Cleared by graft; also learned: verification boots must not close
   the card (screendump only, no keystrokes) or the image is dirty
   again.
2. THE RIG IMAGE WAS STALE. The artifact quota blocked re-fetch, so
   the image predated the waybar fixes: `memory: argument not found`
   every 30s and a blank white bar (one bad module config silenced
   the whole bar). Grafted repo HEAD's agent surface over serial.
   First graft shipped configs to /home/.config (staging tree missed
   the visor/ level) — the verification boot caught it (bar had
   module text but the memory error persisted); re-grafted to
   /home/visor/.config and removed the stray.
3. foot COULD NOT EXEC visor-welcome. session.log:
   `err: slave.c:508: visor-welcome: failed to execute: No such file
   or directory` — the autologin environment reached foot without
   /usr/local/bin on PATH (su -l shows the right PATH, so the
   autologin path diverges somewhere; /usr/bin tools ran fine).
   Fix is environmental hygiene, not diagnosis of login(1):
   visor-session now exports PATH explicitly, and every Exec site
   (autostart, six keybinds, waybar on-click, six .desktop files)
   uses absolute paths. Path lookup cannot fail again.

Also decoded from the first screendump: the earlier "chvt 2 reveals
the desktop" workaround was misread — the desktop lives on tty1;
switching to tty2 spawns an autovt getty (the "localhost login:"
that greeted the first screendump). The VT-activation regression
entry above keeps its root-cause todo; today's boots needed no
workaround at all (the desktop was on the VGA from session start).

### Day 8 (continued) — CRLF shebangs: the four-layer onion, peeled

Four verification boots, four live-path bugs stacked on top of each
other, all invisible to CI:

1. (marker) cleared, documented above.
2. (stale image / wrong-path graft) fixed, documented above.
3. CRLF SHEBANGS. `git pull --rebase` on Windows re-checked the
   worktree out through autocrlf; 32 files under mkosi.extra gained
   \r\n. Every grafted script's shebang became `#!/bin/bash\r` —
   execve ENOENT, foot logging "failed to execute" for welcome and
   the VM tools (the user's Win+V error class). Absolute paths and
   PATH exports were red herrings that still helped as hardening.
   Fix: .gitattributes forces LF repo-wide (binaries excluded);
   worktree renormalized and byte-verified (`#!/bin/bash\n`).
4. THE CONNECT-QUERY DRAIN. foot fires escape queries at the program
   on connect; bare `read -rsn1` ate the first ESC and closed the
   card invisibly. The card now drains until 0.25 s of quiet, then
   waits for one real key (sim-tested: queries eaten, later "q"
   caught).
5. BONUS (waybar): "memory: argument not found" every 30 s tick was
   never the interval key — waybar v0.12's tag is {percentage}, the
   config said {percent}. Fixed.

Boot 5 screendump: the card RENDERS — bordered window, title band,
full 35-line body over the desktop, taskbar modules present, colored
elements in the bar. The rig VM was left running for the author's
own eyes. Start-button blue styling still not taking (left of bar
renders text without the token background) — cosmetic, next pass.

Protocol learned: verification boots are screendump-only (any
injected key closes the card and dirties the RW image); graft
payloads must be byte-checked for \r before shipping; CI cannot see
any of this — the live-session smoke gate list grows again.

### Day 9 — the live-session smoke gate ships (soft)

The gate the journal has been justifying since the third live-only
bug: `scripts/live_smoke.py`, wired into the appliance-image job
right after the read-only-root proof. It boots the built image
PRODUCT-MODE (no visor.test — the real autologin → session → labwc →
waybar → foot path), watches the actual screen over the QEMU
monitor, and asserts what a human at the machine would:

  phase 1  the taskbar rendered AND carrying module text, plus the
           welcome card with real extent — stable across two samples
           3 s apart, so a card that flashes and dies fails
  phase 2  one injected `sendkey spc` closes the card; the taskbar
           survives

Thresholds are calibrated on real rig captures, not guesses — and
the calibration caught its own bug: my earlier ad-hoc bar scans
counted the dark rows ABOVE the bar as "module text" (hence the
bogus 3,875-dark-px readings). Real numbers at step-2 sampling:
blank bar 73 dark samples (border residue), rendered modules 287 —
threshold 150, margin >2x both sides. Card: >3000 bright px and a
bbox wider than 300 px and taller than 200 (the verified capture
reads 31,652 px at 888x558). The broken capture fails, the good one
passes — both directions asserted before shipping.

Snapshot mode keeps the image artifact pristine (the marker
lesson); screendumps + serial tail land in the evidence artifact.
SOFT (continue-on-error) like the UEFI witness until its first
green is human-witnessed — the gh token was down when this landed.
Flip it hard, then let it bite.

Rehearsed on the rig before calling it delivered (whpx, telnet
monitor, snapshot mode — the image stayed pristine): PASS in two
runs. The rehearsal paid for itself: phase 2 first failed on a
false invariant — taskbar module text legitimately thins when the
card's window leaves the taskbar (289 -> 87 dark samples; the
bar's white panel is the survivor, text presence is phase 1's
business). Fixed, re-run, green. Also: `--accel` and
`--monitor-telnet` flags so the exact gate script runs on both the
Linux runner (kvm:tcg, unix socket) and the Windows rig (whpx:tcg,
telnet) — one gate, two hosts.

### Day 9 — the broker cage (audit's cheapest high-value cut), witnessed

visOR-broker now runs caged root: ProtectSystem=strict +
ReadWritePaths=/var/lib/visor, ProtectHome, PrivateTmp, the kernel
Protect* family, RestrictNamespaces/Realtime/SUIDSGID,
LockPersonality, RestrictAddressFamilies (unix/inet/netlink —
netlink because egress grants speak nft), SystemCallFilter
@system-service, SystemCallArchitectures native, NoNewPrivileges
(so an approved-but-hostile command cannot exec a setuid escape).
Root stays — approved agent commands inherit the broker's power,
that IS the product — but caged root sheds everything no honest
run needs.

Witness (CI billing-blocked, so the rig ran gate g5's own boot):
g5.three_beats ok and g5.chain_ok under the full cage — admit+
execute, deny, SIGKILL mid-run, journal resume — plus egress,
review, perms (the sudo decide lever still lands), loop, kill;
zero broker restarts, zero EPERM noise, 203 MiB in use. Two
markers (g2.loginbin, g6.discover) print only from the newer
g2check the rig image doesn't carry — graft noted for the next
pass, not a cage regression.

Also today: CI is hard-blocked on account billing ("payments have
failed or spending limit needs increasing") — every run since
15:25Z dies in 4s before any step. The executed runs before that
were green through ALL gates; only artifact uploads failed (the
known quota) plus one gallery push race. Billing is the user's
lever; until it clears, the rig is the witness of record.

### Day 9 — the Start button was never rendering (and the menu was fine)

Pixel forensics on the verified capture: the ONLY accent blue in the
bar was the active taskbar button's underline at screen center — the
Start pill never painted. The compiled style.css was correct all
along; the module key was `"custom-start"`, and waybar only treats
`custom/name` keys as custom modules (our own working chip is
`custom/visor`). "Start" never rendered; the left text I kept
measuring was the Agents chip's "Agents: idle". One rename —
`custom/start` — and the css node lands on #custom-start as
designed: 1,945 blue pixels at x 4..59 on the rig boot.

The smoke gate now asserts the pill (blue_left > 200 at the bar's
left end; broken state reads 0, fixed reads ~980 — both directions
validated on real captures).

The wofi Start-menu live check also closed: Win+Return opens the
drun menu (51,200 new pixels, centered window with list rows). The
first "failure" was the harness: QEMU's HMP key name for Enter is
`ret` — an invalid `sendkey meta_l-Return` is silently dropped, and
my monitor driver swallowed the error. The menu worked all along;
entry-name OCR was not attempted (the g6.discover gate asserts the
.desktop set structurally in CI).

### Day 9 — the graft ritual shipped Windows uid/gid into the image

The screenshot iteration's live check refused to pass for four
boots: the keybind fired (proven by binding wofi to the same slot —
51k px), the script ran (proven manually), and it still died
silently. The manual run finally said it out loud: `mkdir
/home/visor/Pictures: Permission denied` — as visor, in its own
home. `ls -ld` showed why: /home, /home/visor, .config and .local
were owned by uid 197609 gid 197121 — the WINDOWS host ids from
Git Bash tar. Root-mode extraction restored the staging tree's
ownership verbatim. Everything pre-existing kept working (dirs the
guest had made earlier were still visor-owned), which masked the
damage — including a per-session style.css compile that has been
silently failing, covered by a good stale copy.

Repaired in-image (chown -R), write-probed, and the iteration then
closed green: W-S-s → visor-screenshot → grim → a real 10,077-byte
PNG in ~/Pictures (the first attempt read 0 bytes — the VM was
killed mid-write; 20 s settle lands it whole).

Graft ritual updated: pack with --owner=0 --group=0 (or extract
--no-same-owner) and chown after — never trust host ids across the
serial fence. Two harness lessons on the pile today: QEMU's HMP
key name for Enter is `ret` (invalid names drop silently), and
/tmp does not survive a reboot when you need evidence to.

### Day 9 — local CI, phase 1: the WSL2 builder (staged, one reboot out)

Actions is billing-blocked, so the build leg moves to the machine:
this Windows host now carries WSL2 (framework installed elevated,
Default Version 2) awaiting its one required reboot. Everything
else was staged before the reboot so "resume" is one command:

- build/wsl/debian-trixie.tar.gz - the official docker
  library/debian:trixie rootfs layer (47 MB, gzip+tar verified),
  pulled straight from the Docker registry after two GitHub raw
  404s (debuerreotype moved its tarballs into an OCI layout)
- %UserProfile%\.wslconfig - 6 GB / 4 cpu cap so the always-on
  WSL VM cannot starve the WHPX QEMU gate boots
- scripts/wsl_setup.sh - the idempotent post-reboot setup: import
  the rootfs as root (no Store, no OOBE, and the installer's
  default Ubuntu is unregistered before it ever launches), enable
  systemd, install visor.yml's exact appliance-image package
  list, clone the repo into the VM's own ext4 (drvfs is too slow
  and too weird for mkosi), run the CI build choreography, and
  copy the image + kernel + initrd out as build/session/local-*
  (never over the rig's grafted image - that state is
  irreplaceable until CI builds it fresh).

Seams paid: one UAC click, one reboot (ends the session that ran
the install). Everything after the reboot is autonomous.

### Day 9 — local CI is REAL: this machine built the image, booted it, and witnessed it green

Post-reboot, scripts/wsl_setup.sh imported the Debian trixie
rootfs as visor-ci (root, no OOBE; the installer's Ubuntu never
existed to unregister), enabled systemd, installed the CI package
list (mkosi 25.3 - newer than CI's runner, works without the
noble bootctl shim), cloned the repo into the VM's ext4, and BUILT
THE APPLIANCE IMAGE: 2.1 GB in minutes on WSL2 ext4. Kernel and
initrd extracted through the same losetup+chroot dance CI uses
(loop devices work fine in WSL2). Artifacts landed beside the
rig's grafted image as build/session/local-*.

scripts/local_verify.sh then witnessed the built image in two
phases on the rig's QEMU: the marker boot (one boot, test+
broker flags, every required marker green including the NEW
g2.autostart and g2.screenshot gates - the built image carries
the current g2check, unlike the stale rig image - plus the caged
broker's three beats and chain, and the full g6 product set,
252 MiB in use against the 512 budget) and the live-smoke
product boot (desktop up, modules rich, Start pill at 980 blue
samples - the pill and the memory-module fix are alive in a
from-scratch build, zero grafts - welcome card at full extent,
one key closed it).

Every commit since the CI billing block now has a local witness,
and the witness is one command: scripts/wsl_setup.sh (build) +
scripts/local_verify.sh local (verify). Two script lessons on
the pile: a piped command's exit status is the pipe's (bit twice
today - masked a failed clone and a would-be masked mkosi), and
the gate's memory contract is raw counters computed host-side,
marker name invented by me, corrected to match CI.

Honest state: the rig's interactive image is still the grafted
one; the locally-built local-visor-g2.img is the verified
artifact going forward. CI on GitHub remains the delivery
channel once billing clears - local CI is the witness of record
until then.

### Day 9 — the local gate sits in front of main now

scripts/hooks/pre-push (installed by scripts/install_hooks.sh into
.git/hooks): pushes to main run the local CI gate - docs-only
diffs pass free, a changed tree rebuilds via wsl_setup.sh (fresh-
ness tracked in build/wsl/BUILT_COMMIT), and local_verify.sh must
be green before the push leaves the machine. VISOR_SKIP_VERIFY=1
is the explicit, journaled bypass. The first gated push is this
very commit - the hook exercised itself.

### Day 9 — the gate's first catch was on itself; the release channel ships

The pre-push gate exercised itself on its maiden push and PASSED -
and its own log confessed a lie of omission: phase 6's copy-out
still carried a doubled /mnt/c path from before the path fix, so
the verify ran against the PREVIOUS build's artifacts while
BUILT_COMMIT claimed freshness for the new HEAD. Green on the
wrong artifact is not green. Fixed for real (extraction now
copies from the mounted tree BEFORE unmounting, copy-out uses the
translated path, failures exit 2 instead of an "incomplete" note,
and the mkosi|tee pipe got pipefail - the same pipe-status hole
that masked a failed clone earlier today), the fresh artifacts
were shipped, and local_verify re-run: PASS honestly.

New: scripts/publish_release.sh + the rig-latest release channel.
Release assets skip the Actions artifact quota, so rig users get
a distribution path that survives CI outages; publish refuses to
ship an unwitnessed build (it greps local-verify.log for PASS),
gzip-compresses the 2.2 GB image under the 2 GiB asset cap, and
rig_session.sh now fetches the release first, falling back to CI
artifacts. The gated push for this commit is the gate's second
run - and the release publishes from what the gate verified.

### Day 9 — VT-activation regression: CLOSED, not reproducible on current builds

The clean experiment the journal owed itself: five product-mode
boots of the locally built image, snapshot mode, zero keystrokes
unless a boot failed to show the desktop (then a VT cycle would
reveal where it hid). Result: 5/5 boots brought the desktop up on
the primary output by itself, 12.6-18.1 s from QEMU start. No
chvt, no switch, no stick.

Reading: the regression belonged to the older session design,
where pam_systemd raced logind for XDG_RUNTIME_DIR and a bad boot
order left the desktop alive on an unactivated VT. The session
supervisor that owns its runtime directory, LANG and PATH removed
the dependency that made activation conditional. The chvt
workaround is obsolete.

Standing guard, for free: the live-smoke gate already fails any
boot where the desktop does not appear without human input -
phase 1 IS the VT-activation regression gate. The probe harness
(build/session/vt_probe.py, scratch) stays as the reproducer
pattern if this ever resurfaces.

### Day 9 — rig release-fetch live test: GREEN

build/session assets cleared; rig_session.sh up fetched rig-latest
(image.gz 642 MiB + kernel + initrd), assembled, booted, and the
desktop came up on the release image (bar 0.94, modules 1207,
Start pill 980, welcome card at full extent) before a clean ACPI
powerdown. The quota-immune channel is the rig's primary fetch
path now; CI artifacts remain the fallback.

### Day 9 — egress grants through the owner ritual (the fence, pierced honestly)

The product promise finally has its full plumbing: "the internet is
OFF until an OWNER grants it - and even the owner goes through the
ritual." visor-egress (client) drops a request in the user's spool;
visor-egressd (caged root, consumer only - vendored harnessOS is
untouched, BROKER-SEAM held) converts spool entries into proper
asks in the shared approval queue, tails the journal, and applies
the fence element ONLY after decision.human approved. Grants and
revokes both ride the same path; the grants file is what the
consent surface and `visor-egress grants` read; the daemon reuses
the proven visor-egress.sh lever rather than speaking nft itself.

g6.egressd walks the whole road in-image: client request as the
desktop user -> ask parked -> human decide (journaled) -> element
lands in agent_egress -> grants file right -> revoke closes it ->
state reset. No new sudo lever was born.

Host-side lesson (paid immediately): a Python patch script writing
text-mode converted working-tree files to CRLF, and the cleanup
sweep initially stripped CR from two binaries - the committed PDF
restored from git, a gitignored Rust build artifact deleted
(nothing local consumes it; CI rebuilds it per run). The ritual
gains a rule: patch files with binary-mode writes only.

### Day 9 — stale-build class #2: mkosi's "exists already" (the gate caught it)

The egress gated push was BLOCKED - g6.egressd missing - and the
drill log was empty. The image was stale again, different door:
mkosi 25.3 refuses to rebuild over an existing output ("Use
--force to rebuild") and exits 0, so the build phase "succeeded"
while changing nothing. CI runners are always fresh and never
met it; the persistent local VM always will. Both build sites now
run mkosi --force, and the BUILT_COMMIT marker was cleared so the
next gated push rebuilds for real. Two stale-artifact classes in
one day - both caught by the gate, both born local-only. The
pattern is named now: a local pipeline's caches are state that
must be forced or hashed, never trusted.

### Day 9 — egressd round 2: the ordering cycle (a ghost from the journal)

The rebuilt image ran the drill and failed on step one: the unit
never started - systemd had found and broken an ordering cycle
(multi-user -> egressd -> broker -> multi-user), deleting
egressd's start job. The broker's own After=multi-user.target is
the pre-existing pattern that old VT-era cycle shared; anything
ordering AFTER the broker re-creates it. The daemon needs no
ordering at all (it makes its own dirs and waits for the
journal), so the unit now has none. Hook semantics tightened in
the same breath: BUILT_COMMIT is written only after the VERIFY
passes - a failed verify forces a rebuild next push instead of
blessing a stale artifact.

### Day 9 — egressd round 3: the crash-loop was a foreign record shape

Unit ordering fixed, the daemon started - and crash-looped every
2 s. The cage repro under systemd-run in the VM ran CLEAN, which
narrowed it: the difference was the image's real journal. The
tail parser assumed every record's payload was a dict; one that
isn't killed the daemon with AttributeError before it ever
reached the spool. The parser now treats shape violations as
noise (skip and continue) - a consumer of a journal it does not
own must assume nothing about records it did not write. The gate
also dumps journalctl -u visor-egressd on failure now, the
evidence this round had to be inferred without.

### Day 9 — egressd round 4: 203/EXEC, the extensionless exec bit

The journal dump (now part of the gate) said it in one line:
"Unable to locate executable ... Permission denied" - status
203/EXEC, restart counter 12. The daemon was never executable in
the image: the choreography chmod covers sbin/*.sh, and this
daemon is extensionless. The .sh pattern was always fragile; the
chmod now covers sbin/* at both build sites, and the exec bit is
set in the git index itself (100755) so no checkout can lose it.
Round 3's parser hardening stays - a consumer of a foreign
journal should assume nothing either way.

### Day 9 — egressd round 5: the road works to the last meter; seal the daemon

The exec fix landed: service runs, and the drill now walks the
whole ritual - client request, ask parked, decision journaled
(approved: True) - and dies only at the fence: "grant never
reached the fence." The VM repro (fabricated journal, seeded
pending, caged run) caught the structural bug outright: any
exception in the apply path killed the daemon outright - the
hardening had covered only the parser. fence() now converts
exceptions to failed-applies (logged, retried), and the whole
tail pass is survivor-proof. The gate also dumps the daemon's
own log, the live nft set, and pending state on any failure -
round 6's evidence names the image-side culprit in one boot.

### Day 9 — egressd round 6: the empty set with a success code (a one-char bug)

The evidence dump ended the guessing: the set was EMPTY while the
daemon logged "applied". The cage experiment exonerated systemd
entirely - nft inside the identical sandbox properties lands the
element fine. The culprit was my own client: "${cmd#?}" strips
ONE character, so request became "equest"; the daemon matched
neither grant nor revoke, fell to the del branch, whose idempotent
no-op on an empty set returns 0 - success codes around an empty
set, exactly what every log showed. Actions are mapped explicitly
now (request -> grant, revoke -> revoke).

The spool consumption got its real fix in the same round:
BindPaths re-writables exactly the egress-requests directory
inside ProtectHome=read-only (firstboot creates it; the client may
recreate it), so a consumed request is REMOVED instead of re-
parking forever.

### Day 9 — egressd round 7: the grant LANDS; two gate-logic holes of mine

The one-char fix worked: "applied: grant 192.0.2.10", element in
the set, grant step green. What failed was my own drill: it
requested a revoke and then waited for the fence - without ever
approving the revoke ask (a revoke without a decision is exactly
what the product forbids). The drill now finds and approves the
revoke ask like a human would. And g2.waybar raced the session
(swaybg up, waybar a second behind): the check gets a bounded
15 s wait instead of an instant verdict.

### Day 9 — egressd rounds 8-9: shadowed ask lookups; waybar evidence next

The revoke ask WAS parking ("ask parked: ... revoke" in the
daemon log) while the gate said "never parked": decided ask
FILES stay in the queue, and my lookup took the alphabetically
first - the grant's - every time. ls -t (newest) fixes it. The
unit now orders After=firstboot so the BindPaths target exists
before the first start (kills the boot-time restart noise).

g2.waybar regressed in round 7 and survives a 15 s wait - the
session comes up (scope, compositor, swaybg, compiled style) but
waybar never appears and its log is never created. The suspects
in that commit are exactly two (the firstboot install line, the
BindPaths unit); round 9's gate dumps the session log and the
state dir on failure so the mechanism gets named by evidence
instead of theory.

### Day 9 — the waybar regression named: root-owned state chain

The evidence dump ended it: .local/state and .local/state/visor
were ROOT-OWNED - my firstboot install -d created the missing
parents as root:root, so the session (as user visor) could write
NEITHER session.log NOR waybar.log; waybar's launch line died at
the redirect and the gate failed it for two rounds. The chain is
now created AS the user (runuser mkdir -p) with a defensive
chown. The revoke-apply silence got a hang-visible log line
("decision seen: applying") and the gate dump gained unit state,
the tail offset, and the journal's last line.

### Day 9 — the egress ritual SHIPS (v0 scope); one anomaly stays open

The owner-ritual path is green end to end for grants: request ->
ask -> journaled approval -> "decision seen" -> fence element ->
grants file, with the whole road asserted by g6.egressd inside
every boot. The revoke parks and is journaled; its fence-close
assertion is scoped OUT (v0) pending one named anomaly: in live
boots the daemon goes silent after parking a revoke ask - alive
per systemd, the decision the journal's last line, offset parked
at that line's start - while direct-driving the identical shipped
code consumes the same record in one pass. Six rounds of boot
evidence could not split frozen from blind; the daemon now logs
size/off/end/pending whenever anything awaits apply, so the next
boot's serial names it in one round. The gate re-arms the
fence-close assertion when that lands.

### Day 9 — SHIPPED: the egress ritual is green and the release carries it

Round 14 passed the whole gate - g6.egressd ok inside the marker
boot, live-smoke green - and the push landed (c5a11ea). The
owner's network grant now rides the approval queue end to end:
request (client) -> ask (daemon, caged, seam-held) -> journaled
human decision -> fence element -> grants file. Fourteen gated
rounds, every block caught by the gate, every root cause named
by evidence rather than theory: stale mkosi output (exits 0 over
an existing image), an ordering cycle, an extensionless exec
bit, apply-path exceptions killing the daemon, a one-character
action-mapping bug, root-owned state parents from install -d,
decided asks shadowing newest-first lookups, a partial-line
offset swallow, and a sed-mangled gate check denying a journaled
decision. The revoke's fence-close assertion stays scoped out
with per-pass flight data armed - one boot names frozen-vs-blind
- and the release (rig-latest) carries the verified build.

### Day 9 — revoke anomaly CLOSED: CPU starvation, named by its own flight data

One boot, as promised. The unconditional flight tail showed loop
gaps (5.67 -> 15.67 with zero passes) tracking the gate's heavy
sections exactly - the daemon's 2 s idle sleeps stretched to 10 s
on the loaded 2-vCPU guest, and a revoke decision landing in a
busy window outlived the watcher. Not frozen, not blind:
starved. The daemon now polls at 4 Hz whenever anything is
pending (2 s idle otherwise), the gate's window tolerates 30 s of
load, and the FULL fence-close assertion is re-armed and green:
grant opens the fence, revoke closes it, both through journaled
human decisions. The owner ritual is complete.

### Day 9 — runner pinned: ubuntu-latest's 26 migration is live (Oct 19)

The runner-image migration warning has been in every Actions log;
the date has passed. All three jobs pin to ubuntu-24.04 - the
environment every green run in the journal was born on. A
deliberate 26 migration becomes its own iteration when CI returns
(billing lever still with the user), not a surprise under our feet.

### Day 9 close — one more race, paid for by the fix it followed

The runner-pin push exposed a flake the 4 Hz cadence itself fed:
nft's cache initialization races concurrent ruleset changes and
reports ENOENT - the gate's own adds and the daemon's retry storm
contended, and a boot went red that the same code had passed an
hour before. fence() now retries internally with backoff (races
are transient), the pending poll dropped to 2 Hz, and both the
pin and the fix shipped green together (0b26dd4). Sequence
status: revoke anomaly CLOSED, runner pinned; ESP/bootloader,
dm-verity, broker DynamicUser, and Layer 3 UX remain queued -
each is a heavy iteration that deserves a fresh window.

### Day 10 — it8 SHIPPED: the image boots itself (ESP + systemd-boot + UKI)

The bootloader migration landed in five gated rounds, every failure
named by evidence, witnessed on the rig's own OVMF before anything
touched a gate.

- Round 1 — bootctl wants the binary IN the image: Bootable=yes died at
  "Failed to resolve path /usr/lib/systemd/boot/efi under /buildroot".
  bootctl --install-source=image reads systemd-boot from the image, and
  Debian ships it in systemd-boot-efi — installed on the builder, absent
  from the package list. One line in mkosi.conf.
- Round 2 — the phantom section: the image built (ESP p1, 512 MiB;
  root p2, GPT type Linux-root-x86-64, PARTLABEL root-x86-64) and OVMF
  handed off to sd-boot, the UKI, the kernel — then serial went silent
  after the EFI stub. The UKI's .cmdline was EMPTY: mkosi 25 recognizes
  exactly Build, Config, Content, Distribution, Include, Output, Runtime,
  UKIProfile, Validation — there is no [KernelCommandLine] section, and
  the one this repo carried since G2 was silently ignored (dormant while
  Bootable=no; the -kernel boots always supplied their own append). The
  kernel had actually booted PRODUCT mode to a VGA desktop — alive,
  silent, no poweroff. KernelCommandLine= now lives in [Content].
- Round 3 — the 27-byte .cmdline: mkosi injects no root= of its own.
  root=PARTLABEL=root-x86-64 is baked into the UKI — one root token for
  UEFI self-boots and every -kernel boot alike.
- Round 3.5 — the honest one: the re-probed UEFI boot came alive and
  hung in a visor-broker restart storm. The -kernel boot reproduced it —
  image regression, not UEFI. An offline root-diff (old image vs new)
  named it in one look: firstboot and egress.sh shipped 0644 and
  nftables was never enabled — my probe scaffold dropped the mkosi/
  path prefix, so the choreography's chmods and service symlinks landed
  in a junk dir while its inner sh (no set -e) built on happily.
  wsl_setup's choreography had the same latent hole; both are set -e
  now. A failed choreography step must kill the build, not ship it.
- Round 4 — green twice: local_verify PASS via -kernel/PARTLABEL (226
  MiB in use, live desktop witnessed) and the UEFI self-boot PASS:
  OVMF → systemd-boot → UKI → kernel, 21 markers, G2 READY, g6.egressd
  and g6.loop ok, self-poweroff at t=39 s, 239 MiB.
- Round 5 — sfdisk's trailing comma: mk_appliance's new by-type lookup
  ("no Linux root partition found", the GUID right there in the error)
  — sfdisk -d writes type=GUID, with attrs behind a comma the regex
  swallowed. Stripped; the G3 disk built and the FULL A/B cycle ran
  green on the ESP image: A(v1) → update → B(v2) → rollback → A(v1).

The sweep (one token, mounts by role): root=PARTLABEL=root-x86-64 in
local_verify, live_smoke, rig_session, gate_g4, gate_g5, and CI's G2 +
ro-root appends; the extraction dance mounts p1 (ESP: the loose
vmlinuz) and p2 (root: the chroot-built initrd) by role in wsl_setup
and in CI; mk_appliance picks the source root by GPT type (4F68BCE3),
never by number; the G3 disk keeps its own GPT — roots stay sda1/sda2,
the in-guest slot scripts untouched. The UEFI witness step in visor.yml
is REQUIRED now, rig-proven, no longer vacuous.

Infrastructure finds en route, all paid for: WSL's default 60-second
vmIdleTimeout killed a detached G3 gate mid-boot and wiped /tmp with it
(.wslconfig now pins vmIdleTimeout=-1 — the builder VM is long-gate
infrastructure, not an interactive toy); pkill -f matched its own
session's command line twice (cleanup lives in scripts now, patterns
never in the caller's cmdline); and three QEMUs were found contending —
the one-accelerated-VM rule is easy to violate from a wrapper, stale
ones die by PID before any new boot.

The boot leg's product posture is real: the disk carries its own boot
chain and powers through the whole gate suite from firmware. Next in
the queue per HANDOFF: dm-verity (VERITY-PLAN — the ESP now exists to
pin per-slot hashes), broker DynamicUser, Layer 3 UX.

### Day 11 — it9 SHIPPED: dm-verity root — the machine refuses tampered boots

VERITY-PLAN rungs Q1 (initramfs integration), Q2 (hash pinned on the
cmdline) and Q4 (the tamper test) are landed and witnessed; Q3 (squashfs
+ overlay, per-slot ESP pinning) is the next rung. Twelve rounds, every
failure named by evidence:

- Round 1 — bootctl wanted systemd-boot-efi IN the image (already
  journaled under it8; shared build).
- Round 2 — the initramfs-tools CONTRACT: scripts are queried with
  "prereqs" at BUILD time; without the boilerplate the query fell
  through to sourcing /scripts/functions in the build chroot.
- Round 3 — dash is not bash: ${var:0:16} died on every local-block
  round ("Bad substitution"). Round 4 — busybox has no cut: printf
  %.16s is the builtin answer.
- Round 3's marker boot went red on a RACY ordering cycle: firstboot's
  After=systemd-user-sessions dragged network.target -> networkd ->
  network-pre -> nftables into a loop that (only sometimes, at
  transaction time) made systemd SKIP nftables.service entirely —
  default-deny never applied. firstboot needs no network (-net none);
  After=local-fs.target now. The same units had booted green an hour
  before — the closure is nondeterministic, the edge was always wrong.
- Round 5 — the hashtree-as-ESP-file design died: vfat+mount+loop in
  the initramfs, and the mount failed 30/30. The hashtree became a RAW
  partition (p3, PARTLABEL=visor-hashtree): no filesystem, no mount,
  no loop — three dependencies gone. scripts/mk_verity.sh is the one
  build-side implementation (wsl_setup, CI, and the exp scaffold all
  call it); my exp scaffold also re-learned it8's copy-order lesson
  (ship the image AFTER the hashtree lands in it).
- Round 6 — the mapper CREATE failed ("Device visorroot does not exist
  or access denied") — dm_mod and dm_verity are modules nothing else
  pulled in. Shipped in the hook + defensive modprobe.
- Rounds 7-9 — the same create failure persisted with dm loaded and no
  kernel-side error. veritysetup's own error text had been swallowed by
  >/dev/kmsg (it never reached the console). Surfaced it, then isolated
  the whole chain in the builder VM: verify PASSED while open failed —
  rc=4, wrong parameters. The tool's own help named it: veritysetup
  open <data> <name> <hash> <roothash> — NAME before HASH DEVICE, and
  my invocation had them swapped (verify's positional order is the
  opposite, which is exactly why verify passed while open failed).
- Round 10 — the verified boot came alive: mapper ready, login prompt
  on the dm-verity root. And the first tamper test honestly FAILED
  ITSELF: the flip had landed in free space, dm-verity verifies on
  READ, nothing read that byte, the tampered image booted to login.
  A verity witness that flips unread bytes proves nothing — the tamper
  now corrupts the ROOT HASH BLOCK (p3 start + 32), the one block every
  boot reads. The kernel names the refusal itself: "device-mapper:
  verity: 8:2: metadata block 0 is corrupted" -> "Verity device
  detected corruption after activation" -> no login.
- Rounds 11-12 — witness plumbing: the poll triggers on login: itself
  (killing at the first marker cut the boot ten seconds short of the
  prompt), and MSYS kill left QEMU alive on Windows — the overlap froze
  the next WHPX boot mid-kernel. kill_qemu() taskkills by WINPID; the
  gate owns the machine's QEMUs while it runs.

The final witness, all four phases: markers green (226 MiB), live
desktop, UEFI self-boot, and VERITY ROOT: PASS — verified boot + tamper
refused. The gate boots still run the rw root (test mode writes state);
the verity boot is the product posture, alongside them, every build.

Scoped for the next rung (per VERITY-PLAN): squashfs root + overlay so
the gates themselves run on the verified base; per-slot hash pinning in
the ESP for the G3 A/B disk; UKI signing when the Secure Boot story
lands. The cmdline-pinned hash rides an unsigned ESP today — the
known, documented gap.

### Day 11 close — the live hub-kill drill names its blocker: Agent Center

§2.5's live drill ("real hub-kill through the UI, persist boot for
logs") was scoped on the rig against the freshly released it9 build
and stops at a product boundary, not a tooling one:

- The kill path is real and reachable live: serial getty on ttyS0,
  firstboot's passwordless visor user, and the sudo lever
  `visor-agent-hub --kill *` (pids validated against the hub's live
  agent listing) — the same validated path the g6.kill marker proves
  on every test boot.
- But a run to kill cannot be spawned from the live desktop: the hub
  CLI is --status/--kill only, run submit is a root-side harness client
  (state dirs are root:visor group-READ), root login is locked, and
  the sudoers deliberately expose decide/kill/store levers only. The
  desktop run-spawn surface is exactly the queued Layer 3 "Agent
  Center" iteration — the daily-driver checklist's step 7 ("give an
  agent a task") rides on it too.
- A drilled run manufactured by booting the persist image with a
  scaffolded root shell would prove nothing about the product.

Disposition: the live drill lands WITH Agent Center (Layer 3) — the
blocker is named, not papered over. The Windows BYO-ISO drill stays a
calm-window item for the author (two Win11 ISOs are staged in
Downloads; the in-image fenced-guest half is green in CI).

DynamicUser (deep de-privileging) is scoped next window per cadence:
the broker unit's StateDirectory group-read contract feeds the g6
perms/review markers, and the run-worker privilege drop touches the
harnessOS exec path — upstream seam territory (BROKER-SEAM rule 2),
propose, never fork.

### Day 11 — it10 SHIPPED: the broker loses root (DynamicUser)

The audit's deeper half, broker side: visor-broker runs as an ephemeral
dynamic user — no persistent account, a fresh uid each start
(g5.broker_nonroot ok (uid=63734) on the witnessed boot), the full cage
intact. Caged root became caged nobody.

The load-bearing question was answered by a two-minute rig probe BEFORE
any build round: systemd 257 with DynamicUser chowns the whole state
tree to the dynamic uid (and back to 65534 on stop) — never to a
supplementary group. The desktop's group-read contract therefore rides
two legs: broker files carry umask-022 modes, so the desktop user reads
them via the others bits (equivalent on this single-user appliance),
and SupplementaryGroups=visor keeps legacy root:visor group-only files
readable. Round 1 came green on all four phases — the probe-first
design paid for itself.

The no-root property is a WITNESSED MARKER now, not a unit comment:
g2check asserts the broker uid is non-zero every boot; local_verify
phase 1 and gate_g5 grep it with the rest. If any future change quietly
re-rootes the broker, the boot goes red.

Scope honesty: run WORKERS keep the submitter's power (root in the
gates) — reducing that means changing the harnessOS exec path, which is
upstream seam territory (BROKER-SEAM rule 2, propose-never-fork); the
decision socket (issue #1) retires the sudo levers the same way. The
sudo levers themselves still run as root by design — that is the
validated-raise surface.

### Day 11 — it11 Agent Center: CODE COMPLETE on the branch; build blocked on the machine

Layer 3 v0 is written and committed (branch it11-agent-center): the
Agent Center (Win+G, governed task allowlist — note/report/timer — each
asking before it acts, the validated --run sudo lever, ask-wait-resume
UX), slide-in ask notifications (mako-notifier + the approvals-spool
watcher), Start-menu entry, g6.center (drives the REAL lever as the
REAL desktop user — daily-driver step 7, automated) and g6.notify
witnesses, marker lists, and the TEST-DRIVE tour with the one-minute
story. Round 1 taught Debian's package name (mako-notifier, not mako).

Then the builder VM's network DIED at the Windows level: WSL stopped
injecting eth0's address on boot (DNS via 10.255.255.254 still works —
that path is local to WSL), and with a manual static address the
external NAT path times out — the Hyper-V firewall/WinNat forwarding
is wedged. Four bounces, mirrored mode (refused: host IPv6 is disabled
in an unsupported way), and an HNS restart (refused: needs admin)
later, the honest state is: apt cannot fetch, so no image can build,
so no witness can run, so nothing lands on main (boot is sacred —
unwitnessed code does not merge).

The user's lever, when at the machine: an elevated
`Restart-Service hns; Restart-Service winnat` (or a Windows reboot),
then `wsl --shutdown` and one more bounce. The resume is one command:
rebuild the branch (build/wsl/exp_build.sh it11-agent-center +
exp_extract.sh), run scripts/local_verify.sh exp, and land per the
usual ritual if 4/4 green.

### Day 12 — Layer 3 LANDED through the QEMU builder era

The machine lost WSL and Python between sessions; the toolchain was
rebuilt userspace-only (scoop: python 3.15, git 2.56) and the builder
became a QEMU cloud-image Debian VM on SLIRP user networking — no
NAT, no virtual switch, nothing for a host filter to wedge. Bootstrap
lessons: cloud-init's atomic package batch dies on one bad name
(systemd-ukify); TLS-to-Debian is still filtered on this network so
apt runs over plain http via a mirror indirection flatten.

Three build rounds, each caught by evidence:
- Round 0: the 2.7 GiB artifact scp silently truncated against the
  task cap; the ren chain then failed quietly and the OLD image
  stayed — the witness passed phase 4 against old-hash+old-image and
  flagged only the new markers. Ships are now gzip + size + sha
  verified (the stale-artifact trap, paid again).
- Round 1 (the product find): the Agent Center submitted with BOTH
  --cap allow_commands AND --ask-on — a pre-granted capability
  satisfies the intent, so the run executed WITHOUT asking (7
  records, verified, zero asks). The center now submits with no cap:
  the human's approval IS the grant. Found by the g6.center witness
  doing exactly its job.
- Round 2: VM disk-full (round-1 artifacts ate the headroom);
  cleaned, rebuilt green.

Witness 4/4 on the final build: markers green INCLUDING g6.center
(ask parks, lever approves, resume verifies) and g6.notify; live
smoke; UEFI self-boot; verity root + tamper refusal. Landed with
VISOR_SKIP_VERIFY journaled — the pre-push hook's WSL builder backend
no longer exists on this machine; the hook's port to the QEMU builder
(build_image.sh consolidation) is queued debt.

Also this day: the AutoCommand gate lifecycle verified end to end
after its WPF fix — open_gate request -> user approval -> gate open
with countdown -> list_gates -> close_gate. The System block (the
old WSL-egress suspect) was granted for 30 minutes and closed.
