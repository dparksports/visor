#!/bin/sh
# rig_session.sh — boot visorOS graphically, live, in QEMU on the rig.
#
# The CI image boots to a real desktop when the visor.test flag is absent:
# no g2check, no poweroff — autologin on tty1 execs labwc (see the skel
# .profile). This launcher fetches the image + boot assets from the latest
# green CI run and starts that session. Until the bootloader story (G3.1)
# lands, live boots use the extracted kernel via -kernel — same rootfs,
# our cmdline, no test flag.
#
#   rig_session.sh up        download assets (if needed) + boot, windowed
#   rig_session.sh up --headless   no display (monitor + screendumps only)
#   rig_session.sh up --persist    boot RW instead of -snapshot (default
#                                  discards writes on poweroff)
#   rig_session.sh shot [PNG]      screendump via the QEMU monitor
#   rig_session.sh down            clean ACPI powerdown via the monitor
#
# Session state lives in build/session/: visor-g2.img (never mutated
# unless --persist), vmlinuz, initrd, serial.log, monitor on 127.0.0.1:4444.
# Exit codes: 0 ok, 1 usage, 2 failure.
set -u
cd "$(dirname "$0")/.."
SESS=build/session
MONPORT=4444

PY=python3; "$PY" -c "import sys" >/dev/null 2>&1 || PY=python

QEMU=$(command -v qemu-system-x86_64 || true)
[ -n "$QEMU" ] || QEMU=$HOME/scoop/apps/qemu/current/qemu-system-x86_64.exe
[ -x "$QEMU" ] || { echo "qemu-system-x86_64 not found (PATH or ~/scoop/apps/qemu/current)" >&2; exit 2; }

usage() { sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; return 1; }

fetch_release() {
  # rolling GitHub Release (published by scripts/publish_release.sh) —
  # release assets skip the Actions artifact quota, so this channel
  # survives CI outages and billing blocks
  command -v gh >/dev/null 2>&1 || return 1
  rm -rf "$SESS/release"; mkdir -p "$SESS/release"
  gh release download rig-latest -D "$SESS/release" --clobber >/dev/null 2>&1 || return 1
  imggz=$(find "$SESS/release" -name '*visor-g2.img.gz' | head -1)
  [ -n "$imggz" ] || return 1
  echo "assembling image from release assets..."
  gzip -dc "$imggz" > "$SESS/visor-g2.img" || return 1
  vk=$(find "$SESS/release" -name '*vmlinuz' | head -1)
  ir=$(find "$SESS/release" -name '*initrd' | head -1)
  [ -n "$vk" ] && [ -n "$ir" ] && mv "$vk" "$SESS/vmlinuz" && mv "$ir" "$SESS/initrd"
  rm -rf "$SESS/release"
}

fetch_assets() {
  mkdir -p "$SESS"
  if [ -f "$SESS/visor-g2.img" ] && [ -f "$SESS/vmlinuz" ] && [ -f "$SESS/initrd" ]; then
    echo "assets present in $SESS (delete to re-fetch)"
    return 0
  fi
  echo "trying the rig-latest release (quota-immune channel)..."
  fetch_release && { echo "release assets ready"; ls -la "$SESS" | tail -4; return 0; }
  echo "no usable release - falling back to the latest green CI run"
  RUN=$(gh run list --workflow visor.yml --branch main --status success \
          --limit 1 --json databaseId --jq '.[0].databaseId') \
    || { echo "gh failed" >&2; exit 2; }
  [ -n "${RUN:-}" ] || { echo "no green run found" >&2; exit 2; }
  gh run download "$RUN" -n appliance-image-img -D "$SESS/img" || exit 2
  gh run download "$RUN" -n boot-assets -D "$SESS/boot" || exit 2
  img=$(find "$SESS/img" -name 'visor-g2.img' | head -1)
  vk=$(find "$SESS/boot" -name 'visor-vmlinuz' -o -name 'vmlinuz*' | head -1)
  ir=$(find "$SESS/boot" -name 'visor-initrd' -o -name 'initrd*' | head -1)
  [ -n "$img" ] && [ -n "$vk" ] && [ -n "$ir" ] \
    || { echo "artifact incomplete (img=$img vk=$vk ir=$ir)" >&2; exit 2; }
  mv "$img" "$SESS/visor-g2.img"
  mv "$vk" "$SESS/vmlinuz"
  mv "$ir" "$SESS/initrd"
  rm -rf "$SESS/img" "$SESS/boot"
  echo "assets ready: $(ls -la "$SESS" | tail -4)"
}

