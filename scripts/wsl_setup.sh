#!/bin/sh
# wsl_setup.sh — turn the staged WSL2 install into the local-CI builder.
# Runs on the WINDOWS side (Git Bash), after the post-install reboot.
# Idempotent: safe to re-run; each phase skips when already done.
#
# Prereqs (staged before the reboot, see PROGRESS Day 9):
#   - WSL2 framework installed (wsl --version works)
#   - build/wsl/debian-trixie.tar.gz   (docker library/debian:trixie layer)
#   - %UserProfile%\.wslconfig         (6GB/4cpu caps so the rig never starves)
#
# Usage:  scripts/wsl_setup.sh [repo-path]     (default: this checkout)
set -u
cd "$(dirname "$0")/.."
REPO=$(cd "${1:-$(pwd)}" && pwd)
DIST=visor-ci
VMDIR="C:\\wsl\\$DIST"
ROOTFS="build/wsl/debian-trixie.tar.gz"

export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*"

wslv=$(wsl.exe --version 2>/dev/null | tr -d '\0' | head -1)
echo "wsl: $wslv"
[ -n "$wslv" ] || { echo "WSL not installed yet - run the install + reboot first" >&2; exit 2; }

# 0. drop the default distro if the plain installer laid one down; it was
#    never launched, so its username wizard never ran (unregister is clean)
wsl.exe --list --quiet 2>/dev/null | tr -d '\0\r' | grep -qxi ubuntu \
  && { echo "unregistering never-launched default Ubuntu"; wsl.exe --unregister Ubuntu; }

# 1. import the builder distro as root (no OOBE, no Store)
if ! wsl.exe --list --quiet 2>/dev/null | tr -d '\0\r' | grep -qxi "$DIST"; then
  [ -f "$ROOTFS" ] || { echo "missing $ROOTFS (see PROGRESS for how it was fetched)" >&2; exit 2; }
  mkdir -p "/c/wsl/$DIST"
  WROOTFS=$(cygpath -w "$ROOTFS")
  wsl.exe --import "$DIST" "$VMDIR" "$WROOTFS" --version 2 \
    || { echo "import failed" >&2; exit 2; }
  echo "imported $DIST"
fi

run() { wsl.exe -d "$DIST" -u root -e sh -c "$1"; }

# 2. systemd on (mkosi's world needs it); applied on next VM start
if ! run 'grep -q "\[boot\]" /etc/wsl.conf 2>/dev/null'; then
  CFG=$(printf '[boot]\nsystemd=true\n\n[automount]\noptions=metadata\n' | base64 -w0)
  run "echo $CFG | base64 -d > /etc/wsl.conf" || exit 2
  wsl.exe --terminate "$DIST"; sleep 2
  echo "wsl.conf: systemd enabled"
fi

# 3. the CI build environment (visor.yml's appliance-image package list)
if ! run 'command -v mkosi >/dev/null 2>&1'; then
  run 'export DEBIAN_FRONTEND=noninteractive; apt-get update -qq' || exit 2
  run 'export DEBIAN_FRONTEND=noninteractive; apt-get install -y -qq mkosi ovmf qemu-utils git ca-certificates' || exit 2
  # per-package installs (same atomicity rule as CI: names drift by release)
  for p in systemd-boot-efi systemd-ukify ukify; do
    run "export DEBIAN_FRONTEND=noninteractive; apt-get install -y -qq $p" || true
  done
  echo "packages installed"
fi
echo "mkosi: $(run 'mkosi --version 2>/dev/null | head -1')"

