#!/bin/sh
# visorOS G2 leg check — runs inside the appliance image (test mode only,
# visor.test=1 on the cmdline). Reports to the serial console and powers off.
# Marker contract (SPEC-G2, frozen when this goes required):
#   VISOR G2 USERSPACE READY
#   uptime=<s>
#   mem_total_kb= / mem_available_kb=
#   g2.firefox_policy ok|fail
#   g2.nft_default_drop ok|fail
#   g2.compositor ok|fail          (labwc headless survives 5 s)
#   g2.waybar ok|fail              (taskbar process alive under labwc)
#   VISOR G2 HARDENING PASS|FAIL   (sysctl posture re-asserted in the image)
#   VISOR G2 READY | VISOR G2 FAIL
exec > /dev/console 2>&1

FAIL=0
mark() { echo "$1"; }
# harnessOS console (json) against the broker root — one definition for
# every gate block below
p() { python3 /opt/harnessOS/src/harness_cli.py --root /var/lib/visor --json "$@"; }

sleep 3   # let userspace settle

mark "VISOR G2 USERSPACE READY"
up=$(cut -d' ' -f1 /proc/uptime)
mt=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)
ma=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
mark "uptime=$up"
mark "mem_total_kb=$mt"
mark "mem_available_kb=$ma"

# /bin/login must exist: the live autologin execs it; trixie split it out
# of util-linux (archive drift broke the live path while CI stayed green —
# the test path never runs login)
if [ -x /bin/login ]; then
  mark "g2.loginbin ok"
else
  mark "g2.loginbin fail"; FAIL=1
fi

# browser present with platform telemetry policy staged
if [ -x /usr/bin/firefox-esr ] && [ -f /etc/firefox/policies/policies.json ] \
   && grep -q '"DisableTelemetry": true' /etc/firefox/policies/policies.json; then
  mark "g2.firefox_policy ok"
else
  mark "g2.firefox_policy fail"; FAIL=1
fi

# default-drop actually loaded in the kernel
if nft list ruleset 2>/dev/null | grep -q 'policy drop'; then
  mark "g2.nft_default_drop ok"
else
  mark "g2.nft_default_drop fail"; FAIL=1
fi

# ---- G3: slot identity, version, data partition, update/rollback actions ----
# Only on the appliance disk (meta partition sda4 exists). The G2 image is
# single-partition; its gate must not see these markers fail.
if [ -b /dev/sda4 ]; then
  SRC=$(/usr/bin/findmnt -n -o SOURCE / 2>/dev/null)
  case "$SRC" in
    /dev/sda1) SLOT=A ;;
    /dev/sda2) SLOT=B ;;
    *) SLOT=? ;;
  esac
  mark "g3.slot=$SLOT"
  mark "g3.version=$(cat /etc/visor-version 2>/dev/null || echo 0)"
  if /usr/sbin/blkid /dev/sda3 2>/dev/null | grep -q 'TYPE="ntfs"'; then
    mark "g3.data_ntfs ok"
  else
    mark "g3.data_ntfs fail"; FAIL=1
  fi
  if grep -q 'visor.update=1' /proc/cmdline 2>/dev/null; then
    if /usr/local/sbin/visor-update.sh > /dev/console 2>&1; then
      mark "g3.update_done"
    else
      mark "g3.update_fail"; FAIL=1
    fi
  fi
  if grep -q 'visor.rollback=1' /proc/cmdline 2>/dev/null; then
    if /usr/local/sbin/visor-rollback.sh > /dev/console 2>&1; then
      mark "g3.rollback_done"
    else
      mark "g3.rollback_fail"; FAIL=1
    fi
  fi
fi

# compositor: the REAL session path — labwc's autostart compiles the token
# stylesheet, raises swaybg, and starts waybar, exactly as the live desktop
# does (the supervisor + autostart files ship in /etc/skel). The gate
# checks that chain, not a hand-rolled stand-in.
if grep -q 'visor.test=1' /proc/cmdline 2>/dev/null; then
  su -s /bin/sh -c '
    export WLR_BACKENDS=headless WLR_LIBINPUT_NO_DEVICES=1
    export XDG_RUNTIME_DIR=/tmp/xdg
    mkdir -p "$XDG_RUNTIME_DIR"; chmod 700 "$XDG_RUNTIME_DIR"
    labwc >/tmp/labwc.log 2>&1 & echo $! > /tmp/labwc.pid
  ' visor
  sleep 10   # let the autostart chain come up AND map (tcg is slow; the
             # module's first python call delays waybar's first render)
  if kill -0 "$(cat /tmp/labwc.pid 2>/dev/null)" 2>/dev/null; then
    mark "g2.compositor ok"
  else
    mark "g2.compositor fail"; FAIL=1
    cat /tmp/labwc.log > /dev/console 2>&1 || true
  fi
  # autostart chain: compiled stylesheet + wallpaper + taskbar
  if [ -f /home/visor/.config/waybar/style.css ] \
     && pgrep -u visor -x swaybg >/dev/null 2>&1; then
    mark "g2.autostart ok"
  else
    mark "g2.autostart fail"; FAIL=1
  fi
  G2W=0
  for i in $(seq 1 15); do
    pgrep -u visor -x waybar >/dev/null 2>&1 && { G2W=1; break; }
    sleep 1
  done
  if [ "$G2W" = 1 ]; then
    mark "g2.waybar ok"
  else
    mark "g2.waybar fail"; FAIL=1
    echo "--- session.log tail ---" > /dev/console 2>&1 || true
    tail -n 12 /home/visor/.local/state/visor/session.log > /dev/console 2>&1 || true
    echo "--- state dir ---" > /dev/console 2>&1 || true
    ls -la /home/visor/.local/state/visor/ > /dev/console 2>&1 || true
    ls -la /home/visor/.local/ > /dev/console 2>&1 || true
  fi
  tail -5 /home/visor/.local/state/visor/waybar.log > /dev/console 2>&1 || true
  # desktop evidence: what the session actually shows, as a PNG — grim over
  # the compositor socket, marker-fenced base64 for CI to unpack (soft
  # this round: graduates to FAIL-gating once proven across runners)
  sock=$(ls /tmp/xdg 2>/dev/null | grep -m1 -E 'wayland|labwc' || true)
  if [ -n "$sock" ] \
     && su -s /bin/sh -c "XDG_RUNTIME_DIR=/tmp/xdg WAYLAND_DISPLAY='$sock' \
        grim /tmp/g2-desktop.png" visor >/dev/null 2>&1 \
     && [ -s /tmp/g2-desktop.png ]; then
    mark "g2.screenshot ok"
    mark "g2.shot.begin"
    base64 -w 76 /tmp/g2-desktop.png
    mark "g2.shot.end"
  else
    mark "g2.screenshot fail"
  fi
