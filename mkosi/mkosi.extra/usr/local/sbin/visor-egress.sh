#!/bin/sh
# visor-egress.sh — the egress grant lever (Iteration 6).
#
# A run granted allow_domains may reach exactly those destinations: the
# grant's addresses are hot-loaded into the inet visor agent_egress set
# for the run's lifetime and removed at finish. The set starts EMPTY at
# boot (no grants persist); the fence's default-deny is never touched —
# this lever only populates the one set the broker-group rule reads.
# The run's grant itself is already on the record (run.started
# capabilities, journaled before any packet could flow).
#
#   visor-egress.sh add <ip-or-cidr>   grant (idempotent)
#   visor-egress.sh del <ip-or-cidr>   revoke (idempotent — a missing
#                                      element is the desired state)
#   visor-egress.sh list               show the set
# Exit codes: 0 ok, 1 usage, 2 failure.
set -u

usage() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//' >&2; return 1; }

have() { nft list set inet visor agent_egress 2>/dev/null | grep -q " $1 "; }

case "${1:-}" in
  add)
    [ $# -eq 2 ] || { usage; exit 1; }
    have "$2" && exit 0
    nft add element inet visor agent_egress "{ $2 }" || exit 2
    ;;
  del)
    [ $# -eq 2 ] || { usage; exit 1; }
    if have "$2"; then
      nft delete element inet visor agent_egress "{ $2 }" || exit 2
    fi
    exit 0
    ;;
  list)
    nft list set inet visor agent_egress
    ;;
  -h|--help) usage; exit 1 ;;
  *) usage; exit 1 ;;
esac
