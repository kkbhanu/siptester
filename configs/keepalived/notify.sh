#!/bin/bash
# /etc/keepalived/notify.sh <master|backup|fault>
# Hook for alerts, route updates, or service restarts.

set -u
ROLE="${1:-unknown}"
NODE="$(hostname)"
VIP="10.0.0.100"

logger -t keepalived "node=$NODE role=$ROLE vip=$VIP"

case "$ROLE" in
  master)
    # Example: send webhook / reload services that need the VIP
    # curl -fsS -X POST https://hooks.example.com/voip -d "{\"role\":\"master\",\"node\":\"$NODE\"}"
    ;;
  backup)
    ;;
  fault)
    # Page the on-call engineer; do not auto-recover silently
    ;;
esac

exit 0
