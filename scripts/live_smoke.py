#!/usr/bin/env python3
"""live_smoke — the live-session smoke gate (the five-for-five gate).

Boots the built image PRODUCT-MODE (no visor.test): autologin on tty1,
the labwc session, waybar, and the first-run welcome card. None of that
path is visible to the in-guest gates — five live-only bugs shipped
green through CI before this gate existed (missing /bin/login, render
path regressions, PATH/exec environment, foot's connect-query race
closing the card, the blank taskbar). This gate watches the actual
screen, the way a human at the machine would:

  phase 1  the desktop is up: a white taskbar WITH module text, and the
           welcome card rendering (stable across two samples)
  phase 2  one injected keypress closes the card; the taskbar survives

Screendumps are taken over the QEMU monitor (HMP) — no guest involvement,
no marker files, snapshot mode so the image artifact stays pristine.

Run (CI defaults):  python3 scripts/live_smoke.py --out build/live
Exit: 0 pass, 1 fail (evidence PNGs + serial tail land in --out).
"""
import argparse
import os
import socket
import struct
import subprocess
import sys
import time
import zlib

DEF_IMG = "mkosi/visor-g2.img"
DEF_KERNEL = "/tmp/visor-vmlinuz"
DEF_INITRD = "/tmp/visor-initrd"


# ---------- PPM analysis (pure stdlib; the evidence path needs nothing) ----

def read_ppm(path):
    with open(path, "rb") as f:
        data = f.read()
    if not data.startswith(b"P6"):
        sys.exit(f"not a P6 pixmap: {path}")
    idx = 2
    dims = []
    while len(dims) < 3:
        while idx < len(data) and data[idx:idx + 1].isspace():
            idx += 1
        if data[idx:idx + 1] == b"#":
            while data[idx:idx + 1] not in (b"\n", b""):
                idx += 1
            continue
        start = idx
        while idx < len(data) and not data[idx:idx + 1].isspace():
            idx += 1
        dims.append(int(data[start:idx]))
    w, h, maxv = dims
    idx += 1
    return w, h, data[idx:idx + w * h * 3]


def analyze(w, h, px):
    """-> dict(bar_white_frac, bar_text_px, card_px, card_bbox, blue_left)"""
    # skip the bar's top rows: the 1px style.css border alone reads as
    # "dark" samples and would fake module text (calibration find).
    # Calibrated on real captures at step-2 sampling: blank bar ~66 dark
    # samples (border residue), rendered modules ~314 — threshold 150.
    bar_rows = range(max(0, h - 46), h - 5)
    white = dark = seen = 0
    blue = 0
    for y in bar_rows:
        for x in range(0, w, 2):
            i = (y * w + x) * 3
            s = px[i] + px[i + 1] + px[i + 2]
            seen += 1
            if s > 650:
                white += 1
            elif s < 300:
                dark += 1
            # the Start pill: accent #0067c0 lives at the bar's left end
            if x < 140 and px[i + 2] > px[i] + 40 and px[i + 2] > 80:
                blue += 1
    card = [(x, y) for y in range(30, h - 80, 2) for x in range(0, w, 2)
            if px[(y * w + x) * 3] + px[(y * w + x) * 3 + 1]
            + px[(y * w + x) * 3 + 2] > 450]
    bbox = None
    if card:
        xs = [p[0] for p in card]
        ys = [p[1] for p in card]
        bbox = (min(xs), min(ys), max(xs), max(ys))
    return {
        "bar_white_frac": white / max(seen, 1),
        "bar_text_px": dark,
        "card_px": len(card) * 4,   # sampled at 1/4 density
        "card_bbox": bbox,
        "blue_left": blue,
    }


def desktop_up(m):
    """taskbar rendered, carrying module text, and the Start pill present.
    blue_left calibrated on rig captures: the custom/start rename fix
    reads ~486 step-2 samples at the bar's left end; the broken state
    reads 0 (the only accent blue was the taskbar's active underline at
    screen center). Threshold 200."""
    return (m["bar_white_frac"] > 0.5 and m["bar_text_px"] > 150
            and m["blue_left"] > 200)


def card_shown(m):
    """welcome card rendered with real extent (not a stray artifact)"""
    b = m["card_bbox"]
    return (m["card_px"] > 3000 and b is not None
            and (b[2] - b[0]) > 300 and (b[3] - b[1]) > 200)


# ---------- monitor (HMP over a unix socket) + PNG evidence ---------------

class Mon:
    """HMP over a unix socket (CI default) or telnet (the windows rig —
    CPython does not expose AF_UNIX there)."""
    def __init__(self, sock_path=None, telnet_port=None, timeout=3):
        if telnet_port:
            self.s = socket.create_connection(("127.0.0.1", telnet_port),
                                              timeout=timeout)
        else:
            self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.s.settimeout(timeout)
            self.s.connect(sock_path)

    def cmd(self, line, settle=1.5):
        self.s.sendall((line + "\n").encode())
        time.sleep(settle)
        try:
            self.s.recv(65536)
        except socket.timeout:
            pass


def ppm_to_png(src, dst):
    w, h, raw = read_ppm(src)
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    scan = b"".join(b"\x00" + raw[y * w * 3:(y + 1) * w * 3] for y in range(h))
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(scan, 6))
           + chunk(b"IEND", b""))
    with open(dst, "wb") as f:
        f.write(png)


