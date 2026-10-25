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
