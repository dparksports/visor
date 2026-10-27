#!/bin/sh
# visorOS first boot — appliance user + data partition format (idempotent).
# Everything else arrived via mkosi.extra; useradd needs a real boot env.
set -eu
exec > /dev/console 2>&1
if ! id visor >/dev/null 2>&1; then
  useradd -m -s /bin/bash -G audio,video,input,users visor
fi
# the user state chain + egressd's spool. install -d created MISSING
# PARENTS as root:root (fresh images have no .local/state) - which
# made the session's own log writes impossible (the waybar find).
# Create AS the user so ownership is right by construction.
runuser -u visor -- mkdir -p /home/visor/.local/state/visor/egress-requests 2>/dev/null || true
chown visor:visor /home/visor/.local /home/visor/.local/state /home/visor/.local/state/visor 2>/dev/null || true
# Product-mode decision lever: sudo refuses sudoers.d files that are not
# mode 0440 (mkosi packs 0644 from git). Enforced every boot, after which
# the desktop user can raise exactly `visor-agent-panel --decide *`.
chmod 440 /etc/sudoers.d/visor-panel 2>/dev/null || true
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
