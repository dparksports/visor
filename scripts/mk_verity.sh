#!/bin/sh
# mk_verity.sh — it9: build the dm-verity artifacts for the G2 image.
# Runs in the build environment (the WSL visor-ci VM or the CI runner)
# against a pristine mkosi/visor-g2.img (its root partition was never
# mounted since mkosi wrote it):
#   1. veritysetup format the root partition -> hashtree + root hash
#   2. grow the image by 32 MiB, append p3 (PARTLABEL=visor-hashtree),
#      lay the hashtree bytes in — a RAW hash device: no filesystem, no
#      mount, no loop needed in the initramfs (the round-5 vfat lesson:
#      the ESP-file approach died 30/30 on mount inside the initrd)
#   3. print the root hash (line 1) and the hashtree partition's start
#      sector (line 2) on stdout; diagnostics on stderr. The verify side
#      pins the hash on the kernel cmdline and aims its tamper test at
#      the root hash block (the one block every boot READS — dm-verity
#      verifies on read, so a flip in unread free space proves nothing;
#      the round-10 lesson).
# The local-block script opens it with --no-superblock --salt=deadbeef;
# the hash is pinned on the kernel cmdline by the verify boots.
# Usage: sh scripts/mk_verity.sh [image]     (default mkosi/visor-g2.img)
# Idempotency: REFUSES an image that already carries a hashtree
# partition (a re-append would stack a second p3) — rebuild first.
set -e
IMG="${1:-mkosi/visor-g2.img}"
HT=$(mktemp /tmp/visor-root.hashtree.XXXXXX)

if sfdisk -d "$IMG" 2>/dev/null | grep -q 'name="visor-hashtree"'; then
  echo "mk_verity: $IMG already carries a hashtree partition — rebuild the image first (mkosi --force)" >&2
  exit 1
fi

LOOP=$(losetup -Pf --show "$IMG")
veritysetup format --no-superblock --salt=deadbeef "${LOOP}p2" "$HT" > /tmp/verity-format.log 2>&1
losetup -d "$LOOP"

HASH=$(sed -n 's/^Root hash:[[:space:]]*//p' /tmp/verity-format.log | head -1)
case "$HASH" in
  ''|*[!0-9a-f]*) echo "mk_verity: bad root hash '$HASH'" >&2; cat /tmp/verity-format.log >&2; exit 1 ;;
esac
[ "${#HASH}" = 64 ] || { echo "mk_verity: hash not 64 hex: '$HASH'" >&2; exit 1; }

truncate -s +33554432 "$IMG"
P2START=$(sfdisk -d "$IMG" | sed -n 's/^.*img2 : start= *\([0-9]*\),.*/\1/p')
P2SIZE=$(sfdisk -d "$IMG" | sed -n 's/^.*img2 :.*size= *\([0-9]*\),.*/\1/p')
[ -n "$P2START" ] && [ -n "$P2SIZE" ] || { echo "mk_verity: cannot parse p2 geometry" >&2; exit 1; }
P2END=$((P2START + P2SIZE))
P3START=$(( (P2END + 2047) / 2048 * 2048 ))
echo "start=$P3START, type=0fc63daf-8483-4772-8e79-3d69d8477de4, name=visor-hashtree" \
  | sfdisk -q --append "$IMG"
dd if="$HT" of="$IMG" bs=512 seek=$P3START conv=notrunc status=none
sfdisk -d "$IMG" | grep hashtree >&2
rm -f "$HT"
echo "$HASH"
echo "$P3START"
