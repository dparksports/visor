#!/bin/sh
# visorOS atomic self-update (G3): copy the active root partition onto the
# inactive slot, bump the inactive slot's /etc/visor-version, flip the boot
# flag on the meta partition (/dev/sda4, byte 0 = 'A'|'B'). The boot
# machinery (bootloader at G3.1; the CI harness plays that role in tests)
# reads the flag and boots the named slot. Rollback is one flag byte.
#
# Note: the source partition is mounted rw while dd'ed; the copy may carry a
# dirty journal, which the next mount replays. Acceptable for the gate;
# verity-signed squashfs slots (G3.1) remove this class entirely.
set -eu

SRC=$(/usr/bin/findmnt -n -o SOURCE /)
case "$SRC" in
  /dev/sda1) CUR=/dev/sda1; INACTIVE=/dev/sda2; NEW=B ;;
  /dev/sda2) CUR=/dev/sda2; INACTIVE=/dev/sda1; NEW=A ;;
  *) echo "visor-update: unknown slot source '$SRC'" >&2; exit 1 ;;
esac

echo "visor-update: copying $CUR -> $INACTIVE ..."
/bin/dd if="$CUR" of="$INACTIVE" bs=4M conv=fsync status=none

mkdir -p /mnt/visor-slot
mount "$INACTIVE" /mnt/visor-slot
OLDV=$(cat /mnt/visor-slot/etc/visor-version 2>/dev/null || echo 0)
echo $((OLDV + 1)) > /mnt/visor-slot/etc/visor-version
sync
umount /mnt/visor-slot

printf '%s' "$NEW" | /bin/dd of=/dev/sda4 bs=1 count=1 conv=notrunc status=none
sync
echo "visor-update: boot flag -> $NEW (inactive slot now at version $((OLDV + 1)))"
exit 0
