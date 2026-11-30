#!/usr/bin/env bash
# Swarm owns this process; cancel the one current bounded child on shutdown.
set -euo pipefail
child=''
stop() {
    if [[ -n "$child" ]]; then kill -TERM "$child" 2>/dev/null || true; wait "$child" 2>/dev/null || true; fi
    exit 0
}
trap stop TERM INT
while true; do
    timeout 120 bash /connect-peers.sh & child=$!
    if ! wait "$child"; then echo 'Beacon peer refresh unavailable; retrying in 30 seconds.' >&2; fi
    sleep 30 & child=$!
    wait "$child" || true
    child=''
done
