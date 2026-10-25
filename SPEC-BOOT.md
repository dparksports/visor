# Boot-Leg Marker Contract — v1.2 (frozen)

The serial output of the boot leg is a protocol. `scripts/boot_test.py`
parses it; `test/gate_g1.py` enforces the G1 block; the iteration gallery
renders it. Changing any marker line bumps this spec and is called out in
PROGRESS.md.

v1.2 is **additive** over v1: the v1 markers are unchanged; the G1 block is
appended between them and the poweroff marker. v1.2 adds `kernel=<release>`
as the first line after `VISOR G1 BEGIN` (closes the null-kernel_version gap).

## Envelope

QEMU: `-machine q35 -m 512 -accel whpx|kvm|tcg -no-reboot`, serial to file,
kernel cmdline (G1-hardened, part of the contract):

```
console=ttyS0 quiet loglevel=3 init=/init
lockdown=confidentiality init_on_alloc=1 init_on_free=1
slab_nomerge page_alloc.shuffle=1 vsyscall=none
module.sig_enforce=1 panic=-1
```

## v1 markers (unchanged)

```
VISOR BOOT OK
uptime=<seconds.micros>        # /proc/uptime field 1, read by init
mem_total_kb=<int>             # /proc/meminfo MemTotal
mem_available_kb=<int>         # /proc/meminfo MemAvailable
... G1 block ...
VISOR POWERING OFF
```

## v1.1 G1 hardening block

Emitted by both inits (Rust and busybox-sh) in this exact order; gate_g1
requires the two blocks to be byte-identical:

```
VISOR G1 BEGIN
kernel=<release>
cmdline_lockdown ok|missing
lockdown=<bracketed-mode> ok|fail
sysctl.kptr_restrict=2 ok|fail
sysctl.dmesg_restrict=1 ok|fail
sysctl.perf_event_paranoid=3 ok|fail            # at-least semantics
sysctl.unprivileged_bpf_disabled=1 ok|fail
sysctl.unprivileged_userns_clone=0 ok|fail|absent   # Debian patch, optional
sysctl.max_user_namespaces=0 ok|fail
sysctl.kexec_load_disabled=1 ok|fail|absent          # optional
sysctl.randomize_va_space=2 ok|fail
sysctl.suid_dumpable=0 ok|fail
sysctl.core_pattern=|/bin/false ok|fail
modules_disabled=1 locked|fail|absent
net.routes=<n> ok|fail                         # fail iff n != 0
net.listeners=<n> ok|fail                      # fail iff n != 0
VISOR G1 HARDENING PASS|FAIL
```

Semantics:

- **Ratchet-only**: a numeric sysctl already at-or-above its target is `ok`
  without writing. Hardening never loosens a stricter kernel state.
- `at-least` (`perf_event_paranoid`): higher is stricter; ≥ target is ok.
- `absent` is legal only for the two optional knobs; anything else absent is
  `fail`.
- `modules_disabled` is the kernel's one-way door: write 1, verify readback,
  verify that writing 0 is **refused**. `absent` means no module support,
  which is strictly stronger.
- `net.routes`/`net.listeners` assert the default-deny-by-absence posture
  for the boot leg. nftables enforcement (config/nftables/visor-egress.nft)
  is the appliance-image concern and is asserted from G2 onward.

## Pass rules

- v1 (boot_test): `PASS` iff `boot_ok ∧ poweroff_seen ∧ uptime parsed`.
- G1 (gate_g1): both inits PASS their G1 block, v1 contract intact, budgets
  held (uptime ≤ 5 s, in-use ≤ 120 MiB), **and** the two G1 blocks are
  byte-identical (the parity oracle — two implementations, one contract).

Exit codes: 0 ok, 1 usage, 2 failure — everywhere.

## Known gaps (v1.1)

- `kernel_version` still parsed opportunistically and null under `quiet`
  (v2 will print `kernel=` from uname in the G1 block).
- The G1 block's net posture proves no egress *path* exists in the boot leg;
  it does not yet prove the nftables ruleset (that lands with the image).
