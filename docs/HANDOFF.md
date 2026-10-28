# HANDOFF — open items for the next session

Written at the close of Day 9 (main @ `12c15f4`, all gates green,
`rig-latest` release current). Read this, then the last ~200 lines of
`PROGRESS.md` for the freshest journal voice. The working cadence is
standing: **one iteration at a time, commit + push per iteration, the
witness must be green before anything lands.**

---

## 1. The machine you inherit (this Windows 11 host IS the CI)

GitHub Actions is **billing-blocked** (account-level; user's lever:
Settings → Billing & plans). Until it clears, local CI is the witness
of record:

| Piece | Command | Notes |
|---|---|---|
| Builder VM | `scripts/wsl_setup.sh` | WSL2 distro `visor-ci` (Debian trixie, mkosi 25.3). Syncs repo into `/root/visor`, builds image + extracts kernel/initrd, ships to `build/session/local-*`. Idempotent. |
| Verifier | `scripts/local_verify.sh local` | Phase 1 marker boot (test+broker flags, ALL required markers + memory budget); phase 2 live-smoke product boot. |
| Pre-push gate | `scripts/install_hooks.sh` (already installed) | Pushes to `main` rebuild + verify first. Docs-only diffs pass free. Bypass: `VISOR_SKIP_VERIFY=1` (journal it). `build/wsl/BUILT_COMMIT` = built-AND-verified marker. |
| Release channel | `scripts/publish_release.sh` | Publishes witnessed builds to the `rig-latest` GitHub Release (image gzipped ~610 MiB; release assets skip the Actions quota). Refuses unwitnessed builds. |
| Rig | `scripts/rig_session.sh up|shot|down` | Fetches `rig-latest` first, CI artifacts as fallback. QEMU/WHPX; one accelerated VM at a time (kill stale ones before launching). |

Live-mode boots need no keystrokes anymore; the VT-activation
regression is closed (5/5 self-activating boots). The egress ritual is
complete and fully gated: grant opens the fence, revoke closes it, both
through journaled human decisions (`g6.egressd`).

## 2. Open items, in priority order

### 2.1 ESP / bootloader migration (it8) — **LANDED Day 10 (2026-10-27)**
- Bootable=yes; the image ships ESP (p1) + systemd-boot + UKI, root at
  p2 as PARTLABEL=root-x86-64 — the single root= token for the UKI and
  every direct boot. UEFI witness REQUIRED in visor.yml; rig-proven
  (OVMF → sd-boot → UKI → kernel, 21 markers, self-poweroff). G3 A/B
  cycle green on the ESP image; mk_appliance selects root by GPT type.
- Lessons that cost rounds: mkosi 25 has no [KernelCommandLine] section
  (KernelCommandLine= lives in [Content]); mkosi injects no root= into
  the UKI; bootctl --install-source=image needs systemd-boot-efi IN the
  image; sfdisk -d writes type=GUID, — trailing comma and all.
  See PROGRESS Day 10.

### 2.2 dm-verity (per docs/VERITY-PLAN.md) — **v1 LANDED Day 11**
- Initramfs local-block hook opens the verified mapper (veritysetup +
  dm_mod/dm_verity shipped via the hook); root hash pinned on the
  cmdline; hashtree = raw partition p3, built by scripts/mk_verity.sh
  (wsl_setup, CI, and the exp scaffold all call it). Witnessed per
  build: local_verify phase 4 (verified boot to login + tamper refusal
  with the kernel naming the corruption) and the CI verity step.
- **Next rungs (VERITY-PLAN Q3)**: squashfs root + writable overlay so
  the gates themselves run on the verified base; per-slot hash pinning
  in the ESP for the G3 A/B disk; UKI signing when Secure Boot lands
  (the cmdline hash rides an unsigned ESP today — known gap).

