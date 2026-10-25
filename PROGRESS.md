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
