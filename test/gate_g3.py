#!/usr/bin/env python3
"""Gate G3 — the appliance leg: A/B slots, data partition, atomic
update + rollback, proven by real boots.

The gate plays the bootloader's one role: after each boot it reads the
active-slot flag byte from the disk and boots the slot it names. Everything
else — the slot copy, the version bump, the flag write — is done by
in-image code (/usr/local/sbin/visor-update.sh, visor-rollback.sh).

Boot sequence:
  1. boot slot A (root=/dev/sda1)         expect g3.slot=A version=1 data ok
  2. boot slot A with visor.update=1      expect g3.update_done, flag -> B
  3. boot per flag (= B)                  expect g3.slot=B version=2,
                                          then visor.rollback=1 -> flag -> A
  4. boot per flag (= A)                  expect g3.slot=A version=1

Exit 0/1/2 per the house contract. Writes build/metrics-g3.json.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(ROOT, "build")
G2_IMG = os.path.join(ROOT, "mkosi", "visor-g2.img")
G3_IMG = os.path.join(BUILD, "visor-g3.img")
KERNEL = "/tmp/visor-vmlinuz"
INITRD = "/tmp/visor-initrd"

SLOT_PART = {"A": "/dev/sda1", "B": "/dev/sda2"}
BOOT_TIMEOUT = 900


def log(msg: str) -> None:
    print(f"[gate-g3] {msg}", flush=True)


def read_flag(offset: int) -> str:
    with open(G3_IMG, "rb") as f:
        f.seek(offset)
        b = f.read(1)
    return b.decode("ascii", "replace")


def boot(slot: str, extra: str, tag: str) -> dict:
    log_path = os.path.join(BUILD, f"g3-{tag}.log")
    append = (f"root={SLOT_PART[slot]} rw console=ttyS0 visor.test=1 "
              f"{extra}").strip()
    cmd = ["timeout", str(BOOT_TIMEOUT), "qemu-system-x86_64",
           "-machine", "q35", "-m", "2048", "-smp", "2", "-accel", "tcg",
           "-kernel", KERNEL, "-initrd", INITRD, "-append", append,
           "-drive", f"file={G3_IMG},format=raw",
           "-display", "none", "-monitor", "none",
           "-serial", f"file:{log_path}", "-no-reboot"]
    subprocess.run(cmd, cwd=ROOT)
    with open(log_path, errors="replace") as f:
        text = f.read()
    out = {"log": log_path}
    for key, pat in (("slot", r"g3\.slot=(\w)"),
                     ("version", r"g3\.version=(\d+)")):
        m = None
        ms = list(__import__("re").finditer(pat, text))
        if ms:
            m = ms[-1].group(1)
        out[key] = m
    for marker in ("g3.data_ntfs ok", "g3.update_done", "g3.rollback_done",
                   "VISOR G2 HARDENING PASS"):
        out[marker] = marker in text
    out["powered_off"] = "Power down" in text or "VISOR G2 READY" in text
    return out


def main() -> int:
    for p in (G2_IMG, KERNEL, INITRD):
        if not os.path.exists(p):
            print(f"gate_g3: missing {p} (run the G2 build steps first)",
                  file=sys.stderr)
            return 2

    log("building appliance disk from G2 image ...")
    r = subprocess.run([sys.executable,
                        os.path.join(ROOT, "scripts", "mk_appliance.py"),
                        G2_IMG, G3_IMG], cwd=ROOT)
    if r.returncode != 0:
        return 2
    with open(os.path.join(BUILD, "g3-layout.json")) as f:
        layout = json.load(f)
    off = layout["flag_offset_bytes"]

    steps = {}
    failures = []

    # 1. factory boot: slot A, version 1, data partition NTFS
    steps["boot_a"] = boot("A", "", "boot-a")
    b = steps["boot_a"]
    if not (b["slot"] == "A" and b["version"] == "1"):
        failures.append(f"boot A: slot={b['slot']} version={b['version']}")
    if not b["g3.data_ntfs ok"]:
        failures.append("boot A: data partition not NTFS")
    if not b["VISOR G2 HARDENING PASS"]:
        failures.append("boot A: hardening posture failed")

    # 2. update from A -> flag B
    steps["update"] = boot("A", "visor.update=1", "update")
    if not steps["update"]["g3.update_done"]:
        failures.append("update run: g3.update_done missing")
    flag_after_update = read_flag(off)
    if flag_after_update != "B":
        failures.append(f"update run: flag is {flag_after_update!r}, want 'B'")

    # 3. follow the flag (B); verify version bump; roll back
    if flag_after_update == "B":
        steps["boot_b"] = boot("B", "visor.rollback=1", "boot-b")
        b = steps["boot_b"]
        if not (b["slot"] == "B" and b["version"] == "2"):
            failures.append(f"boot B: slot={b['slot']} version={b['version']}")
        if not b["g3.rollback_done"]:
            failures.append("boot B: g3.rollback_done missing")
    else:
        steps["boot_b"] = {"skipped": True}

    flag_after_rollback = read_flag(off)
    if flag_after_rollback != "A":
        failures.append(f"rollback: flag is {flag_after_rollback!r}, want 'A'")

    # 4. follow the flag (A); factory state restored
    if flag_after_rollback == "A":
        steps["boot_a2"] = boot("A", "", "boot-a2")
        b = steps["boot_a2"]
        if not (b["slot"] == "A" and b["version"] == "1"):
            failures.append(f"boot A2: slot={b['slot']} version={b['version']}")
    else:
        steps["boot_a2"] = {"skipped": True}

    summary = {
        "flag_after_update": flag_after_update,
        "flag_after_rollback": flag_after_rollback,
        "steps": {k: {kk: vv for kk, vv in v.items() if kk != "log"}
                  for k, v in steps.items()},
    }
    with open(os.path.join(BUILD, "metrics-g3.json"), "w") as f:
        json.dump(summary, f, indent=2)
        f.write("\n")

    if failures:
        for x in failures:
            print(f"gate_g3: FAIL — {x}", file=sys.stderr)
        return 2
    log(f"cycle complete: A(v1) -> update -> B(v2) -> rollback -> A(v1)")
    print("GATE G3: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