### 2.3 Broker deep de-privileging — **broker half LANDED Day 11 (it10)**
- **Shipped**: the caged unit, then it10: DynamicUser=yes +
  SupplementaryGroups=visor — ephemeral uid per start, no persistent
  account, the no-root property witnessed per boot (g5.broker_nonroot;
  state-tree ownership probed first: systemd chowns to the dynamic uid,
  desktop reads ride umask-022 others-bits + the supplementary group).
- **Open, upstream (never forked)**: the unprivileged RUN WORKER —
  reducing the power runs inherit from their submitter means the
  harnessOS exec path; that plus the decision socket (harnessOS issue
  #1) retire the sudo levers. Proposals live in the harnessOS repo.

### 2.4 Layer 3 UX → Layer 4
- **Layer 3**: slide-in ask notifications (needs a notification daemon —
  mako is not in the image; a package add + autostart wiring + ask→notify
  hook from the egressd-style consumer pattern), an Agent Center app,
  the visual timeline scrubber.
- **Layer 4**: plain-language intent phrase-book.
- The desktop is pixel-verified by `live_smoke.py` — extend its
  assertions when new surfaces land (the Start-pill pattern:
  calibrate on real captures, assert both directions).

### 2.5 Rig drills (calm-window proofs)
- Real hub-kill through the UI: **blocked on Agent Center (Layer 3) —
  named Day 11** (PROGRESS). The kill lever path is proven per boot by
  g6.kill; a live drill needs a live agent run, and the desktop has no
  run-spawn surface yet (hub CLI is status/kill only; run submit is
  root-side; root login locked). Lands with the Agent Center app.
- Real Windows install through the VM wizard (BYO-ISO; the product
  shape — CI can never do this one). Two Win11 ISOs staged in
  ~/Downloads; author's calm window.

### 2.6 When Actions billing clears (user's lever)
- Watch live-smoke's first CI run; remove its `continue-on-error`.
- Verify the queued commits' CI (local gate has been the only witness).
- Deliberate ubuntu-26 runner migration (currently pinned 24.04).
- Revisit artifact strategy: `rig-latest` may stay the primary channel.

## 3. Rituals — hard-won, all still standing

1. **Evidence over theory**: every gate failure gets a dump that names
   the cause (journal, daemon log, live state). Add the dump BEFORE the
   second blind retry.
2. **Line endings**: `.gitattributes` forces LF repo-wide; patch files
   with **binary-mode writes only** (`open(path,'wb')` / Edit tool);
   a text-mode write CRLF'd three files and a cleanup sweep then
   stripped CR from binaries (restored from git; the sweep excludes
   binaries now — keep it that way).
3. **Exit status**: a piped command returns the pipe's status — `tee`
   masked a dead clone and a dead build twice. `set -o pipefail` or
   no pipe.
4. **mkosi**: exits 0 over an existing output ("use --force") — always
   `--force`; a local pipeline's caches are state to force or hash.
5. **Exec bits**: extensionless sbin files miss `*.sh` chmods; bits are
   set in the git index (`100755`) and choreographies chmod `sbin/*`.
6. **Grafts (if ever needed again)**: pack `--owner=0 --group=0`, chown
   after; host uid/gid once hijacked `/home/visor` silently.
7. **MSYS**: QEMU `-append root=/dev/sda1` from Git Bash needs
   `MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*"` — the rig script has it;
   ad-hoc launches forgot it twice.
8. **Journal consumers** (egressd pattern): assume nothing about foreign
   record shapes, advance offsets only past complete lines, never die on
   someone else's data.
9. **nft under contention**: cache-init races print ENOENT — retry with
   backoff inside the fence wrapper; don't feed retry storms.
10. **Verification boots are screendump-only**; any injected key is a
    product action (closes the welcome card, writes state).
11. **QEMU HMP**: Enter is `ret`; invalid key names drop silently; the
    rig's keybind probes live in the journal (Day 8-9).

## 4. Standing user levers

- **Actions billing** (Settings → Billing) — the only blocker for CI.
- `gh` token expires periodically; `gh auth login` when run checks fail
  (git push uses separate credentials and keeps working).
