#!/usr/bin/env python3
"""Build the G3 appliance disk from the G2 mkosi image (Linux/CI only).

Layout (GPT, 512-byte sectors):
  p1 root-A  : byte-identical copy of the G2 image's root partition
  p2 root-B  : same copy (both slots bootable from the factory)
  p3 data    : unformatted (firstboot formats it NTFS)
  p4 meta    : 1 MiB; byte 0 = active-slot flag 'A' (a real bootloader,
               or the CI gate playing that role, reads this byte)

No loop mounts, no root: sfdisk partitions a regular file and the partition
bytes are copied in pure Python. Writes build/g3-layout.json with the byte
offsets so the gate can read/flip the flag.

Usage: python3 scripts/mk_appliance.py [g2.img] [out.img]
"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(ROOT, "build")

SECTOR = 512
GAP = 2048                 # 1 MiB alignment gap
DATA_SECTORS = 512000      # 250 MiB data partition
META_SECTORS = 2048        # 1 MiB flag partition
CHUNK = 4 << 20

LINUX_TYPE = "0fc63daf-8483-4772-8e79-3d69d8477de4"
ROOT_X86_64_TYPE = "4f68bce3-e8cd-4db1-96e7-fbcaf984b709"  # Linux root x86-64
ESP_TYPE = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"
DATA_TYPE = "ebd0a0a2-b9e5-4433-87c0-68b6a7c99d6b"   # Windows basic data


def sh(cmd, **kw):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kw)


def parse_source_partitions(img: str) -> dict:
    out = sh(["sfdisk", "-d", img]).stdout
    parts = {}
    for line in out.splitlines():
        m = re.match(r"^\s*(\S+?)(\d+)\s*:\s*start=\s*(\d+),\s*size=\s*(\d+),"
                     r"\s*type=(\S+)", line)
        if m:
            parts[int(m.group(2))] = {
                "start": int(m.group(3)),
                "size": int(m.group(4)),
                # sfdisk -d appends ',' before the attrs column — strip it
                # or no type comparison ever matches (the it8 round-5 find)
                "type": m.group(5).rstrip(","),
            }
    if not parts:
        raise SystemExit(f"no partitions found in {img}:\n{out}")
    return parts


def find_root_partition(parts: dict) -> dict:
    """The root filesystem partition, by GPT type — never by number.

    it8: the source image carries an ESP (p1) + root (p2, type Linux root
    x86-64). Selecting p1 by number would copy the ESP into the A/B slots;
    selecting by type survives any future partition reshuffle.
    """
    for num in sorted(parts):
        if parts[num]["type"].lower() == ROOT_X86_64_TYPE:
            return parts[num]
    for num in sorted(parts):
        if parts[num]["type"].lower() == LINUX_TYPE:
            return parts[num]
    raise SystemExit("no Linux root partition found in source image "
                     f"(types: {[p['type'] for p in parts.values()]})")


def copy_range(src_file, dst_file, src_off: int, dst_off: int, length: int):
    src_file.seek(src_off)
    dst_file.seek(dst_off)
    remaining = length
    while remaining:
        buf = src_file.read(min(CHUNK, remaining))
        if not buf:
            raise SystemExit("short read copying partition bytes")
        dst_file.write(buf)
        remaining -= len(buf)


def main() -> int:
    src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "mkosi", "visor-g2.img")
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(BUILD, "visor-g3.img")
    os.makedirs(BUILD, exist_ok=True)

    parts = parse_source_partitions(src)
    root = find_root_partition(parts)
    root_bytes = root["size"] * SECTOR
    print(f"[mk-appliance] source root partition: start={root['start']} "
          f"size={root['size']} sectors ({root_bytes >> 20} MiB)")

    a_start = GAP
    b_start = a_start + root["size"] + GAP
    d_start = b_start + root["size"] + GAP
    m_start = d_start + DATA_SECTORS + GAP
    total = m_start + META_SECTORS + GAP

    script = "\n".join([
        "label: gpt",
        f"name=rootA, start={a_start}, size={root['size']}, type={LINUX_TYPE}",
        f"name=rootB, start={b_start}, size={root['size']}, type={LINUX_TYPE}",
        f"name=data,  start={d_start}, size={DATA_SECTORS}, type={DATA_TYPE}",
        f"name=meta,  start={m_start}, size={META_SECTORS}, type={LINUX_TYPE}",
        "",
    ])
    if os.path.exists(out):
        os.unlink(out)
    with open(out, "wb") as f:
        f.truncate(total * SECTOR)
    sh(["sfdisk", "--no-reread", "-q", out], input=script)
    print(f"[mk-appliance] GPT written: A@{a_start} B@{b_start} "
          f"data@{d_start} meta@{m_start} total={total * SECTOR >> 20} MiB")

    src_off = root["start"] * SECTOR
    with open(src, "rb") as s, open(out, "r+b") as d:
        print("[mk-appliance] copying root -> slot A ...")
        copy_range(s, d, src_off, a_start * SECTOR, root_bytes)
        print("[mk-appliance] copying root -> slot B ...")
        copy_range(s, d, src_off, b_start * SECTOR, root_bytes)
        # active-slot flag: 'A'
        d.seek(m_start * SECTOR)
        d.write(b"A")
        d.flush()
        os.fsync(d.fileno())

    layout = {
        "flag_offset_bytes": m_start * SECTOR,
        "slot_of_partition": {"1": "A", "2": "B"},
        "root_sectors": root["size"],
        "data_partition": 3,
        "meta_partition": 4,
        "total_bytes": total * SECTOR,
    }
    with open(os.path.join(BUILD, "g3-layout.json"), "w") as f:
        json.dump(layout, f, indent=2)
        f.write("\n")
    print(f"[mk-appliance] wrote {out} and build/g3-layout.json "
          f"(flag byte @ {layout['flag_offset_bytes']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
