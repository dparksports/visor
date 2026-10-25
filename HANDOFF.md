# visorOS — New-Session Handoff

Read this first. Companion docs: [README.md](README.md) (gates + quickstart),
[DESIGN.md](DESIGN.md) (frozen architecture), [SPEC-BOOT.md](SPEC-BOOT.md)
(frozen marker contract), [PROGRESS.md](PROGRESS.md) (build journal).

## What visorOS is

The desktop face of harnessOS: a Linux-kernel appliance (immutable root,
A/B updates, default-deny egress) with a Windows-polished Fluent Wayland
desktop, a governed Windows VM instead of Wine, and harnessOS consumed as
the agent trust service (monitor/ledger/effectors) — never forked.

## Where it stands (2026-10-25, end of Day 1 — G0+G1+G2 GREEN)

- **G0 boot leg**: Debian 6.1 kernel + Rust static init (PID 1); v1 markers,
  budgets enforced (`test/gate_g0.py`).
- **G1 hardening leg**: lockdown=confidentiality + 15-check in-guest block,
  **parity oracle** — Rust and busybox-sh inits print byte-identical G1
  blocks (`test/gate_g1.py`). Green on rig + both CI legs.
- **G2 desktop leg**: mkosi Debian trixie image (labwc + waybar + firefox-esr
  + hardening + nftables default-deny) **builds and boots in CI** — compositor
  and taskbar alive headless, policy verified, **in-use ≈199 MiB**,
  `GATE G2: PASS` as a REQUIRED job with a 512 MiB budget assertion.
  Boot method: extract kernel from the image + `qemu -kernel` (noble's
  bootctl 255 lacks kernel-identify; revisit with Bootable=yes at G3).

All three CI jobs required: boot-leg-ubuntu (incl. G1 parity), 
boot-leg-windows (musl cross-build path), appliance-image (G2 gate).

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

1. **G3 appliance leg** — squashfs/verity read-only root, NTFS data
   partition, A/B slots, atomic update + rollback demonstrated by boot_test
   on both slots. Replaces the extract-kernel G2 boot with a bootloader
   story (Bootable=yes once the toolchain has systemd 256+, or
   extlinux/syslinux). Consider a `test/gate_g3.py` asserting: update →
   boot slot B → rollback → boot slot A.
2. **SPEC-BOOT v2 candidate** — add `kernel=<release>` (uname) to the G1
   block; closes the `kernel_version: null` gap.
3. **G4 Windows VM leg** — unattended provisioning wizard + snapshot/
   rollback + egress fence (the VM-as-effector pattern, docs/BROKER-SEAM.md).
4. **G5 agent leg** — harnessOS consumed via its service API behind the
   broker seam; review cards render journal records; chain verifies.
5. **G6 product** — daily-usable machine for the author; iteration gallery
   auto-published from build/metrics*.json.

## Rig facts (the machine this was built on)

Windows 11, Git Bash, QEMU 11.1.0 at `~/scoop/apps/qemu/current` (WHPX
works), Rust 1.99.1 (`x86_64-pc-windows-gnu` host; musl + none targets
installed), Python 3.13.15, gh CLI authed as dparksports. No WSL, no Docker,
no gcc — hence pure-Python asset handling. harnessOS repo lives at
`C:\Users\honey\harnessOS-main` (metal leg CI pattern to copy for visor.yml).
