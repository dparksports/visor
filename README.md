# visorOS

**The desktop face of harnessOS — a Windows-polished, agent-first Linux
appliance: ridiculous boot, quarter-gig idle, default-deny networking, and
every agent action journaled through the frozen harnessOS protocol.**

visor is not another distro with a theme. It is an appliance image (immutable
base, atomic updates, zero background daemons) whose agent subsystem is
[harnessOS](https://github.com/dparksports/harnessOS) — the ledger-first
reference monitor and hash-chained journal — consumed as a service, never
forked. The human surface is a Fluent-styled Wayland desktop that feels like
Windows; the trust surface is a capability-granted, egress-firewalled,
fully-audited agent runtime.

## Status

**Iteration 0 — GREEN (2026-10-24).** The boot leg boots on the rig:

```
$ python scripts/fetch_assets.py all      # Debian 6.1 LTS kernel + Alpine minirootfs
$ cargo build --release --target x86_64-unknown-linux-musl  (in init/)
$ python scripts/mkinitramfs.py           # own Rust init as PID 1
$ python scripts/boot_test.py
BOOT LEG: PASS        uptime-to-marker 0.38 s, ~35 MiB in use, clean poweroff
```

What exists: the whole pipeline runs on the Windows rig (QEMU 11.1 + WHPX)
and in CI (ubuntu). What does not exist yet: the desktop, the VM subsystem,
the broker wiring — see [PROGRESS.md](PROGRESS.md) and the ladder below.

## The ladder (exit criteria, not dates)

| Gate | Exit criterion |
|---|---|
| **G0 — boot leg** | own init as PID 1, marker contract, measured boot, clean poweroff. **DONE 2026-10-24** |
| G1 — hardening leg | sysctl + nftables default-deny egress + kernel-cmdline hardening applied in-image, asserted by a guest-side check run in QEMU. **DONE 2026-10-25**: lockdown=confidentiality + init_on_alloc/free + slab_nomerge + sig_enforce on the cmdline; 15-check G1 block applied and asserted in-guest; parity oracle green (Rust and busybox-sh inits, byte-identical blocks; `test/gate_g1.py`) |
| G2 — desktop leg | labwc + waybar + wofi + Firefox ESR boot to an interactive session in ≤ 512 MiB with policies.json telemetry-off, screenshot as evidence. **DONE 2026-10-25**: mkosi trixie image boots in CI — labwc headless + waybar alive, firefox policy staged, **nftables default-deny live**, hardening posture verified in-image, in-use **≈199 MiB**; `GATE G2: PASS` REQUIRED |
| G3 — appliance leg | squashfs read-only root, A/B partitions, atomic update + rollback demonstrated by boot_test on both slots |
| G4 — Windows leg | unattended provisioning + fence. **CI half DONE 2026-10-25**: fenced guest boots inside the image (`-net none` + live forward-drop), `GATE G4 (CI half): PASS`. Windows bring-your-own-ISO half: docs/WINDOWS-VM.md, rig-witnessed |
| G5 — agent leg | **DONE 2026-10-25 (kernel half)**: harnessOS vendored in-image (commit de5108d); three-beats + `journal verify` proven by the image itself on every push (`GATE G5: PASS`, 188 MiB). Desktop surfaces (panel/review cards/Agent Hub) → G6 |
| G6 — product | **CI-provable half DONE 2026-10-26**: the agent desktop rides every image boot on seven markers — resident broker (g6.broker), review panel (g6.panel), journaled approve/reject (g6.review), desktop-user perms via group reads + narrow sudo levers (g6.perms), Agent Hub with grants/kill (g6.hub), the live consent loop end-to-end (g6.loop), and the Timeline scrub axis (g6.timeline); the iteration gallery commits itself back on green pushes to main. Remaining: the author's daily-driver session on hardware — docs/DAILY-DRIVER.md is the procedure |

## Layout

```
scripts/    fetch_assets.py, mkinitramfs.py, boot_test.py   (rig + CI)
init/       Rust static init (x86_64-unknown-linux-musl)     PID 1, marker contract
config/     sysctl, nftables, firefox policy, labwc/waybar, Fluent tokens
mkosi/      full appliance image definition (built in CI)
docs/       BROKER-SEAM.md — the harnessOS consumption contract
test/       exit-criteria assertions (growing per gate)
```

## Contracts

- **Marker contract v1** (`SPEC-BOOT.md`): the boot leg's serial output. A
  change to marker lines is a protocol break and bumps the version.
- **harnessOS protocol v1** stays frozen upstream; visor consumes, never
  forks. See `docs/BROKER-SEAM.md`.

## Exit-code contract

House style: `0` ok, `1` usage, `2` failure. Every script obeys it; CI gates
on it.

---

Copyright © 2026 Dan Park.
Released under the [Apache License 2.0](LICENSE).
Made with ❤️ in California.
