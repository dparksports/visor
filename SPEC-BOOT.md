# Boot-Leg Marker Contract — v1 (frozen)

The serial output of the boot leg is a protocol. `scripts/boot_test.py`
parses it; the iteration gallery renders it. Changing any marker line bumps
this spec to v2 and is called out in PROGRESS.md.

## Envelope

QEMU: `-machine q35 -m 512 -accel whpx|tcg -no-reboot`, serial to file,
kernel cmdline `console=ttyS0 quiet loglevel=3 init=/init`.

## Markers (exact lines, in order)

```
VISOR BOOT OK
uptime=<seconds.micros>        # /proc/uptime field 1, read by init
mem_total_kb=<int>             # /proc/meminfo MemTotal
mem_available_kb=<int>         # /proc/meminfo MemAvailable
VISOR POWERING OFF
```

- `boot_ok` = `VISOR BOOT OK` present.
- `poweroff_seen` = `VISOR POWERING OFF` present AND the kernel logs
  `reboot: Power down` afterwards (clean ACPI poweroff, not a hang).
- The honest boot metric is `uptime` (kernel clock, guest-true); `wall_s`
  includes QEMU start/teardown and is reported but not gated.

## Pass rule

`PASS` iff `boot_ok ∧ poweroff_seen ∧ uptime parsed`. Exit 0 on PASS,
2 on FAIL, 1 on usage — the house contract.

## Known gaps (v1)

- `kernel_version` is parsed opportunistically; `quiet` suppresses the
  banner. v2 will have init print `kernel=<release>` from uname.
- The busybox-sh fallback init implements the same markers; the Rust init is
  canonical. A divergence between the two is a FAIL condition (parity check
  planned for G1).
