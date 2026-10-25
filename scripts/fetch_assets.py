#!/usr/bin/env python3
"""Fetch boot-leg assets: a Debian kernel (vmlinuz) and an Alpine minirootfs.

Windows-host-friendly: .deb extraction (ar + tar.xz) and cpio packing are done
in pure stdlib Python so the rig needs no binutils. Idempotent: skips files
that already exist with the right size.

Usage:
  python scripts/fetch_assets.py kernel   # -> build/vmlinuz
  python scripts/fetch_assets.py rootfs   # -> build/alpine-minirootfs.tar.gz
  python scripts/fetch_assets.py all
"""
import os
import re
import sys
import tarfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(ROOT, "build")

DEBIAN_POOL = "https://deb.debian.org/debian/pool/main/l/linux/"
ALPINE_REL = "https://dl-cdn.alpinelinux.org/alpine/latest-stable/releases/x86_64/"

KERNEL_OUT = os.path.join(BUILD, "vmlinuz")
ROOTFS_OUT = os.path.join(BUILD, "alpine-minirootfs.tar.gz")


def log(msg: str) -> None:
    print(f"[fetch] {msg}", flush=True)


def listing(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "visorOS/0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def download(url: str, dest: str) -> None:
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": "visorOS/0"})
    with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total:
                pct = 100 * done // total
                if pct % 10 == 0:
                    log(f"  {os.path.basename(dest)} {pct}% ({done//1<<20 if False else done//1048576}/{total//1048576} MiB)")
    os.replace(tmp, dest)
    log(f"  downloaded {dest} ({done//1048576} MiB)")


def pick_kernel() -> str:
    """Latest plain linux-image-<ver>-amd64 deb in the pool."""
    html = listing(DEBIAN_POOL)
    pat = re.compile(
        r"(linux-image-\d+\.\d+\.\d+-\d+-amd64(?:-unsigned)?_[^\"'?]*?_amd64\.deb)"
    )
    names = sorted(set(pat.findall(html)))
    plain = [n for n in names if not re.search(r"-dbg|-rt-|-cloud-", n)]
    if not plain:
        raise SystemExit("no kernel debs found in pool listing")
    best = max(plain, key=lambda n: [int(x) for x in re.findall(r"\d+", n)[:6]])
    return DEBIAN_POOL + best


def ar_extract_member(ar_bytes: bytes, member: str) -> bytes:
    """Extract one member from a Debian .deb (ar archive)."""
    if ar_bytes[:8] != b"!<arch>\n":
        raise SystemExit("not an ar archive")
    off = 8
    while off + 60 <= len(ar_bytes):
        hdr = ar_bytes[off:off + 60]
        name = hdr[0:16].decode().rstrip()
        size = int(hdr[48:58].decode().strip())
        body = ar_bytes[off + 60: off + 60 + size]
        # Debian stores names as "name/" in the header
        if name.rstrip("/") == member:
            return body
        off += 60 + size + (size & 1)
    raise SystemExit(f"member {member} not found in deb")


def fetch_kernel() -> None:
    if os.path.exists(KERNEL_OUT) and os.path.getsize(KERNEL_OUT) > 1 << 20:
        log(f"kernel already present: {KERNEL_OUT}")
        return
    os.makedirs(BUILD, exist_ok=True)
    url = pick_kernel()
    log(f"kernel: {url}")
    deb_path = os.path.join(BUILD, "kernel.deb")
    download(url, deb_path)
    with open(deb_path, "rb") as f:
        data = f.read()
    log("extracting data.tar.xz from deb ...")
    tar_xz = ar_extract_member(data, "data.tar.xz")
    import io
    with tarfile.open(fileobj=io.BytesIO(tar_xz), mode="r:xz") as tf:
        for m in tf.getmembers():
            if m.name.endswith("/boot/vmlinuz-") or re.search(r"/boot/vmlinuz-\d", m.name):
                if not m.isfile():
                    continue
                fobj = tf.extractfile(m)
                with open(KERNEL_OUT, "wb") as out:
                    out.write(fobj.read())
                log(f"extracted {m.name} -> {KERNEL_OUT} "
                    f"({os.path.getsize(KERNEL_OUT)//1048576} MiB)")
                return
    raise SystemExit("vmlinuz not found inside deb")


def fetch_rootfs() -> None:
    if os.path.exists(ROOTFS_OUT) and os.path.getsize(ROOTFS_OUT) > 1 << 20:
        log(f"rootfs already present: {ROOTFS_OUT}")
        return
    os.makedirs(BUILD, exist_ok=True)
    html = listing(ALPINE_REL)
    names = sorted(set(re.findall(r"alpine-minirootfs-[\d.]+-x86_64\.tar\.gz", html)))
    if not names:
        raise SystemExit("no minirootfs found in alpine listing")
    url = ALPINE_REL + names[-1]
    log(f"rootfs: {url}")
    download(url, ROOTFS_OUT)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    if what in ("kernel", "all"):
        fetch_kernel()
    if what in ("rootfs", "all"):
        fetch_rootfs()
    log("done.")
