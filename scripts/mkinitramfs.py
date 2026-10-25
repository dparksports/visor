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
# visor boot leg init — busybox fallback (marker contract v1 + G1 block v1.1).
# PARITY RULE: must print a byte-identical G1 block to the Rust init for the
# same kernel/cmdline; test/gate_g1.py enforces it.
/bin/busybox --install -s /bin
/bin/busybox mkdir -p /proc /sys /dev /sys/kernel/security
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
/bin/busybox mount -t devtmpfs dev /dev 2>/dev/null || true
/bin/busybox mount -t securityfs none /sys/kernel/security 2>/dev/null || true

up=$(/bin/busybox cut -d' ' -f1 /proc/uptime)
mt=$(/bin/busybox awk '/^MemTotal:/ {print $2}' /proc/meminfo)
ma=$(/bin/busybox awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
echo "VISOR BOOT OK"
echo "uptime=$up"
echo "mem_total_kb=$mt"
echo "mem_available_kb=$ma"

FAIL=0
echo "VISOR G1 BEGIN"
echo "kernel=$(/bin/busybox cat /proc/sys/kernel/osrelease 2>/dev/null)"

# 1. cmdline presence
if /bin/busybox grep -q 'lockdown=confidentiality' /proc/cmdline; then
  echo "cmdline_lockdown ok"
else
  echo "cmdline_lockdown missing"; FAIL=1
fi

# 2. lockdown LSM state
lock=$(/bin/busybox cat /sys/kernel/security/lockdown 2>/dev/null | \\
       /bin/busybox sed 's/.*\\[\\([^][]*\\)\\].*/\\1/')
if [ "$lock" = "confidentiality" ]; then
  echo "lockdown=$lock ok"
elif [ -z "$lock" ]; then
  echo "lockdown=none fail"; FAIL=1
else
  echo "lockdown=$lock fail"; FAIL=1
fi

# 3. numeric sysctls, ratchet-only. args: path name want ge optional
sys_num() {
  p=$1; name=$2; want=$3; ge=$4; opt=$5
  if [ ! -f "$p" ]; then
    if [ "$opt" = 1 ]; then echo "sysctl.$name absent"; return; fi
    echo "sysctl.$name=$want fail"; FAIL=1; return
  fi
  cur=$(/bin/busybox cat "$p" 2>/dev/null)
  case "$cur" in ''|*[!0-9]*) echo "sysctl.$name=$want fail"; FAIL=1; return;; esac
  if [ "$ge" = 1 ]; then [ "$cur" -ge "$want" ] && { echo "sysctl.$name=$want ok"; return; }
  else [ "$cur" -eq "$want" ] && { echo "sysctl.$name=$want ok"; return; }; fi
  /bin/busybox echo "$want" > "$p" 2>/dev/null
  cur=$(/bin/busybox cat "$p" 2>/dev/null)
  if [ "$ge" = 1 ]; then [ "$cur" -ge "$want" ] && { echo "sysctl.$name=$want ok"; return; } || true
  else [ "$cur" -eq "$want" ] && { echo "sysctl.$name=$want ok"; return; } || true; fi
  echo "sysctl.$name=$want fail"; FAIL=1
}
sys_num /proc/sys/kernel/kptr_restrict kptr_restrict 2 0 0
sys_num /proc/sys/kernel/dmesg_restrict dmesg_restrict 1 0 0
sys_num /proc/sys/kernel/perf_event_paranoid perf_event_paranoid 3 1 0
sys_num /proc/sys/kernel/unprivileged_bpf_disabled unprivileged_bpf_disabled 1 0 0
sys_num /proc/sys/kernel/unprivileged_userns_clone unprivileged_userns_clone 0 0 1
sys_num /proc/sys/user/max_user_namespaces max_user_namespaces 0 0 0
sys_num /proc/sys/kernel/kexec_load_disabled kexec_load_disabled 1 0 1
sys_num /proc/sys/kernel/randomize_va_space randomize_va_space 2 0 0
sys_num /proc/sys/fs/suid_dumpable suid_dumpable 0 0 0

