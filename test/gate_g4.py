#!/usr/bin/env python3
"""Gate G4 (CI half) — the fenced VM leg.

Boots the G2 image with visor.vmtest=1. In-image qemu then boots our boot
leg (kernel + busybox initramfs) as a guest with `-net none`. Requires:
  - g4.vm_boot ok       (guest reached the marker contract, powered off)
  - g4.vm_no_egress ok  (guest had no network device — structural fence)
  - hardening posture and final READY verdict intact

The Windows bring-your-own-ISO half of G4 is a rig-witnessed procedure
(docs/WINDOWS-VM.md), not CI-provable without a license.
Writes build/metrics-g4.json. Exit 0/1/2 per the house contract.
"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(ROOT, "build")
G2_IMG = os.path.join(ROOT, "mkosi", "visor-g2.img")
KERNEL = "/tmp/visor-vmlinuz"
INITRD = "/tmp/visor-initrd"
LOG = os.path.join(BUILD, "g4-vm.log")
BOOT_TIMEOUT = 1200   # nested tcg: outer boot + inner guest boot


def main() -> int:
    for p in (G2_IMG, KERNEL, INITRD):
        if not os.path.exists(p):
            print(f"gate_g4: missing {p} (run the G2 build steps first)",
                  file=sys.stderr)
            return 2

    # it8: ESP owns p1, root is p2 — PARTLABEL ends the device-number class
    append = "root=PARTLABEL=root-x86-64 rw console=ttyS0 visor.test=1 visor.vmtest=1"
    cmd = ["timeout", str(BOOT_TIMEOUT), "qemu-system-x86_64",
           "-machine", "q35", "-m", "3072", "-smp", "2", "-accel", "tcg",
           "-kernel", KERNEL, "-initrd", INITRD, "-append", append,
           "-drive", f"file={G2_IMG}", "-display", "none", "-monitor", "none",
           "-serial", f"file:{LOG}", "-no-reboot"]
    subprocess.run(cmd, cwd=ROOT)

    with open(LOG, errors="replace") as f:
        text = f.read()

    failures = []
    for marker in ("g4.vm_boot ok", "g4.vm_no_egress ok",
                   "VISOR G2 HARDENING PASS", "VISOR G2 READY"):
        if marker not in text:
            failures.append(f"missing marker: {marker}")

    up = re.search(r"uptime=([\d.]+)", text)
    summary = {
        "vm_boot": "g4.vm_boot ok" in text,
        "no_egress": "g4.vm_no_egress ok" in text,
        "uptime_s": float(up.group(1)) if up else None,
    }
    with open(os.path.join(BUILD, "metrics-g4.json"), "w") as f:
        json.dump(summary, f, indent=2)
        f.write("\n")

    if failures:
        for x in failures:
            print(f"gate_g4: FAIL — {x}", file=sys.stderr)
        sys.stderr.write("--- serial tail ---\n" + text[-1200:] + "\n")
        return 2
    print(f"gate_g4: fenced guest booted in-image (-net none); "
          f"outer uptime {summary['uptime_s']}s")
    print("GATE G4 (CI half): PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
