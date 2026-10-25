# visorOS — New-Session Handoff

Read this first. Companion docs: [README.md](README.md) (gates + quickstart),
[DESIGN.md](DESIGN.md) (frozen architecture), [SPEC-BOOT.md](SPEC-BOOT.md)
(frozen marker contract), [PROGRESS.md](PROGRESS.md) (build journal).

## What visorOS is

The desktop face of harnessOS: a Linux-kernel appliance (immutable root,
A/B updates, default-deny egress) with a Windows-polished Fluent Wayland
desktop, a governed Windows VM instead of Wine, and harnessOS consumed as
the agent trust service (monitor/ledger/effectors) — never forked.

## Where it stands (2026-10-24, end of Day 0)

**G0 GREEN.** The boot leg boots on the rig: Debian 6.1 kernel + own Rust
static init (PID 1) + Alpine busybox userspace; `VISOR BOOT OK` at kernel
t=0.38 s, ≈34.7 MiB in use, clean ACPI poweroff, `BOOT LEG: PASS`, exit 0.
Everything runs from the Windows host — QEMU 11.1 (WHPX), rust-lld musl
cross-build, pure-Python deb-extract/cpio-pack (no binutils/cpio needed).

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

1. **G1 hardening leg** — install `config/sysctl` + `config/nftables` into
   the image; kernel cmdline `lockdown=confidentiality module.sig_enforce=1`
   (once we own the config; start with the sysctl set); guest-side check
   script (`test/check_g1.sh` shipped in the initramfs) asserting: default
   egress deny (a blocked connect returns), sysctl values live, no listeners
   (ss output empty). boot_test grows a `--gate g1` mode.
2. **CI** — `.github/workflows/visor.yml`: ubuntu job runs the boot leg in
   QEMU (tcg) + the mkosi image build (G2 target: labwc desktop, firefox-esr
   with policies.json); windows job runs the musl cross-build + initramfs +
   QEMU leg (this rig's path, same as harnessOS's metal.yml split).
3. **G2 desktop leg** — mkosi Debian base, sway/labwc autologin session,
   evidence = screenshot via QEMU screendump + memory assertion ≤ 512 MiB.
4. Then the ladder in README order: G3 appliance, G4 Windows VM, G5 broker.

## Rig facts (the machine this was built on)

Windows 11, Git Bash, QEMU 11.1.0 at `~/scoop/apps/qemu/current` (WHPX
works), Rust 1.99.1 (`x86_64-pc-windows-gnu` host; musl + none targets
installed), Python 3.13.15, gh CLI authed as dparksports. No WSL, no Docker,
no gcc — hence pure-Python asset handling. harnessOS repo lives at
`C:\Users\honey\harnessOS-main` (metal leg CI pattern to copy for visor.yml).