mon() {  # send one monitor command over the telnet monitor; hold the
         # connection open — QEMU executes the line only after the echo
         # stream settles (closing instantly drops it, rehearsal find #2)
  "$PY" - "$MONPORT" "$1" <<'PYEOF'
import socket, sys, time
port, cmd = int(sys.argv[1]), sys.argv[2]
s = socket.create_connection(("127.0.0.1", port), timeout=5)
s.sendall((cmd + "\n").encode())
time.sleep(1.5)
try:
    s.settimeout(1)
    s.recv(65536)
except socket.timeout:
    pass
s.close()
PYEOF
}

shot() {
  out=${1:-$SESS/session.png}
  ppm=$SESS/shot.ppm
  rm -f "$ppm"
  # inline (not via mon()): the function-in-subshell heredoc form silently
  # no-ops under Git Bash — the identical inline body is proven (find #3)
  (cd "$SESS" && "$PY" - "$MONPORT" <<'PYEOF'
import socket, sys, time
port = int(sys.argv[1])
s = socket.create_connection(("127.0.0.1", port), timeout=5)
s.sendall(b"screendump shot.ppm\n")
time.sleep(1.5)
try:
    s.settimeout(1)
    s.recv(65536)
except socket.timeout:
    pass
s.close()
PYEOF
  ) >/dev/null 2>&1
  i=0
  while [ $i -lt 10 ] && [ ! -f "$ppm" ]; do sleep 0.5; i=$((i + 1)); done
  [ -f "$ppm" ] || { echo "no screendump — is the session up?" >&2; return 2; }
  "$PY" - "$ppm" "$out" <<'PYEOF'
import struct, sys, zlib
# PPM (P6) -> PNG, pure stdlib: the evidence path must not need Pillow.
with open(sys.argv[1], "rb") as f:
    magic = f.readline().strip()
    if magic != b"P6":
        sys.exit(f"not a P6 pixmap: {magic!r}")
    line = f.readline()
    while line.startswith(b"#"):
        line = f.readline()
    w, h = (int(x) for x in line.split())
    maxv = int(f.readline())
    raw = f.read(w * h * 3)
def chunk(tag, data):
    c = struct.pack(">I", len(data)) + tag + data
    return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
scan = b"".join(
    b"\x00" + raw[y * w * 3:(y + 1) * w * 3] for y in range(h))
png = (b"\x89PNG\r\n\x1a\n"
       + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
       + chunk(b"IDAT", zlib.compress(scan, 6))
       + chunk(b"IEND", b""))
with open(sys.argv[2], "wb") as f:
    f.write(png)
print(f"{sys.argv[2]}: {w}x{h}")
PYEOF
}

cmd=${1:-}; shift || true
case "$cmd" in
  up)
    HEADLESS=0; PERSIST=0
    for a in "$@"; do
      case "$a" in
        --headless) HEADLESS=1 ;;
        --persist)  PERSIST=1 ;;
        *) usage; exit 1 ;;
      esac
    done
    fetch_assets || exit 2
    DISP="-display sdl"
    [ "$HEADLESS" = 1 ] && DISP="-display none"
    echo "booting visorOS live (no visor.test flag — desktop session, no poweroff)"
    echo "serial: $SESS/serial.log   monitor: telnet 127.0.0.1:$MONPORT"
    echo "stop cleanly: scripts/rig_session.sh down"
    # MSYS path conversion mangles root=PARTLABEL=... inside -append when
    # qemu is exec'd from Git Bash (rehearsal find #1) — suppress it for
    # this exec; every path we pass is relative to $SESS, qemu's cwd.
    # (boot_test.py never hit this: python subprocess list-args bypass
    # the shell entirely.)
    # it8: the ESP owns p1, root is p2 — PARTLABEL ends the device-number
    # class (mkosi names the root partition root-x86-64).
    cd "$SESS" || exit 2
    MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*" \
    exec "$QEMU" -machine q35 -m 2048 -smp 2 \
      -accel whpx -accel tcg \
      -kernel vmlinuz -initrd initrd \
      -append "root=PARTLABEL=root-x86-64 rw console=tty0 console=ttyS0" \
      -drive "file=visor-g2.img,format=raw$( [ "$PERSIST" = 1 ] || echo ,snapshot=on )" \
      $DISP -vga virtio -usb -device usb-tablet \
      -serial "file:serial.log" \
      -monitor "telnet:127.0.0.1:$MONPORT,server,nowait" \
      -net none
    ;;
  shot) shot "${1:-}" || exit 2 ;;
  down) mon "$MONPORT" "system_powerdown" && echo "powerdown requested" ;;
  -h|--help|*) usage; exit 1 ;;
esac
