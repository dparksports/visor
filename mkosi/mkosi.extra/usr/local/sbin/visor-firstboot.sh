#!/bin/sh
# visorOS first boot — appliance user + data partition format (idempotent).
# Everything else arrived via mkosi.extra; useradd needs a real boot env.
set -eu
if ! id visor >/dev/null 2>&1; then
  useradd -m -s /bin/bash -G audio,video,input,users visor
fi
# G3: the data partition (sda3) ships unformatted; NTFS is the appliance
# native format (Windows machines read the disk as-is).
if [ -b /dev/sda3 ] && ! /usr/sbin/blkid /dev/sda3 >/dev/null 2>&1; then
  mkfs.ntfs -Q /dev/sda3
fi
exit 0
