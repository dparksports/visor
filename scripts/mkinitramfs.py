#!/usr/bin/env python3
"""Build the visor boot-leg initramfs.

Transforms the Alpine minirootfs tarball directly into a cpio/newc archive
without extracting to disk (the rig is Windows: no symlink/mknod privileges,
no cpio binary). Adds /init — the Rust static binary if build/init exists,
otherwise a busybox sh script with the same marker contract.

Marker contract (consumed by boot_test.py — changing it is a protocol break):
  VISOR BOOT OK
  uptime=<seconds since kernel boot, from /proc/uptime>
  mem_total_kb=<...>
  mem_available_kb=<...>
  VISOR POWERING OFF

Output: build/visor-initramfs.cpio.gz
"""
import gzip
import io
import os
import struct
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(ROOT, "build")
ROOTFS = os.path.join(BUILD, "alpine-minirootfs.tar.gz")
RUST_INIT = os.path.join(BUILD, "init")
OUT = os.path.join(BUILD, "visor-initramfs.cpio.gz")

INIT_SH = """#!/bin/busybox sh
# visor boot leg init — busybox fallback (marker contract v1)
/bin/busybox --install -s /bin
/bin/busybox mkdir -p /proc /sys /dev
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs dev /dev 2>/dev/null || true

up=$(/bin/busybox cut -d' ' -f1 /proc/uptime)
mt=$(/bin/busybox awk '/^MemTotal:/ {print $2}' /proc/meminfo)
ma=$(/bin/busybox awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
echo "VISOR BOOT OK"
echo "uptime=$up"
echo "mem_total_kb=$mt"
echo "mem_available_kb=$ma"
echo "VISOR POWERING OFF"
/bin/busybox sync
/bin/busybox poweroff -f
"""


def log(msg: str) -> None:
    print(f"[mkinitramfs] {msg}", flush=True)


class Cpio:
    """cpio newc stream writer."""

    def __init__(self) -> None:
        self.buf = io.BytesIO()
        self._ino = 100

    def _next_ino(self) -> int:
        self._ino += 1
        return self._ino

    def _pad(self) -> None:
        while self.buf.tell() % 4:
            self.buf.write(b"\0")

    def entry(self, name: str, data: bytes, mode: int) -> None:
        ino = self._next_ino()
        nlink = 2 if (mode & 0o170000) == 0o040000 else 1
        nameb = name.encode()
        hdr = (
            b"070701"
            + b"%08X" % ino
            + b"%08X" % mode
            + b"%08X" % 0        # uid
            + b"%08X" % 0        # gid
            + b"%08X" % nlink
            + b"%08X" % 0        # mtime
            + b"%08X" % len(data)
            + b"%08X" % 0        # devmajor
            + b"%08X" % 0        # devminor
            + b"%08X" % 0        # rdevmajor
            + b"%08X" % 0        # rdevminor
            + b"%08X" % (len(nameb) + 1)
            + b"%08X" % 0        # check
        )
        assert len(hdr) == 110, len(hdr)
        self.buf.write(hdr + nameb + b"\0")
        self._pad()
        self.buf.write(data)
        self._pad()

    def dir(self, name: str) -> None:
        self.entry(name, b"", 0o040755)

    def file(self, name: str, data: bytes, exe: bool = False) -> None:
        self.entry(name, data, 0o100755 if exe else 0o100644)

    def symlink(self, name: str, target: str) -> None:
        self.entry(name, target.encode(), 0o120777)

    def finish(self) -> bytes:
        self.entry("TRAILER!!!", b"", 0)
        self._pad()
        return self.buf.getvalue()


def rootfs_entries(cpio: Cpio) -> int:
    """Stream Alpine tar members into the cpio archive. Returns file count."""
    n = 0
    with tarfile.open(ROOTFS, "r:gz") as tf:
        for m in tf:
            name = m.name.lstrip("./")
            if not name or name == ".":
                continue
            kind = "X" + str(m.type) if isinstance(m.type, int) else m.type
            t = m.type
            if t in (tarfile.CHRTYPE, tarfile.BLKTYPE):
                continue  # devtmpfs provides device nodes
            if t == tarfile.DIRTYPE:
                cpio.dir(name)
            elif t == tarfile.SYMTYPE:
                cpio.symlink(name, m.linkname)
            elif t in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.CONTTYPE):
                f = tf.extractfile(m)
                data = f.read() if f else b""
                cpio.file(name, data, exe=bool(m.mode & 0o111))
            elif t == tarfile.LNKTYPE:
                # hardlink -> duplicate as regular file (source seen earlier)
                try:
                    src = tf.getmember(m.linkname.lstrip("./"))
                    f = tf.extractfile(src)
                    data = f.read() if f else b""
                    cpio.file(name, data, exe=bool(src.mode & 0o111))
                except KeyError:
                    continue
            else:
                continue
            n += 1
    return n


def main() -> None:
    if not os.path.exists(ROOTFS):
        raise SystemExit(f"missing {ROOTFS} — run fetch_assets.py first")
    os.makedirs(BUILD, exist_ok=True)
    cpio = Cpio()
    cpio.dir("dev")
    cpio.dir("proc")
    cpio.dir("sys")
    cpio.dir("tmp")
    n = rootfs_entries(cpio)

    # /init: Rust static binary when present, else the busybox script.
    if os.path.exists(RUST_INIT) and os.path.getsize(RUST_INIT) > 10_000:
        with open(RUST_INIT, "rb") as f:
            cpio.file("init", f.read(), exe=True)
        cpio.file("sbin/visor-init-sh", INIT_SH.encode(), exe=True)
        log("init: Rust static binary (busybox sh fallback installed)")
    else:
        cpio.file("init", INIT_SH.encode(), exe=True)
        log("init: busybox sh script (no Rust binary at build/init)")

    blob = cpio.finish()
    with gzip.GzipFile(OUT, "wb", compresslevel=9, mtime=0) as g:
        g.write(blob)
    log(f"wrote {OUT} ({os.path.getsize(OUT)//1024} KiB, {n} rootfs entries)")


if __name__ == "__main__":
    main()
