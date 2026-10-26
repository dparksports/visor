#!/bin/sh
# waybar agent-status module — pending review count straight from the
# broker console (Ledger-free read: approvals list only). Click opens the
# review cards (Win+K's window) in a foot terminal.
n=$(python3 /opt/harnessOS/src/harness_cli.py --root /var/lib/visor --json \
    approvals list 2>/dev/null | python3 -c '
import json, sys
try:
    print(json.load(sys.stdin)["pending"])
except Exception:
    print(0)')
if [ "${n:-0}" -gt 0 ] 2>/dev/null; then
  printf '{"text":"Agents: %s awaiting you","class":"ask","tooltip":"open review cards (Win+K)"}\n' "$n"
else
  printf '{"text":"Agents: idle","class":"ok","tooltip":"no pending approvals"}\n'
fi
