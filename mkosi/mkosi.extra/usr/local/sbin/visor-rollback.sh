#!/bin/sh
# visorOS rollback (G3): point the boot flag at the *other* slot. The
# previous slot's image is untouched — rollback is atomic by construction.
set -eu

SRC=$(/usr/bin/findmnt -n -o SOURCE /)
case "$SRC" in
  /dev/sda1) OTHER=B ;;
  /dev/sda2) OTHER=A ;;
  *) echo "visor-rollback: unknown slot source '$SRC'" >&2; exit 1 ;;
esac
printf '%s' "$OTHER" | /bin/dd of=/dev/sda4 bs=1 count=1 conv=notrunc status=none
sync
echo "visor-rollback: boot flag -> $OTHER"
exit 0