# 4. core_pattern: string knob
cp=$(/bin/busybox cat /proc/sys/kernel/core_pattern 2>/dev/null)
if [ "$cp" != "|/bin/false" ]; then
  /bin/busybox echo "|/bin/false" > /proc/sys/kernel/core_pattern 2>/dev/null
  cp=$(/bin/busybox cat /proc/sys/kernel/core_pattern 2>/dev/null)
fi
if [ "$cp" = "|/bin/false" ]; then
  echo "sysctl.core_pattern=|/bin/false ok"
else
  echo "sysctl.core_pattern=|/bin/false fail"; FAIL=1
fi

# 5. modules_disabled: one-way door
mdp=/proc/sys/kernel/modules_disabled
if [ ! -f "$mdp" ]; then
  echo "modules_disabled absent"
else
  /bin/busybox echo 1 > "$mdp" 2>/dev/null
  mv=$(/bin/busybox cat "$mdp" 2>/dev/null)
  unlocked=0
  /bin/busybox echo 0 > "$mdp" 2>/dev/null && unlocked=1
  if [ "$mv" = 1 ] && [ "$unlocked" = 0 ]; then
    echo "modules_disabled=1 locked"
  else
    echo "modules_disabled=1 fail"; FAIL=1
  fi
fi

# 6. network posture
r=$(/bin/busybox awk 'FNR>1 && NF>0 {n++} END{print n+0}' /proc/net/route 2>/dev/null)
if [ "$r" = 0 ]; then echo "net.routes=0 ok"; else echo "net.routes=$r fail"; FAIL=1; fi
l=$(/bin/busybox awk 'FNR>1 && NF>3 {n++} END{print n+0}' /proc/net/tcp /proc/net/tcp6 2>/dev/null)
if [ "$l" = 0 ]; then echo "net.listeners=0 ok"; else echo "net.listeners=$l fail"; FAIL=1; fi

if [ "$FAIL" = 0 ]; then
  echo "VISOR G1 HARDENING PASS"
else
  echo "VISOR G1 HARDENING FAIL"
fi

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
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--init", choices=["auto", "rust", "sh"], default="auto",
                    help="which init becomes /init (auto: rust if build/init exists)")
    ap.add_argument("--out", default=OUT, help="output cpio.gz path")
    args = ap.parse_args()

    if not os.path.exists(ROOTFS):
        raise SystemExit(f"missing {ROOTFS} — run fetch_assets.py first")
    os.makedirs(BUILD, exist_ok=True)
    cpio = Cpio()
    cpio.dir("dev")
    cpio.dir("proc")
    cpio.dir("sys")
    cpio.dir("tmp")
    n = rootfs_entries(cpio)

    rust_available = os.path.exists(RUST_INIT) and os.path.getsize(RUST_INIT) > 10_000
    use_rust = (args.init == "rust") or (args.init == "auto" and rust_available)
    if args.init == "rust" and not rust_available:
        raise SystemExit("--init rust but build/init missing — cargo build first")

    if use_rust:
        with open(RUST_INIT, "rb") as f:
            cpio.file("init", f.read(), exe=True)
        cpio.file("sbin/visor-init-sh", INIT_SH.encode(), exe=True)
        log("init: Rust static binary (busybox sh fallback installed)")
    else:
        cpio.file("init", INIT_SH.encode(), exe=True)
        log("init: busybox sh script")

    blob = cpio.finish()
    with gzip.GzipFile(args.out, "wb", compresslevel=9, mtime=0) as g:
        g.write(blob)
    log(f"wrote {args.out} ({os.path.getsize(args.out)//1024} KiB, {n} rootfs entries)")


if __name__ == "__main__":
    main()