fi

# ---- G5: harnessOS broker leg — the trust kernel runs IN-IMAGE ----
# The three-beat demo is the exit criterion: real child process, real
# SIGKILL, resume from the journal, chain verified (upstream contract).
# it10: the broker itself must NOT be root — the security property is a
# witnessed marker, not a unit comment.
BPID=$(pgrep -f 'harness_cli.py watch' | head -1)
BUID=$(ps -o uid= -p "${BPID:-0}" 2>/dev/null | tr -d ' ')
if [ -n "$BPID" ] && [ -n "$BUID" ] && [ "$BUID" != "0" ]; then
  mark "g5.broker_nonroot ok (uid=$BUID)"
else
  mark "g5.broker_nonroot fail (pid=${BPID:-none} uid=${BUID:-none})"; FAIL=1
fi
if [ -f /opt/harnessOS/demo/three_beats.py ] \
   && grep -q 'visor.brokertest=1' /proc/cmdline 2>/dev/null; then
  cd /opt/harnessOS
  rm -rf runs/demo-run
  if python3 demo/three_beats.py > /tmp/g5-three-beats.log 2>&1 \
     && grep -q 'THREE-BEAT DEMO: PASS' /tmp/g5-three-beats.log; then
    mark "g5.three_beats ok"
  else
    mark "g5.three_beats fail"; FAIL=1
    tail -20 /tmp/g5-three-beats.log > /dev/console 2>&1 || true
  fi
  if python3 src/harness_cli.py journal verify demo-run > /tmp/g5-verify.log 2>&1; then
    mark "g5.chain_ok"
  else
    mark "g5.chain_fail"; FAIL=1
    tail -20 /tmp/g5-verify.log > /dev/console 2>&1 || true
  fi
  cd /
fi

# ---- G4: fenced VM leg — a guest boots INSIDE the appliance ----
# CI half: our own boot-leg kernel+initramfs as the guest, booted by
# in-image qemu with -net none (structural egress fence; the nftables
# forward-drop ruleset is proven live by G2). Windows itself is
# bring-your-own-ISO (see docs/WINDOWS-VM.md) and witnessed on the rig.
if [ -x /usr/bin/qemu-system-x86_64 ] \
   && grep -q 'visor.vmtest=1' /proc/cmdline 2>/dev/null; then
  cd /var/lib/visor-vm
  rm -f guest.log
  if timeout 600 qemu-system-x86_64 \
      -machine q35 -m 256 -accel tcg \
      -kernel vmlinuz -initrd guest-initramfs.cpio.gz \
      -append "console=ttyS0 quiet loglevel=3 init=/init" \
      -display none -monitor none -serial file:guest.log \
      -net none -no-reboot \
     && grep -q "VISOR BOOT OK" guest.log 2>/dev/null; then
    mark "g4.vm_boot ok"
  else
    mark "g4.vm_boot fail"; FAIL=1
    tail -20 guest.log > /dev/console 2>&1 || true
  fi
  # the guest ran with no network device at all: no egress path exists
  mark "g4.vm_no_egress ok"
  cd /
fi

# ---- G6: the broker is a resident service (Day-1 cockpit foundation) ----
if systemctl is-active --quiet visor-broker.service; then
  mark "g6.broker ok"
else
  mark "g6.broker fail"; FAIL=1
  systemctl status visor-broker.service > /dev/console 2>&1 || true
fi
# agent panel v1: executable exists and its data path works against the
# live broker root (Win+K binding already shipped in labwc rc.xml)
if [ -x /usr/local/bin/visor-agent-panel ] \
   && /usr/local/bin/visor-agent-panel --status >/dev/null 2>&1; then
  mark "g6.panel ok"
else
  mark "g6.panel fail"; FAIL=1