# ---------- the gate -------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--img", default=DEF_IMG)
    ap.add_argument("--kernel", default=DEF_KERNEL)
    ap.add_argument("--initrd", default=DEF_INITRD)
    ap.add_argument("--out", default="build/live")
    ap.add_argument("--boot-timeout", type=int, default=1080)
    ap.add_argument("--accel", default="kvm:tcg",
                    help="qemu accelerator list (windows rig: whpx:tcg)")
    ap.add_argument("--monitor-telnet", type=int, default=0, metavar="PORT",
                    help="HMP over telnet instead of a unix socket (rig)")
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    serial_log = os.path.join(args.out, "live-serial.log")
    sock = os.path.abspath(os.path.join(args.out, "monitor.sock"))
    for stale in (serial_log, sock):
        if os.path.exists(stale):
            os.remove(stale)

    if args.monitor_telnet:
        mon_spec = f"telnet:127.0.0.1:{args.monitor_telnet},server,nowait"
    else:
        mon_spec = f"unix:{sock},server,nowait"

    qemu = ["qemu-system-x86_64",
            "-machine", f"q35,accel={args.accel}", "-m", "2048", "-smp", "2",
            "-no-reboot",
            "-kernel", args.kernel, "-initrd", args.initrd,
            # product posture: no visor.test — the desktop session path.
            # it8: ESP owns p1, root is p2; PARTLABEL beats device numbers.
            "-append", "root=PARTLABEL=root-x86-64 rw console=tty0 console=ttyS0",
            "-drive", f"file={args.img},format=raw,snapshot=on",
            "-display", "none", "-vga", "virtio",
            "-serial", f"file:{serial_log}",
            "-monitor", mon_spec,
            "-net", "none"]
    print("[live-smoke] booting product-mode (desktop session, no test flag)")
    logf = open(os.path.join(args.out, "qemu.log"), "wb")
    proc = subprocess.Popen(qemu, stdout=logf, stderr=subprocess.STDOUT)

    def fail(msg):
        print(f"LIVE SMOKE: FAIL — {msg}")
        if proc.poll() is None:
            proc.kill()
        tail = ""
        if os.path.exists(serial_log):
            with open(serial_log, errors="replace") as f:
                tail = "".join(f.readlines()[-25:])
            print("=== serial tail ===")
            print(tail)
        return 1

    # wait for the monitor
    mon = None
    for _ in range(60):
        if proc.poll() is not None:
            return fail("qemu exited during boot")
        try:
            mon = Mon(sock, telnet_port=args.monitor_telnet or None)
            break
        except OSError:
            time.sleep(1)
    if mon is None:
        return fail("monitor never came up")

    shot_path = os.path.abspath(os.path.join(args.out, "shot.ppm"))
    n = 0

    def screendump():
        nonlocal n
        if os.path.exists(shot_path):
            os.remove(shot_path)
        mon.cmd(f"screendump {shot_path}")
        for _ in range(20):
            if os.path.exists(shot_path) and os.path.getsize(shot_path) > 100:
                break
            time.sleep(0.3)
        n += 1
        return shot_path

    deadline = time.time() + args.boot_timeout
    stable = 0
    m = None
    while time.time() < deadline:
        if proc.poll() is not None:
            return fail("qemu died before the desktop came up")
        screendump()
        if not os.path.exists(shot_path):
            time.sleep(5)
            continue
        w, h, px = read_ppm(shot_path)
        m = analyze(w, h, px)
        if n % 5 == 0:   # evidence cadence: a slow boot must not flood
            ppm_to_png(shot_path, os.path.join(args.out, f"live-{n:02d}.png"))
        up = desktop_up(m)
        card = card_shown(m)
        print(f"[live-smoke] t+{int(time.time() % 100000)} shot {n:02d}: "
              f"bar_white={m['bar_white_frac']:.2f} bar_text={m['bar_text_px']} "
              f"blue_left={m['blue_left']} "
              f"card_px={m['card_px']} bbox={m['card_bbox']} "
              f"-> desktop={'up' if up else 'waiting'} card={'shown' if card else 'no'}")
        if up and card:
            stable += 1
            if stable >= 2:      # two samples 3 s apart: not a flash
                ppm_to_png(shot_path,
                           os.path.join(args.out, "live-steady.png"))
                break
        else:
            stable = 0
        time.sleep(3)
    else:
        return fail(f"desktop/card never reached steady state "
                    f"(last: {m}); boot timeout {args.boot_timeout}s")

    print("[live-smoke] phase 2: one keypress closes the card")
    mon.cmd("sendkey spc", settle=0.5)
    time.sleep(4)
    screendump()
    w, h, px = read_ppm(shot_path)
    ppm_to_png(shot_path, os.path.join(args.out, "live-closed.png"))
    m2 = analyze(w, h, px)
    print(f"[live-smoke] after key: card_px={m2['card_px']} "
          f"bar_text={m2['bar_text_px']} bar_white={m2['bar_white_frac']:.2f}")
    if card_shown(m2):
        return fail("the card did not close on a keypress")
    # module text legitimately thins when the card's window leaves the
    # taskbar (rehearsal: 289 dark samples open -> 87 closed) — the
    # invariant is the bar itself; text presence is phase 1's business
    if m2["bar_white_frac"] < 0.5:
        return fail("taskbar degraded after the card closed")

    os.remove(sock) if os.path.exists(sock) else None
    proc.kill()
    print("LIVE SMOKE: PASS — desktop up, card rendered, one key closed it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
