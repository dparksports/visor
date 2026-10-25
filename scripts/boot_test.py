#!/usr/bin/env python3
"""Boot the visor boot leg in QEMU and verify the marker contract.

Exit codes follow the house contract: 0 ok, 1 usage, 2 failure.
Writes build/metrics.json and build/boot.log.

QEMU accel preference: whpx (Windows Hypervisor Platform) then tcg.
The wall clock includes QEMU process start/teardown; the honest boot number
is `uptime` — seconds from kernel start to the marker, read by init from
/proc/uptime inside the guest.
"""
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(ROOT, "build")
KERNEL = os.path.join(BUILD, "vmlinuz")
INITRD = os.path.join(BUILD, "visor-initramfs.cpio.gz")
LOG = os.path.join(BUILD, "boot.log")
METRICS = os.path.join(BUILD, "metrics.json")

APPEND = "console=ttyS0 quiet loglevel=3 init=/init"
TIMEOUT_S = 120


def run_qemu(accel: str) -> float:
    cmd = [
        "qemu-system-x86_64",
        "-machine", "q35",
        "-accel", accel,
        "-m", "512",
        "-smp", "2",
        "-kernel", KERNEL,
        "-initrd", INITRD,
        "-append", APPEND,
        "-display", "none",
        "-monitor", "none",
        "-serial", f"file:{LOG}",
        "-no-reboot",
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S)
    wall = time.perf_counter() - t0
    if proc.returncode != 0:
        # Accelerator unavailable (e.g. whpx on linux, kvm without /dev/kvm):
        # QEMU exits before booting. Surface the reason, signal "try next".
        sys.stderr.write(f"[boot-test] qemu exit {proc.returncode} under "
                         f"{accel}: {proc.stderr.strip()[:300]}\n")
        raise _AccelUnavailable()
    return wall


class _AccelUnavailable(Exception):
    pass


def accel_candidates() -> list:
    if sys.platform.startswith("win"):
        return ["whpx", "tcg"]
    return ["kvm", "tcg"]


def parse_log() -> dict:
    with open(LOG, "r", errors="replace") as f:
        text = f.read()
    out = {"boot_ok": "VISOR BOOT OK" in text,
           "poweroff_seen": "VISOR POWERING OFF" in text}
    m = re.search(r"uptime=([\d.]+)", text)
    out["uptime_s"] = float(m.group(1)) if m else None
    for key, marker in (("mem_total_kb", r"mem_total_kb=(\d+)"),
                        ("mem_available_kb", r"mem_available_kb=(\d+)")):
        m = re.search(marker, text)
        out[key] = int(m.group(1)) if m else None
    out["kernel_version"] = (re.search(r"Linux version (\S+)", text) or [None, None])[1]
    return out


def main() -> int:
    for p in (KERNEL, INITRD):
        if not os.path.exists(p):
            print(f"[boot-test] missing {p}", file=sys.stderr)
            return 2
    wall = None
    accel_used = None
    for accel in accel_candidates():
        try:
            wall = run_qemu(accel)
            accel_used = accel
            break
        except _AccelUnavailable:
            continue
        except subprocess.TimeoutExpired:
            print(f"[boot-test] timeout under {accel}", file=sys.stderr)
            return 2
    if wall is None:
        print("[boot-test] no working QEMU acceleration", file=sys.stderr)
        return 2

    info = parse_log()
    info.update({"wall_s": round(wall, 3), "accel": accel_used,
                 "guest_mb": 512})
    with open(METRICS, "w") as f:
        json.dump(info, f, indent=2)
        f.write("\n")
    ok = info["boot_ok"] and info["poweroff_seen"] and info["uptime_s"] is not None
    print(json.dumps(info, indent=2))
    print(f"BOOT LEG: {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
