# visorOS — New-Session Handoff

Read this first. Companion docs: [README.md](README.md) (gates + quickstart),
[DESIGN.md](DESIGN.md) (frozen architecture), [SPEC-BOOT.md](SPEC-BOOT.md)
(frozen marker contract), [PROGRESS.md](PROGRESS.md) (build journal).

## What visorOS is

The desktop face of harnessOS: a Linux-kernel appliance (immutable root,
A/B updates, default-deny egress) with a Windows-polished Fluent Wayland
desktop, a governed Windows VM instead of Wine, and harnessOS consumed as
the agent trust service (monitor/ledger/effectors) — never forked.

## Where it stands (2026-10-25, end of Day 1)

**G0 + G1 GREEN.** Boot leg: Debian 6.1 kernel + own Rust static init (PID 1)
+ Alpine busybox userspace; `VISOR BOOT OK`, then the G1 hardening block —
15 checks (lockdown=confidentiality via securityfs, 11 ratcheted sysctls,
modules_disabled one-way lock, zero routes, zero listeners), verified
in-guest by BOTH the Rust init and the busybox-sh parity init, byte-identical
(`test/gate_g1.py`, the parity oracle). uptime-to-G1-verdict ≈ 1.0 s with
hardening on (init_on_alloc/free etc. cost ~0.6 s — recorded in PROGRESS),
in-use ≈ 31 MiB. Everything runs from the Windows host; CI runs the same
gates on ubuntu (tcg/kvm) and windows (whpx) runners.

## How to build and test (any host with python3 + QEMU; cargo optional)

```
python scripts/fetch_assets.py all          # kernel + minirootfs -> build/
cd init && cargo build --release --target x86_64-unknown-linux-musl && cd ..
cp init/target/x86_64-unknown-linux-musl/release/visor-init build/init
python scripts/mkinitramfs.py               # -> build/visor-initramfs.cpio.gz
python scripts/boot_test.py                 # -> build/metrics.json, exit 0/2
```

Without cargo, mkinitramfs falls back to the busybox-sh init (same marker
contract) — the leg still boots and passes.

## The rules that must not drift

1. Boot is sacred: CI boots every push; a boot regression blocks merge.
2. Marker contract (SPEC-BOOT.md) changes are version bumps, never silent.
3. harnessOS protocol is consumed, never forked; the seam doc is
   `docs/BROKER-SEAM.md`.
4. Exit codes: 0 ok, 1 usage, 2 failure — everywhere.
5. No telemetry, no accounts, no phone-home — including "helpful" ones.

## Next session's work (in order)

1. **G2 desktop leg** — make the CI `appliance-image` job real: mkosi
   Debian trixie image with labwc + waybar + wofi + firefox-esr
   (+policies.json), headless-boot the built image in CI QEMU (serial
   console marker from the autologin session, or a systemd unit that
   touches a marker + powers off), assert session memory ≤ 512 MiB, then
   graduate the job from `continue-on-error` to required. The mkosi
   postinst currently has rough edges (config staging paths) — expect a
   first round of iteration there.
2. **SPEC-BOOT v2 candidate** — add `kernel=<release>` (uname) to the G1
   block; closes the `kernel_version: null` gap.
3. **G3 appliance leg** — squashfs read-only root, NTFS data partition,
   A/B slots, atomic update + rollback demonstrated via boot_test on both
   slots.
4. **G4 Windows VM leg** — unattended provisioning wizard + snapshot/
   rollback + egress fence (the VM-as-effector pattern, docs/BROKER-SEAM.md).
5. **G5 agent leg** — harnessOS consumed via its service API behind the
   broker seam; review cards render journal records; chain verifies.

## Rig facts (the machine this was built on)

Windows 11, Git Bash, QEMU 11.1.0 at `~/scoop/apps/qemu/current` (WHPX
works), Rust 1.99.1 (`x86_64-pc-windows-gnu` host; musl + none targets
installed), Python 3.13.15, gh CLI authed as dparksports. No WSL, no Docker,
no gcc — hence pure-Python asset handling. harnessOS repo lives at
`C:\Users\honey\harnessOS-main` (metal leg CI pattern to copy for visor.yml).
