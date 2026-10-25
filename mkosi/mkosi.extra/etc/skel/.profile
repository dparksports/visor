# visorOS appliance session profile (installed into /etc/skel; copied into
# /home/visor by firstboot useradd -m). Single graphical session on tty1.
if [ "$(tty)" = "/dev/tty1" ] && [ -z "${VISOR_SESSION:-}" ]; then
  export VISOR_SESSION=1
  exec labwc
fi
