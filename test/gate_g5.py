#!/usr/bin/env python3
"""Gate G5 — the harnessOS broker leg.

Boots the G2 image once with visor.brokertest=1 and requires:
  - g5.three_beats ok    (upstream exit criterion: admit+execute, deny,
                          SIGKILL mid-run, resume from journal — all inside
                          the appliance image, as the vendored trust kernel)
  - g5.chain_ok          (journal chain verifies via the harnessOS CLI)
  - the G2 hardening posture and final READY verdict intact

Writes build/metrics-g5.json. Exit 0/1/2 per the house contract.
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
LOG = os.path.join(BUILD, "g5-broker.log")
BOOT_TIMEOUT = 900


def main() -> int:
    for p in (G2_IMG, KERNEL, INITRD):
        if not os.path.exists(p):
            print(f"gate_g5: missing {p} (run the G2 build steps first)",
                  file=sys.stderr)
            return 2

    # it8: ESP owns p1, root is p2 — PARTLABEL ends the device-number class
    append = "root=PARTLABEL=root-x86-64 rw console=ttyS0 visor.test=1 visor.brokertest=1"
    cmd = ["timeout", str(BOOT_TIMEOUT), "qemu-system-x86_64",
           "-machine", "q35", "-m", "2048", "-smp", "2", "-accel", "tcg",
           "-kernel", KERNEL, "-initrd", INITRD, "-append", append,
           "-drive", f"file={G2_IMG}", "-display", "none", "-monitor", "none",
           "-serial", f"file:{LOG}", "-no-reboot"]
    subprocess.run(cmd, cwd=ROOT)

    with open(LOG, errors="replace") as f:
        text = f.read()

    failures = []
    for marker in ("g5.broker_nonroot ok", "g5.three_beats ok", "g5.chain_ok",
                   "VISOR G2 HARDENING PASS", "VISOR G2 READY"):
        if marker not in text:
            failures.append(f"missing marker: {marker}")

    up = re.search(r"uptime=([\d.]+)", text)
    mt = re.search(r"mem_total_kb=(\d+)", text)
    ma = re.search(r"mem_available_kb=(\d+)", text)
    summary = {
        "three_beats": "g5.three_beats ok" in text,
        "chain_ok": "g5.chain_ok" in text,
        "uptime_s": float(up.group(1)) if up else None,
        "in_use_mb": round((int(mt.group(1)) - int(ma.group(1))) / 1024, 1)
        if mt and ma else None,
    }
    with open(os.path.join(BUILD, "metrics-g5.json"), "w") as f:
        json.dump(summary, f, indent=2)
        f.write("\n")

    if failures:
        for x in failures:
            print(f"gate_g5: FAIL — {x}", file=sys.stderr)
        # show what the guest said about the broker attempt
        tail = text[-1500:]
        sys.stderr.write("--- serial tail ---\n" + tail + "\n")
        return 2
    print(f"gate_g5: three-beats + chain verified in-image; "
          f"in-use {summary['in_use_mb']} MiB, uptime {summary['uptime_s']}s")
    print("GATE G5: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
