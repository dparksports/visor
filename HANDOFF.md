# visorOS — New-Session Handoff

Read this first. Companion docs: [README.md](README.md) (gates + quickstart),
[DESIGN.md](DESIGN.md) (frozen architecture), [SPEC-BOOT.md](SPEC-BOOT.md)
(frozen marker contract), [PROGRESS.md](PROGRESS.md) (build journal).

## What visorOS is

The desktop face of harnessOS: a Linux-kernel appliance (immutable root,
A/B updates, default-deny egress) with a Windows-polished Fluent Wayland
desktop, a governed Windows VM instead of Wine, and harnessOS consumed as
the agent trust service (monitor/ledger/effectors) — never forked.

## Where it stands (2026-10-26 — G0..G5 + G6's CI half GREEN)

- **G0 boot leg**: Debian 6.1 kernel + Rust static init (PID 1); v1 markers,
  budgets enforced (`test/gate_g0.py`).
- **G1 hardening leg**: lockdown=confidentiality + 16-check in-guest block,
  parity oracle (Rust and busybox-sh inits byte-identical; SPEC-BOOT v1.2
  with the `kernel=` line).
- **G2 desktop leg**: mkosi Debian trixie image (labwc + waybar + firefox-esr
  + hardening + nftables default-deny) builds and boots in CI, REQUIRED,
  in-use ≈200 MiB.
- **G3 appliance leg**: GPT disk with root-A/root-B, NTFS data, meta slot
  flag; in-image update/rollback; `GATE G3: PASS` on the full cycle.
- **G4 Windows leg**: CI half green (fenced guest booted by in-image qemu,
  `-net none`); Windows itself is bring-your-own-ISO (docs/WINDOWS-VM.md).
- **G5 agent leg**: harnessOS vendored (`/opt/harnessOS`, commit de5108d,
  VENDORED.md); three-beats + chain verify run by the image every push.
- **G6 product (CI-provable half)**: resident broker + the desktop agent
  surface on seven g6 markers every image boot — review panel with
  JOURNALED approve/reject, desktop-user perms (group reads, Ledger-free
  console set; narrow sudo levers for decide/kill), Agent Hub
  (status/grants/kill), the live consent loop (real run → real ask → real
  human decision → resumed execution, all in-CI), and the Timeline scrub
  axis. The iteration gallery commits itself back on green main pushes.

All three CI jobs required: boot-leg-ubuntu (incl. G1 parity),
boot-leg-windows (musl cross-build path), appliance-image (G2+G3+G5+G4
gates + gallery).

## What is left

1. **The real G6**: the author's daily-driver session on hardware —
   docs/DAILY-DRIVER.md is the checklist; journal the session in
   PROGRESS.md and move the ladder row to DONE.
2. Bootloader story (G3.1): **DONE 2026-10-27 (it8)** — Bootable=yes,
   the image carries ESP + systemd-boot + UKI; root=PARTLABEL=
   root-x86-64 is the one root token (UKI + every -kernel boot);
   UEFI witness REQUIRED and rig-proven (PROGRESS Day 10).
3. Desktop-compromise hardening: a broker-owned decision socket instead
   of sudo levers is an upstream protocol proposal (BROKER-SEAM rule 2) —
   propose, don't fork.
4. A real SIGKILL drill through the hub's kill lever (rig work, not CI).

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
   (And never put the literal skip-ci marker in a push commit message —
   GitHub honors it and skips the run entirely; found 2026-10-26.)
2. Marker contract (SPEC-BOOT.md) changes are version bumps, never silent.
3. harnessOS protocol is consumed, never forked; the seam doc is
   `docs/BROKER-SEAM.md`. The desktop-user read surface is the
   Ledger-free console set (approvals list, metrics, journal tail,
   journal verify) — `run list` opens journals O_RDWR (operator-is-root
   upstream).
4. Exit codes: 0 ok, 1 usage, 2 failure — everywhere.
5. No telemetry, no accounts, no phone-home — including "helpful" ones.
6. Gate blocks that carry state must reset it first: gate boots share
   the image's persisted broker state (the g6.loop r2 find).

## Rig facts (the machine this was built on)

Windows 11, Git Bash, QEMU 11.1.0 at `~/scoop/apps/qemu/current` (WHPX
works), Rust 1.99.1 (`x86_64-pc-windows-gnu` host; musl + none targets
installed), Python 3.13.15, gh CLI authed as dparksports. No WSL, no Docker,
no gcc — hence pure-Python asset handling. harnessOS repo lives at
`C:\Users\honey\harnessOS-main` (metal leg CI pattern to copy for visor.yml).