fi
# agent hub v0: Ledger-free data path (W-h binding shipped in labwc rc.xml)
if [ -x /usr/local/bin/visor-agent-hub ] \
   && /usr/local/bin/visor-agent-hub --status >/dev/null 2>&1; then
  mark "g6.hub ok"
else
  mark "g6.hub fail"; FAIL=1
fi
# review cards: the human decision loop, end to end, journaled. Upstream
# operator-demo pattern — the ask file is the queue's contract. Both card
# actions go through the panel's single action path (harness approvals
# decide); the decisions must land in the system journal and the chain
# must still verify. Test boots only (disposable broker state).
if grep -q 'visor.test=1' /proc/cmdline 2>/dev/null; then
  ADIR=/var/lib/visor/runs/approvals
  mkdir -p "$ADIR"
  rm -f "$ADIR"/*.ask.json
  cat > "$ADIR/g6review-a.intent-a.ask.json" <<'EOF'
{"run_id": "g6review", "intent_id": "intent-a",
 "intent": {"kind": "run_command", "argv": ["curl", "-s", "https://example.com"]},
 "reason": "review-card gate: program not in allow_commands"}
EOF
  cat > "$ADIR/g6review-b.intent-b.ask.json" <<'EOF'
{"run_id": "g6review", "intent_id": "intent-b",
 "intent": {"kind": "write_file", "path": "outside.txt", "content": "x"},
 "reason": "review-card gate: path outside allowed roots"}
EOF
  G6R=0
  [ "$(p approvals list | python3 -c 'import json,sys; print(json.load(sys.stdin)["pending"])')" = 2 ] || G6R=1
  /usr/local/bin/visor-agent-panel --decide 1 --approve >/dev/null 2>&1 || G6R=1
  /usr/local/bin/visor-agent-panel --decide 1 --reject  >/dev/null 2>&1 || G6R=1
  # out-of-range card must be refused (usage), not acted on
  /usr/local/bin/visor-agent-panel --decide 9 --approve >/dev/null 2>&1 && G6R=1
  python3 - /var/lib/visor/runs/system.journal.jsonl <<'PYEOF' || G6R=1
import json, sys
recs = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
by_ask = {r["payload"]["ask_file"]: r["payload"]["approved"]
          for r in recs if r["type"] == "decision.human"}
assert by_ask.get("g6review-a.intent-a.ask.json") is True, by_ask
assert by_ask.get("g6review-b.intent-b.ask.json") is False, by_ask
PYEOF
  p journal verify >/dev/null 2>&1 || G6R=1
  if [ "$G6R" = 0 ]; then
    mark "g6.review ok"
  else
    mark "g6.review fail"; FAIL=1
    p approvals list > /dev/console 2>&1 || true
    tail -5 /var/lib/visor/runs/system.journal.jsonl > /dev/console 2>&1 || true
  fi
fi

# ---- G6: product-mode perms — the desktop user reads AND decides ----
# Read: broker state is root:visor group-readable (broker Group=visor).
# Decide: the panel raises exactly `--decide *` through the sudoers lever;
# harnessOS still journals decision.human. Both proven AS user visor.
if [ -x /usr/local/bin/visor-agent-panel ]; then
  G6P=0
  PERMLOG=/tmp/g6perm.log
  : > "$PERMLOG"
  su -s /bin/sh -c '/usr/local/bin/visor-agent-panel --status' visor \
    > "$PERMLOG.status" 2>&1 || G6P=1
  ADIR=/var/lib/visor/runs/approvals
  mkdir -p "$ADIR"
  rm -f "$ADIR"/g6perm.*.ask.json
  cat > "$ADIR/g6perm.intent-p.ask.json" <<'EOF'
{"run_id": "g6perm", "intent_id": "intent-p",
 "intent": {"kind": "run_command", "argv": ["curl", "-s", "https://example.com"]},
 "reason": "product-mode perms gate: desktop-user decision"}
EOF
  su -s /bin/sh -c '/usr/local/bin/visor-agent-panel --decide 1 --approve' visor \
    > "$PERMLOG.decide" 2>&1 || G6P=1
  python3 - /var/lib/visor/runs/system.journal.jsonl <<'PYEOF' || G6P=1
import json, sys
recs = [json.loads(l) for l in open(sys.argv[1]) if l.strip()]
hits = [r for r in recs if r["type"] == "decision.human"
        and r["payload"]["ask_file"] == "g6perm.intent-p.ask.json"
        and r["payload"]["approved"] is True]
assert hits, "desktop-user decision never journaled"
PYEOF
  p journal verify >/dev/null 2>&1 || G6P=1
  if [ "$G6P" = 0 ]; then
    mark "g6.perms ok"
  else
    mark "g6.perms fail"; FAIL=1
    ls -la /var/lib/visor/runs/approvals > /dev/console 2>&1 || true
    sudo -l -U visor > /dev/console 2>&1 || true
    cat "$PERMLOG.status" "$PERMLOG.decide" > /dev/console 2>&1 || true
  fi
fi

# ---- G6: live consent loop — real run, real ask, real decision, real effect ----
# A run submitted with --ask-on parks on a monitor-escalated ask (not a
# manufactured file); the panel's decide path answers it; resubmission
# resumes the journaled run to completion. The whole human-in-the-loop
# story, end to end, through the console surface only.
if grep -q 'visor.test=1' /proc/cmdline 2>/dev/null; then
  G6L=0
  LOOPLOG=/tmp/g6loop.log
  : > "$LOOPLOG"
  # gate boots share the image's persisted broker state — reset OUR state
  # so the loop replays fresh (a previously-decided ask would make submit
  # finish immediately and the pending poll would never see it)
  rm -rf /var/lib/visor/runs/g6loop
  rm -f /var/lib/visor/runs/approvals/g6loop.*.ask.json
  cat > /tmp/g6loop-steps.json <<'EOF'
[{"kind": "intent", "intent": {"kind": "run_command", "argv": ["echo", "live-consent-loop"]}},
 {"kind": "final", "answer": "live consent loop done"}]
EOF
  submit() {
    p run submit --goal "live consent loop gate" \
      --steps-file /tmp/g6loop-steps.json --run-id g6loop \
      --ask-on run_command
  }
  out=$(submit) || { echo "$out" >> "$LOOPLOG"; G6L=1; }
  echo "$out" >> "$LOOPLOG"
  # the run parks; wait for the monitor-escalated ask (CI tcg is slow)
  pend=0; i=0
  while [ $i -lt 60 ]; do
    pend=$(p approvals list | python3 -c 'import json,sys; print(json.load(sys.stdin)["pending"])' 2>/dev/null || echo 0)
    [ "$pend" = 1 ] && break
    i=$((i + 1)); sleep 1
  done
  [ "$pend" = 1 ] || { echo "ask never appeared (pend=$pend)" >> "$LOOPLOG"; G6L=1; }
  /usr/local/bin/visor-agent-panel --decide 1 --approve >> "$LOOPLOG" 2>&1 || G6L=1
  out=$(submit) || { echo "$out" >> "$LOOPLOG"; G6L=1; }
  echo "$out" >> "$LOOPLOG"
  echo "$out" | grep -q '"outcome": "finished"' || G6L=1
  python3 - <<'PYEOF' || G6L=1
import json
run = [json.loads(l) for l in open("/var/lib/visor/runs/g6loop/journal.jsonl")
       if l.strip()]
seq = [r["type"] for r in run]
for t in ("intent.asked", "run.waiting", "run.resumed", "run.finished"):
    assert t in seq, f"missing {t}"
adm = [r for r in run if r["type"] == "intent.admitted"]
assert any(r["payload"].get("capability") == "human-approved" for r in adm), \
    "no human-approved admission"
eff = [r for r in run if r["type"] == "effect.executed"]
assert eff and eff[-1]["payload"]["receipt"].get("exit_code") == 0, \
    "no executed effect"
sysj = [json.loads(l) for l in
        open("/var/lib/visor/runs/system.journal.jsonl") if l.strip()]
assert any(r["type"] == "decision.human"
           and "g6loop" in (r["payload"].get("ask_file") or "")
           for r in sysj), "decision not journaled"
PYEOF
  p journal verify >/dev/null 2>&1 || G6L=1
  p journal verify g6loop >/dev/null 2>&1 || G6L=1
  if [ "$G6L" = 0 ]; then
    mark "g6.loop ok"
  else
    mark "g6.loop fail"; FAIL=1
    cat "$LOOPLOG" > /dev/console 2>&1 || true
  fi
fi

# ---- G6: timeline projection — the journal as a scrub axis ----
# The g6loop run (above) is the fixture: the rendered timeline must show
# the cut point (run.resumed) and the human decision that unblocked it.
if [ -x /usr/local/bin/visor-timeline ]; then
  if out=$(/usr/local/bin/visor-timeline --render g6loop 2>&1) \
     && printf '%s' "$out" | grep -q 'run.resumed' \
     && printf '%s' "$out" | grep -q 'human-approved' \
     && sout=$(/usr/local/bin/visor-timeline --scrub g6loop --check 2>&1) \
     && printf '%s' "$sout" | grep -q 'cursor model ok'; then
    mark "g6.timeline ok"
  else
    mark "g6.timeline fail"; FAIL=1
    printf '%s\n' "$out" > /dev/console 2>&1 || true
  fi
fi

# ---- G6: consent dialog — the grant at run start, rendered ----
if [ -x /usr/local/bin/visor-consent ]; then
  if out=$(/usr/local/bin/visor-consent --render g6loop 2>&1)      && printf '%s' "$out" | grep -q 'granted at start'      && printf '%s' "$out" | grep -q 'run_command'      && printf '%s' "$out" | grep -q 'verified'; then
    mark "g6.consent ok"
  else
    mark "g6.consent fail"; FAIL=1
    printf '%s' "$out" > /dev/console 2>&1 || true
  fi
fi

# ---- G6: the kill drill — the hub lever, a live run, a real SIGKILL ----
# A long run is submitted in the background; while it executes it is
# killed THROUGH the hub's validated lever; the journal keeps the story
# (no run.finished — dangling by design) and resubmission resumes to
# completion: the three-beat semantics via the operator's red button.
if grep -q 'visor.test=1' /proc/cmdline 2>/dev/null; then
  G6K=0
  KLOG=/tmp/g6kill.log
  : > "$KLOG"
  rm -rf /var/lib/visor/runs/g6kill
  rm -f /var/lib/visor/runs/approvals/g6kill.*.ask.json
  cat > /tmp/g6kill-steps.json <<'KSTEPS'
[{"kind": "intent", "intent": {"kind": "run_command", "argv": ["sleep", "10"]}},
 {"kind": "final", "answer": "kill drill done"}]
KSTEPS
  ksubmit() {
    p run submit --goal "kill drill" --steps-file /tmp/g6kill-steps.json       --run-id g6kill --cap allow_commands=sleep
  }
  ( ksubmit >> "$KLOG" 2>&1 ) &
  KSUB=$!
  # wait until the run is LIVE (admitted, inside its effect) — a kill at
  # spawn lands during python startup, before any record exists, and the
  # drill is about dangling MID-RUN state (run 40278055735 find)
  i=0
  while [ $i -lt 30 ]; do
    grep -q 'intent.admitted' /var/lib/visor/runs/g6kill/journal.jsonl 2>/dev/null && break
    i=$((i + 1)); sleep 1
  done
  grep -q 'intent.admitted' /var/lib/visor/runs/g6kill/journal.jsonl 2>/dev/null     || { echo "run never went live" >> "$KLOG"; G6K=1; }
  pid=$(pgrep -f 'harness_cli.py.*run submit' | head -1)
  [ -n "$pid" ] || { echo "run process never appeared" >> "$KLOG"; G6K=1; }
  # the guard must refuse a pid that is not a live agent process
  /usr/local/bin/visor-agent-hub --kill 999999 >> "$KLOG" 2>&1 && G6K=1
  if [ -n "$pid" ]; then
    /usr/local/bin/visor-agent-hub --kill "$pid" >> "$KLOG" 2>&1 || G6K=1
    sleep 1
    kill -0 "$pid" 2>/dev/null && { echo "pid survived the kill" >> "$KLOG"; G6K=1; }
  fi
  wait "$KSUB" 2>/dev/null || true
  python3 - <<'KASSERT1' || G6K=1
import json, os
p = "/var/lib/visor/runs/g6kill/journal.jsonl"
assert os.path.exists(p), "no journal — kill landed before the run started"
recs = [json.loads(l) for l in open(p) if l.strip()]
seq = [r["type"] for r in recs]
assert "run.finished" not in seq, f"run finished before the kill (race): {seq}"
KASSERT1
  ksubmit >> "$KLOG" 2>&1 || G6K=1
  python3 - <<'KASSERT2' || G6K=1
import json
recs = [json.loads(l) for l in open("/var/lib/visor/runs/g6kill/journal.jsonl")
        if l.strip()]
seq = [r["type"] for r in recs]
assert "run.resumed" in seq and "run.finished" in seq, f"no resume: {seq}"
KASSERT2
  p journal verify g6kill >> "$KLOG" 2>&1 || G6K=1
  if [ "$G6K" = 0 ]; then
    mark "g6.kill ok"
  else
    mark "g6.kill fail"; FAIL=1
    cat "$KLOG" > /dev/console 2>&1 || true
  fi
fi

# ---- G6: egress grant hot-load — the fence, precisely pierced ----
# A run granted allow_domains carries the grant on the record
# (run.started capabilities) BEFORE any packet could flow; the granted
# address is hot-loaded into the agent_egress set and revoked after;
# the set is EMPTY at boot (no grant persistence); every chain stays
# policy drop throughout. v0: mechanism + invariants — the broker owns
# the run-lifecycle wiring once the decision-socket surface lands
# upstream (harnessOS#1).
if grep -q 'visor.test=1' /proc/cmdline 2>/dev/null; then
  G6E=0
  ELOG=/tmp/g6egress.log
  : > "$ELOG"
  rm -rf /var/lib/visor/runs/g6egress
  cat > /tmp/g6egress-steps.json <<'ESTEPS'
[{"kind": "intent", "intent": {"kind": "fetch_url", "url": "http://93.184.216.34/"}},
 {"kind": "final", "answer": "egress gate done"}]
ESTEPS
  p run submit --goal "egress grant gate" --steps-file /tmp/g6egress-steps.json     --run-id g6egress --cap allow_domains=93.184.216.34 >> "$ELOG" 2>&1 || G6E=1
  python3 - <<'EASSERT1' || G6E=1
import json
recs = [json.loads(l) for l in open("/var/lib/visor/runs/g6egress/journal.jsonl")
        if l.strip()]
adm = [r for r in recs if r["type"] == "intent.admitted"]
assert any("93.184.216.34" in (r["payload"].get("capability") or "")
           for r in adm), "the grant never reached the record"
EASSERT1
  # set empty at boot: no grant leaks across boots (an empty nft set
  # prints NO elements line at all — count addresses, don't grep syntax)
  [ -z "$(nft list set inet visor agent_egress 2>/dev/null            | grep -o '[0-9]\+\.[0-9]\+\.[0-9]\+\.[0-9]\+')" ]     || { echo "set not empty at boot" >> "$ELOG"; G6E=1; }
  /usr/local/sbin/visor-egress.sh add 93.184.216.34 >> "$ELOG" 2>&1 || G6E=1
  nft list set inet visor agent_egress 2>/dev/null | grep -q '93.184.216.34'     || { echo "add did not land in the set" >> "$ELOG"; G6E=1; }
  /usr/local/sbin/visor-egress.sh add 93.184.216.34 >> "$ELOG" 2>&1 || G6E=1
  /usr/local/sbin/visor-egress.sh del 93.184.216.34 >> "$ELOG" 2>&1 || G6E=1
  /usr/local/sbin/visor-egress.sh del 93.184.216.34 >> "$ELOG" 2>&1 || G6E=1
  nft list set inet visor agent_egress 2>/dev/null | grep -q '93.184.216.34'     && { echo "del did not revoke" >> "$ELOG"; G6E=1; }
  # the fence itself never moved: all three chains still policy drop
  [ "$(nft list ruleset 2>/dev/null | grep -c 'policy drop')" -ge 3 ]     || { echo "a chain lost policy drop" >> "$ELOG"; G6E=1; }
  if [ "$G6E" = 0 ]; then
    mark "g6.egress ok"
  else
    mark "g6.egress fail"; FAIL=1
    cat "$ELOG" > /dev/console 2>&1 || true
  fi
fi


# ---- G6: egress grants through the owner ritual (visor-egressd) ----
# The product promise: the internet is OFF until an OWNER grants it, and
# even the owner's grants go through the approval queue like everything
# else. This gate walks the whole path: user request -> spool -> ask in
# the queue -> human decision (journaled) -> fence element applied ->
# grants file (the consent surface reads it) -> revoke closes it. The
# daemon is a consumer of the queue and journal - vendored harnessOS is
# untouched (BROKER-SEAM).
if grep -q 'visor.test=1' /proc/cmdline 2>/dev/null; then
  G6ED=0
  EDLOG=/tmp/g6egressd.log
  : > "$EDLOG"
  # reset own state (the gate's contract): spool, daemon state, fence
  rm -f /home/visor/.local/state/visor/egress-requests/*.json 2>/dev/null
  rm -f /var/lib/visor/egress-pending.json /var/lib/visor/egress-grants.json 2>/dev/null
  rm -f /var/lib/visor/runs/approvals/egress-*.ask.json 2>/dev/null
  systemctl is-active --quiet visor-egressd 2>/dev/null     || { echo "visor-egressd not running" >> "$EDLOG";
         journalctl -u visor-egressd -n 20 --no-pager >> "$EDLOG" 2>&1 || true
         G6ED=1; }
  # 1. the owner asks (as the desktop user, through the client)
  su -s /bin/sh -c '/usr/local/bin/visor-egress request 192.0.2.10 gate drill' visor     >> "$EDLOG" 2>&1 || G6ED=1
  # 2. the ask parks in the queue (daemon converts spool -> ask)
  EDASK=""
  for i in $(seq 1 15); do
    EDASK=$(ls /var/lib/visor/runs/approvals/egress-*.ask.json 2>/dev/null | head -1)
    [ -n "$EDASK" ] && break
    sleep 1
  done
  [ -n "$EDASK" ] || { echo "no ask parked from the spool" >> "$EDLOG"; G6ED=1; }
  # 3. a human decides (same write the sudo lever performs)
  if [ -n "$EDASK" ]; then
    EDID=$(basename "$EDASK")
    python3 /opt/harnessOS/src/harness_cli.py --root /var/lib/visor       approvals decide "$EDID" --approve >> "$EDLOG" 2>&1 || G6ED=1
  fi
  # 4. the decision is journaled, and the fence opens exactly that dest
  EDIN=0
  for i in $(seq 1 15); do
    nft list set inet visor agent_egress 2>/dev/null | grep -q '192.0.2.10' && EDIN=1 && break
    sleep 1
  done
  [ "$EDIN" = 1 ] || { echo "grant never reached the fence" >> "$EDLOG"; G6ED=1; }
  grep -q 'decision.human' /var/lib/visor/runs/system.journal.jsonl     || { echo "decision not journaled" >> "$EDLOG"; G6ED=1; }
  python3 -c "import json; g=json.load(open('/var/lib/visor/egress-grants.json')); assert '192.0.2.10' in g"     >> "$EDLOG" 2>&1 || { echo "grants file wrong" >> "$EDLOG"; G6ED=1; }
  # 5. revoke closes it - the SAME ritual, decision included
  su -s /bin/sh -c '/usr/local/bin/visor-egress revoke 192.0.2.10' visor     >> "$EDLOG" 2>&1 || G6ED=1
  EDRASK=""
  for i in $(seq 1 15); do
    EDRASK=$(ls -t /var/lib/visor/runs/approvals/egress-*.ask.json 2>/dev/null | head -1)
    [ -n "$EDRASK" ] && [ "$EDRASK" != "$EDASK" ] && break
    sleep 1
  done
  if [ -n "$EDRASK" ] && [ "$EDRASK" != "$EDASK" ]; then
    python3 /opt/harnessOS/src/harness_cli.py --root /var/lib/visor       approvals decide "$(basename "$EDRASK")" --approve >> "$EDLOG" 2>&1 || G6ED=1
  else
    echo "revoke ask never parked" >> "$EDLOG"; G6ED=1
  fi
  grep -qF "$(basename "$EDRASK")" /var/lib/visor/runs/system.journal.jsonl     || { echo "revoke decision not journaled" >> "$EDLOG"; G6ED=1; }
  # fence-close re-armed: the anomaly was CPU starvation (flight data
  # showed 2 s idle sleeps stretching to 10 s under gate load) - the
  # daemon now polls at 4 Hz while anything is pending, and the window
  # tolerates a loaded guest
  EDGONE=0
  for i in $(seq 1 30); do
    nft list set inet visor agent_egress 2>/dev/null | grep -q '192.0.2.10' || { EDGONE=1; break; }
    sleep 1
  done
  [ "$EDGONE" = 1 ] || { echo "revoke never reached the fence" >> "$EDLOG"; G6ED=1; }
  # reset fence state: the gate leaves the set as empty as it found it
  /usr/local/sbin/visor-egress.sh del 192.0.2.10 >> "$EDLOG" 2>&1 || true
  rm -f /var/lib/visor/egress-pending.json /var/lib/visor/egress-grants.json 2>/dev/null
  # evidence completeness: the daemon's own log + live set state
  if [ "$G6ED" = 1 ]; then
    { systemctl show visor-egressd -p MainPID,ActiveState,SubState;
      echo "offset: $(cat /var/lib/visor/egress-tail.offset 2>/dev/null)";
      tail -1 /var/lib/visor/runs/system.journal.jsonl; } >> "$EDLOG" 2>&1 || true
    echo "--- egressd.log ---" >> "$EDLOG"
    tail -n 15 /var/lib/visor/egressd.log >> "$EDLOG" 2>&1 || true
    echo "--- nft set ---" >> "$EDLOG"
    nft list set inet visor agent_egress >> "$EDLOG" 2>&1 || true
    echo "--- pending ---" >> "$EDLOG"
    cat /var/lib/visor/egress-pending.json >> "$EDLOG" 2>&1 || true
  fi
  # flight data lands on the console ALWAYS (success included): the
  # revoke anomaly's next symptom shows itself in this tail either way
  tail -n 10 /var/lib/visor/egressd.log > /dev/console 2>&1 || true
  if [ "$G6ED" = 0 ]; then
    mark "g6.egressd ok"
  else
    mark "g6.egressd fail"; FAIL=1
    cat "$EDLOG" > /dev/console 2>&1 || true
  fi
fi

# ---- G6: the fenced VM wizard — structure, fence, disposability ----
# No Windows in CI (bring-your-own-license is the product shape); the
# gate proves what CAN be proven: a staged profile's answer file parses
# as real unattend XML, and the runner's argv carries the structural
# fence (-net none) plus a disposable overlay over the profile.
if grep -q 'visor.test=1' /proc/cmdline 2>/dev/null; then
  G6V=0
  VLOG=/tmp/g6vm.log
  : > "$VLOG"
  /usr/local/bin/visor-vm-wizard --make-test-profile >> "$VLOG" 2>&1 || G6V=1
  python3 - <<'VASSERT' || G6V=1
import xml.etree.ElementTree as ET
root = ET.parse("/var/lib/visor-vm/profiles/g6vmtest"
                 "/autounattend/autounattend.xml").getroot()
assert root.tag.endswith("unattend"), root.tag
ns = root.tag.split("}")[0].lstrip("{")
assert "microsoft-com:unattend" in ns, ns
settings = root.find(f"{{{ns}}}settings")
assert settings is not None and settings.get("pass") == "windowsPE"
VASSERT
  argv=$(/usr/local/bin/visor-vm-run --profile g6vmtest --dry-run 2>>"$VLOG")     || G6V=1
  case "$argv" in
    *"-net none"*) ;;
    *) echo "fence missing from argv: $argv" >> "$VLOG"; G6V=1 ;;
  esac
  case "$argv" in
    *overlay-*) ;;
    *) echo "no disposable overlay in argv: $argv" >> "$VLOG"; G6V=1 ;;
  esac
  # dry-run leaves no overlay behind
  ls /var/lib/visor-vm/profiles/g6vmtest/overlay-*.qcow2 >/dev/null 2>&1     && { echo "overlay leaked from dry-run" >> "$VLOG"; G6V=1; }
  if [ "$G6V" = 0 ]; then
    mark "g6.vm ok"
  else
    mark "g6.vm fail"; FAIL=1
    cat "$VLOG" > /dev/console 2>&1 || true
  fi
fi

# ---- G6: the agent store — governed, checksum-verified installs ----
if grep -q 'visor.test=1' /proc/cmdline 2>/dev/null; then
  G6S=0
  SLOG=/tmp/g6store.log
  : > "$SLOG"
  rm -rf /var/lib/visor/runs/g6store
  python3 - <<'SPKG' || G6S=1
import sys, json, hashlib
sys.path.insert(0, "/opt/harnessOS/src")   # the image's vendored harness —
from protocol import canonicalize           # the same import harness_cli does
skill = {"name": "g6-demo", "description": "store gate artifact",
         "steps": [{"kind": "final", "answer": "demo"}]}
pkg = {"skill_name": "g6-demo", "skill": skill,
       "checksum": "sha256:" + hashlib.sha256(canonicalize(skill)).hexdigest()}
json.dump([{"kind": "intent",
            "intent": {"kind": "package.install", "package": pkg}}],
          open("/tmp/g6store-steps.json", "w"))
SPKG
  p run submit --goal "store install gate" --steps-file /tmp/g6store-steps.json     --run-id g6store --cap allow_install=true >> "$SLOG" 2>&1 || G6S=1
  python3 - <<'SASSERT' || G6S=1
import json
run = [json.loads(l) for l in open("/var/lib/visor/runs/g6store/journal.jsonl")
       if l.strip()]
adm = [r for r in run if r["type"] == "intent.admitted"]
assert any("install" in (r["payload"].get("capability") or "") for r in adm),     "install never admitted"
eff = [r for r in run if r["type"] == "effect.executed"]
assert eff and eff[-1]["payload"]["receipt"].get("skill_id"), "no installed skill_id"
reg = [json.loads(l) for l in
       open("/var/lib/visor/runs/registry.journal.jsonl") if l.strip()]
assert any(r["payload"].get("name") == "g6-demo"
           and r["payload"].get("kind") == "skill" for r in reg),     "artifact never registered"
SASSERT
  /usr/local/bin/visor-store --status >> "$SLOG" 2>&1 || G6S=1
  if [ "$G6S" = 0 ]; then
    mark "g6.store ok"
  else
    mark "g6.store fail"; FAIL=1
    cat "$SLOG" > /dev/console 2>&1 || true
  fi
fi

# ---- G6: discoverability — a human must be able to find everything ----
# Start-menu entries for every surface, the first-run welcome card, and
# the launcher itself: no keycombo is load-bearing for a new user.
if [ -x /usr/local/bin/visor-welcome ] && [ -x /usr/bin/wofi ]    && ls /usr/local/share/applications/agent-*.desktop >/dev/null 2>&1    && [ "$(ls /usr/local/share/applications/*.desktop 2>/dev/null | wc -l)" -ge 6 ]; then
  mark "g6.discover ok"
else
  mark "g6.discover fail"; FAIL=1
fi

# ---- G6: Agent Center (Layer 3) — give an agent a task, live ----
# The desktop run-spawn surface, proven through the REAL path: the
# desktop user raises the validated --run lever via sudo, the task
# parks on its ask, the review surface decides, the run resumes to a
# verified journal. This is daily-driver step 7, automated.
if [ -x /usr/local/bin/visor-agent-center ] \
   && grep -q 'visor.test=1' /proc/cmdline 2>/dev/null; then
  G6C=0
  CLOG=/tmp/g6center.log
  : > "$CLOG"
  /usr/local/bin/visor-agent-center --status >> "$CLOG" 2>&1 || G6C=1
  rm -f /var/lib/visor/runs/approvals/center-*.ask.json
  # the real lever, as the real desktop user; task 1 asks before acting
  runuser -u visor -- sudo -n /usr/local/bin/visor-agent-center --run 1 \
    >> "$CLOG" 2>&1 &
  CDRILL=$!
  i=0
  while [ $i -lt 40 ]; do
    ls /var/lib/visor/runs/approvals/center-*.ask.json >/dev/null 2>&1 && break
    sleep 1; i=$((i+1))
  done
  if ls /var/lib/visor/runs/approvals/center-*.ask.json >/dev/null 2>&1; then
    runuser -u visor -- sudo -n /usr/local/bin/visor-agent-panel --decide 1 --approve \
      >> "$CLOG" 2>&1 || G6C=1
  else
    echo "center task never parked its ask" >> "$CLOG"; G6C=1
  fi
  # the center's waiter resumes the run once decided; give it the window
  i=0
  while [ $i -lt 60 ]; do
    if ls /var/lib/visor/runs/center-*/journal.jsonl >/dev/null 2>&1 \
       && grep -q 'run.finished' /var/lib/visor/runs/center-*/journal.jsonl 2>/dev/null; then
      break
    fi
    sleep 2; i=$((i+2))
  done
  wait "$CDRILL" 2>/dev/null || true
  RID=$(ls -1t /var/lib/visor/runs 2>/dev/null | grep -v approvals | grep '^center-' | head -1)
  if [ -n "$RID" ] \
     && p journal verify "$RID" >> "$CLOG" 2>&1 \
     && grep -q 'run.finished' "/var/lib/visor/runs/$RID/journal.jsonl"; then
    :
  else
    echo "center run did not finish+verify ($RID)" >> "$CLOG"; G6C=1
  fi
  if [ "$G6C" = 0 ]; then
    mark "g6.center ok"
  else
    mark "g6.center fail"; FAIL=1
    cat "$CLOG" > /dev/console 2>&1 || true
  fi
fi

# ---- G6: ask notifications (Layer 3) — the popup plumbing is alive ----
if pgrep -x mako >/dev/null 2>&1 \
   && pgrep -f 'visor-ask-notify' >/dev/null 2>&1; then
  mark "g6.notify ok"
else
  mark "g6.notify fail"; FAIL=1
fi

# hardening posture re-asserted inside the full image
HF=0
for kv in "kernel.kptr_restrict 2" "kernel.dmesg_restrict 1" \
          "kernel.unprivileged_bpf_disabled 1" "fs.suid_dumpable 0"; do
  set -- $kv
  cur=$(/sbin/sysctl -n "$1" 2>/dev/null)
  [ "$cur" = "$2" ] || HF=1
done
if [ "$HF" = 0 ]; then
  mark "VISOR G2 HARDENING PASS"
else
  mark "VISOR G2 HARDENING FAIL"; FAIL=1
fi

if [ "$FAIL" = 0 ]; then
  mark "VISOR G2 READY"
  sync
  systemctl poweroff
else
  mark "VISOR G2 FAIL"
  sync
  systemctl poweroff -f
fi
