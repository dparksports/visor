#!/bin/sh
# visorOS first boot — appliance user creation (idempotent). Runs before the
# autologin getty and the g2check; everything else arrived via mkosi.extra.
set -eu
if ! id visor >/dev/null 2>&1; then
  useradd -m -s /bin/bash -G audio,video,input,users visor
fi
exit 0
