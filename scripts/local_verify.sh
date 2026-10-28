#!/bin/sh
# local_verify.sh — the local-CI witness for a built appliance image.
# Three phases, all on this machine's QEMU:
#   1. MARKER BOOT: visor.test=1 + visor.brokertest=1, one boot, all the
#      CI-required markers (g2.*, g5.*, g6.*) grepped off the serial log.
#      The guest powers itself off (test mode); -no-reboot ends QEMU.
#   2. LIVE-SMOKE: product-mode boot via scripts/live_smoke.py — desktop,
#      taskbar with modules + Start pill, welcome card, one key closes it.
#   3. UEFI SELF-BOOT (it8): OVMF -> systemd-boot -> UKI -> kernel, no
#      -kernel — the product posture; test mode baked in the UKI powers
#      itself off. Green only when all three pass.
#
# Usage: scripts/local_verify.sh [artifact-stem]   (default: local)
#   i.e. build/session/local-visor-g2.img, local-vmlinuz, local-initrd
#       or: scripts/local_verify.sh "" to use the rig's grafted set
#       (visor-g2.img, vmlinuz, initrd)
set -u
cd "$(dirname "$0")/.."
STEM="${1:-local}"
S=build/session
if [ -z "$STEM" ]; then
  IMG="$S/visor-g2.img"; KER="$S/vmlinuz"; IRD="$S/initrd"
else
  IMG="$S/$STEM-visor-g2.img"; KER="$S/$STEM-vmlinuz"; IRD="$S/$STEM-initrd"
fi
for f in "$IMG" "$KER" "$IRD"; do
  [ -f "$f" ] || { echo "local_verify: missing $f" >&2; exit 2; }
done

QEMU=$(command -v qemu-system-x86_64 || true)
[ -n "$QEMU" ] || QEMU=$HOME/scoop/apps/qemu/current/qemu-system-x86_64.exe
[ -x "$QEMU" ] || { echo "qemu not found" >&2; exit 2; }
LOG=build/local-verify-serial.log
PY=python3; "$PY" -c "import sys" >/dev/null 2>&1 || PY=python

# ---- phase 1: marker boot (test mode powers the guest off) -------------
echo "== phase 1: marker boot =="
# it8: the ESP owns p1, root is p2 — PARTLABEL ends the device-number class
MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*" \
"$QEMU" -machine q35 -m 2048 -smp 2 -accel whpx -accel tcg -no-reboot \
  -kernel "$KER" -initrd "$IRD" \
  -append "root=PARTLABEL=root-x86-64 rw console=ttyS0 visor.test=1 visor.brokertest=1" \
  -drive "file=$IMG,format=raw,snapshot=on" \
  -display none -monitor none -serial "file:$LOG" -net none
echo "serial: $(wc -c <"$LOG") bytes"
ok=1
for m in "VISOR G2 USERSPACE READY" "g2.firefox_policy ok" \
         "g2.nft_default_drop ok" "g2.loginbin ok" "g2.compositor ok" \
         "g2.waybar ok" "g2.autostart ok" "g2.screenshot ok" \
         "g5.three_beats ok" "g5.chain_ok" \
         "g6.review ok" "g6.perms ok" "g6.loop ok" "g6.timeline ok" \
         "g6.consent ok" "g6.kill ok" "g6.egress ok" "g6.vm ok" \
         "g6.store ok" "g6.discover ok" "g6.egressd ok" \
         "VISOR G2 HARDENING PASS" "VISOR G2 READY"; do
  grep -aq "$m" "$LOG" || { echo "MISSING: $m"; ok=0; }
done
# memory budget: the gate emits raw counters; CI computes the budget here
IN_USE=$(( ($(grep -ao 'mem_total_kb=[0-9]*' "$LOG" | head -1 | cut -d= -f2) -
            $(grep -ao 'mem_available_kb=[0-9]*' "$LOG" | head -1 | cut -d= -f2)) / 1024 ))
echo "in-use: ${IN_USE} MiB (budget 512)"
[ "$IN_USE" -lt 512 ] || { echo "MEMORY BUDGET EXCEEDED"; ok=0; }
[ "$ok" = 1 ] && echo "MARKER BOOT: PASS" || { echo "MARKER BOOT: FAIL"; exit 1; }

# ---- phase 2: live-smoke (product mode, pixel-witnessed) ----------------
echo "== phase 2: live smoke =="
"$PY" scripts/live_smoke.py \
  --img "$IMG" --kernel "$KER" --initrd "$IRD" \
  --accel whpx:tcg --monitor-telnet 4449 \
  --out build/local-verify-live || exit 1

# ---- phase 3: UEFI self-boot (firmware -> sd-boot -> UKI -> kernel) -----
# it8: the product posture — the disk boots ITSELF, no -kernel. The UKI's
# baked cmdline runs test mode, so the guest runs the gates and powers
# itself off. OVMF pair staged from the builder VM (no x86_64 vars file
# ships with scoop's qemu).
echo "== phase 3: UEFI self-boot =="
OVMF_DIR=build/ovmf
if [ ! -f "$OVMF_DIR/OVMF_CODE_4M.fd" ] || [ ! -f "$OVMF_DIR/OVMF_VARS_4M.fd" ]; then
  wsl.exe -d visor-ci -u root -e sh -c \
    "mkdir -p '$PWD'/$OVMF_DIR 2>/dev/null; cp /usr/share/OVMF/OVMF_CODE_4M.fd /usr/share/OVMF/OVMF_VARS_4M.fd '$PWD'/$OVMF_DIR/" \
    || { echo "local_verify: OVMF pair missing and copy from visor-ci failed"; exit 2; }
fi
cp "$OVMF_DIR/OVMF_VARS_4M.fd" build/session/uefi-vars.fd
ULOG=build/local-verify-uefi.log
MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*" \
"$QEMU" -machine q35 -m 2048 -smp 2 -accel whpx -accel tcg -no-reboot \
  -drive if=pflash,format=raw,readonly=on,file="$OVMF_DIR/OVMF_CODE_4M.fd" \
  -drive if=pflash,format=raw,file=build/session/uefi-vars.fd \
  -drive "file=$IMG,format=raw,snapshot=on" \
  -display none -monitor none -serial "file:$ULOG" -net none || true
uok=1
for m in "Linux version" "VISOR G2 HARDENING PASS" "VISOR G2 READY" "g6.egressd ok" "reboot: Power down"; do
  grep -aq "$m" "$ULOG" || { echo "UEFI: MISSING: $m"; uok=0; }
done
[ "$uok" = 1 ] && echo "UEFI SELF-BOOT: PASS" || { echo "UEFI SELF-BOOT: FAIL"; exit 1; }

echo "LOCAL VERIFY: PASS — markers green, live desktop witnessed, UEFI self-boot witnessed"
