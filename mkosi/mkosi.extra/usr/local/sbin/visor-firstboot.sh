#!/bin/sh
# visorOS first boot — appliance user + data partition format (idempotent).
# Everything else arrived via mkosi.extra; useradd needs a real boot env.
set -eu
exec > /dev/console 2>&1
if ! id visor >/dev/null 2>&1; then
  useradd -m -s /bin/bash -G audio,video,input,users visor
fi
# G3: the data partition (sda3) ships unformatted; NTFS is the appliance
# native format (Windows machines read the disk as-is). Decide by probe
# OUTPUT — blkid's exit code is 0 even without a signature.
if [ -b /dev/sda3 ]; then
  if ! /usr/sbin/blkid -o value -s TYPE /dev/sda3 2>/dev/null | grep -q .; then
    echo "visor-firstboot: formatting data partition /dev/sda3 as NTFS"
    mkfs.ntfs -Q /dev/sda3
  fi
fi
exit 0
