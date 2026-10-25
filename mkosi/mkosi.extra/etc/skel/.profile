# visorOS appliance session profile (installed into /etc/skel; copied into
# /home/visor by firstboot useradd -m). Single graphical session on tty1.
# Test mode (visor.test=1) stays headless: the g2check owns the compositor
# probe, and a racing autologin labwc on tty1 would fight it.
if [ "$(tty)" = "/dev/tty1" ] && [ -z "${VISOR_SESSION:-}" ] \
   && ! grep -q 'visor.test=1' /proc/cmdline 2>/dev/null; then
  export VISOR_SESSION=1
  exec labwc
fi