# 4. the repo, cloned into the VM's own filesystem (drvfs is too slow and
#    too semantically weird for builds). Re-pull on re-run keeps it fresh.
# Git Bash reports MSYS paths (/c/...); the VM mounts the same drive at
# /mnt/c/... - translate once, use everywhere (the first run pasted them
# together and cloned from a doubled path)
case "$REPO" in
  /c/*) REPO_V="/mnt/c${REPO#/c}" ;;
  /d/*) REPO_V="/mnt/d${REPO#/d}" ;;
  *)    REPO_V="$REPO" ;;
esac
echo "repo (host): $REPO"
echo "repo (vm):   $REPO_V"
run "[ -d /root/visor/.git ] || git clone '$REPO_V' /root/visor" || exit 2
run "cd /root/visor && git remote set-url origin '$REPO_V' && git fetch -q origin && git reset -q --hard origin/main" || exit 2
echo "repo synced into $DIST"

# 5. build the appliance image (the CI choreography: exec bits, service
#    enablement, firstboot mask, then mkosi). Log inside the VM, copied out.
#    set -e inside: a failed chmod/ln must kill the build, not ship an
#    image whose services cannot execute (the it8 round-3 find, paid in a
#    silently broken image).
run 'cd /root/visor && sh -c "
  set -eo pipefail
  chmod +x mkosi/mkosi.extra/usr/local/sbin/* mkosi/mkosi.extra/usr/local/bin/* >/dev/null 2>&1
  chmod +x mkosi/mkosi.extra/etc/skel/.local/bin/* mkosi/mkosi.extra/etc/skel/.config/waybar/visor-module.sh mkosi/mkosi.extra/etc/skel/.config/visor/waybar-style.py
  chmod +x mkosi/mkosi.extra/etc/initramfs-tools/hooks/* mkosi/mkosi.extra/etc/initramfs-tools/scripts/local-block/*
  W=mkosi/mkosi.extra/etc/systemd/system/multi-user.target.wants
  mkdir -p \$W
  ln -sf ../visor-g2check.service  \$W/visor-g2check.service
  ln -sf ../visor-firstboot.service \$W/visor-firstboot.service
  ln -sf ../visor-broker.service    \$W/visor-broker.service
  ln -sf ../visor-egressd.service   \$W/visor-egressd.service
  ln -sf /usr/lib/systemd/system/nftables.service \$W/nftables.service
  ln -sf /dev/null mkosi/mkosi.extra/etc/systemd/system/systemd-firstboot.service
  cd mkosi && mkosi --force --debug 2>&1 | tee ../build-mkosi.log
"' || { echo "MKOSI BUILD FAILED - see below"; run 'tail -40 /root/visor/build-mkosi.log'; exit 1; }
echo "image built"

# 6. extract kernel + initrd (it8: p1 is the ESP carrying the loose
#    vmlinuz; p2 is the root, whose /boot is empty — mkosi packs the
#    kernel into the UKI only. The chroot builds the initrd the -kernel
#    boot paths need; the ESP's vmlinuz is staged into /boot first so
#    update-initramfs sees a complete kernel set). Copy everything out
#    to the Windows side. NEVER overwrite the rig's grafted image:
#    the locally built artifacts land beside it until consciously switched.
#    Order matters (an earlier cut copied /mnt/visor AFTER unmounting):
#    extract from the mounted tree first, then unmount, then ship.
run 'cd /root/visor/mkosi && sh -c "
  set -e
  LOOP=\$(losetup -Pf --show visor-g2.img)
  mkdir -p /mnt/esp /mnt/visor
  mount \${LOOP}p1 /mnt/esp
  mount \${LOOP}p2 /mnt/visor
  cp /mnt/esp/vmlinuz-* /root/local-vmlinuz
  cp /mnt/esp/vmlinuz-* /mnt/visor/boot/
  mount -t proc proc /mnt/visor/proc; mount -t sysfs sys /mnt/visor/sys; mount -o bind /dev /mnt/visor/dev
  chroot /mnt/visor /usr/sbin/update-initramfs -c -k all
  cp /mnt/visor/boot/initrd.img-* /root/local-initrd
  umount /mnt/visor/dev /mnt/visor/sys /mnt/visor/proc /mnt/visor
  umount /mnt/esp; losetup -d \$LOOP
  ls -la /root/local-vmlinuz /root/local-initrd
"' || { echo "kernel extraction failed (loop devices?)"; exit 2; }

# 6b. it9: dm-verity hashtree over the pristine root (never mounted in
#     this phase); the hashtree rides the ESP, the root hash ships to
#     build/session for the verify boots. Fixed salt -> reproducible.
run 'cd /root/visor/mkosi && sh -c "
  set -e
  LOOP=\$(losetup -Pf --show visor-g2.img)
  veritysetup format --no-superblock --salt=deadbeef \${LOOP}p2 /root/visor-root.hashtree > /root/verity-format.log 2>&1
  awk \""/Root hash/ {print \\\$3}"\" /root/verity-format.log | head -1 > /root/local-verity-hash
  grep -q \"^[0-9a-f]\\{64\\}\\$\" /root/local-verity-hash || { echo bad-hash; cat /root/verity-format.log; exit 1; }
  mount \${LOOP}p1 /mnt/esp
  cp /root/visor-root.hashtree /mnt/esp/visor-root.hashtree
  umount /mnt/esp; losetup -d \$LOOP
  echo hash: \$(cat /root/local-verity-hash)
"' || { echo "verity hashtree generation failed"; exit 2; }
run "set -e; mkdir -p '$REPO_V'/build/session; cd /root/visor/mkosi; cp -L visor-g2.img '$REPO_V'/build/session/local-visor-g2.img; cp /root/local-vmlinuz '$REPO_V'/build/session/local-vmlinuz; cp /root/local-initrd '$REPO_V'/build/session/local-initrd; cp /root/local-verity-hash '$REPO_V'/build/session/local-verity-hash; ls -la '$REPO_V'/build/session/local-*" \
  || { echo "artifact copy-out FAILED"; exit 2; }
echo "artifacts: build/session/local-visor-g2.img, local-vmlinuz, local-initrd, local-verity-hash"
echo "WSL SETUP: DONE"
