#!/usr/bin/env python3
"""Gate G1 — the hardening parity oracle.

Boots the leg twice — once with the Rust init, once with the busybox-sh
init — and enforces three things:

1. Both G1 blocks end in `VISOR G1 HARDENING PASS`.
2. The G1 blocks are byte-identical between the two implementations
   (two implementations, one contract — the harnessOS oracle pattern).
3. The v1 boot contract and budgets still hold in both runs.

Writes build/metrics-g1.json. Exit 0/1/2 per the house contract.
"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
BUILD = os.path.join(ROOT, "build")

# v1.1: 8 s (was 5 s) — shared-runner jitter (see gate_g0.py note + PROGRESS
# Day 1). The rig's 1.0 s hardened boot is the number the ladder defends.
BOOT_BUDGET_S = 8.0
IN_USE_BUDGET_MB = 120.0

G1_BEGIN = "VISOR G1 BEGIN"
G1_END_PASS = "VISOR G1 HARDENING PASS"


def sh(cmd: list) -> None:
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode != 0:
        raise SystemExit(f"gate_g1: `{cmd}` exit {r.returncode}")


def extract_block(log_path: str) -> list:
    """Lines from G1_BEGIN through the HARDENING verdict, inclusive."""
    with open(log_path, errors="replace") as f:
        lines = [l.rstrip("\r\n") for l in f]
    out = []
    started = False
    for l in lines:
        if l == G1_BEGIN:
            started = True
        if started:
            out.append(l)
            if l.startswith("VISOR G1 HARDENING"):
                return out
    return out


def v1_info(log_path: str) -> dict:
    with open(log_path, errors="replace") as f:
        text = f.read()
    up = re.search(r"uptime=([\d.]+)", text)
    mt = re.search(r"mem_total_kb=(\d+)", text)
    ma = re.search(r"mem_available_kb=(\d+)", text)
    return {
        "boot_ok": "VISOR BOOT OK" in text,
        "poweroff": "VISOR POWERING OFF" in text,
        "uptime_s": float(up.group(1)) if up else None,
        "in_use_mb": (int(mt.group(1)) - int(ma.group(1))) / 1024
        if mt and ma else None,
    }


def main() -> int:
    rust_init = os.path.join(BUILD, "init")
    if not os.path.exists(rust_init):
        print("gate_g1: build/init missing — cargo build the Rust init first",
              file=sys.stderr)
        return 2

    variants = {
        "rust": os.path.join(BUILD, "visor-initramfs-rust.cpio.gz"),
        "sh": os.path.join(BUILD, "visor-initramfs-sh.cpio.gz"),
    }
    sh([sys.executable, os.path.join(SCRIPTS, "mkinitramfs.py"),
        "--init", "rust", "--out", variants["rust"]])
    sh([sys.executable, os.path.join(SCRIPTS, "mkinitramfs.py"),
        "--init", "sh", "--out", variants["sh"]])

    results = {}
    for name, initrd in variants.items():
        log = os.path.join(BUILD, f"g1-{name}.log")
        metrics = os.path.join(BUILD, f"g1-{name}-metrics.json")
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "boot_test.py"),
                            "--initrd", initrd, "--log", log,
                            "--metrics", metrics], cwd=ROOT)
        if r.returncode != 0:
            print(f"gate_g1: boot FAILED for {name} init", file=sys.stderr)
            return 2
        results[name] = {
            "g1_block": extract_block(log),
            "v1": v1_info(log),
            "log": log,
        }

    failures = []
    summary = {"parity": None, "variants": {}}

    for name, res in results.items():
        block = res["g1_block"]
        verdict = block[-1] if block else "(no G1 block)"
        if verdict != G1_END_PASS:
            failures.append(f"{name}: G1 verdict is `{verdict}`")
        v1 = res["v1"]
        if not (v1["boot_ok"] and v1["poweroff"] and v1["uptime_s"] is not None):
            failures.append(f"{name}: v1 contract broken {v1}")
        elif v1["uptime_s"] > BOOT_BUDGET_S:
            failures.append(f"{name}: uptime {v1['uptime_s']}s > {BOOT_BUDGET_S}s")
        if v1["in_use_mb"] is not None and v1["in_use_mb"] > IN_USE_BUDGET_MB:
            failures.append(f"{name}: in-use {v1['in_use_mb']:.1f} MiB > budget")
        summary["variants"][name] = {
            "g1_verdict": verdict,
            "uptime_s": v1["uptime_s"],
            "in_use_mb": round(v1["in_use_mb"], 1) if v1["in_use_mb"] else None,
            "checks": len(block) - 2,  # minus BEGIN/verdict lines
        }

    rb, sb = results["rust"]["g1_block"], results["sh"]["g1_block"]
    summary["parity"] = "identical" if rb == sb else "DIVERGED"
    if rb != sb:
        failures.append("G1 blocks diverge between Rust and sh inits "
                        "(parity contract broken)")
        for i, (a, b) in enumerate(zip(rb, sb)):
            if a != b:
                failures.append(f"  first diff at line {i}: rust={a!r} sh={b!r}")
                break
        if len(rb) != len(sb):
            failures.append(f"  block lengths differ: rust {len(rb)} vs sh {len(sb)}")

    with open(os.path.join(BUILD, "metrics-g1.json"), "w") as f:
        json.dump(summary, f, indent=2)
        f.write("\n")

    if failures:
        for x in failures:
            print(f"gate_g1: FAIL — {x}", file=sys.stderr)
        return 2
    print(f"gate_g1: parity {summary['parity']} over "
          f"{summary['variants']['rust']['checks']} checks")
    for name in ("rust", "sh"):
        v = summary["variants"][name]
        print(f"gate_g1: {name}: {v['g1_verdict']}, uptime {v['uptime_s']}s, "
              f"in-use {v['in_use_mb']} MiB")
    print("GATE G1: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
