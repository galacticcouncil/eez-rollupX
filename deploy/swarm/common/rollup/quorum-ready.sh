#!/usr/bin/env bash
# Endpoint readiness precedes the Composer's independent capability validation.
set -euo pipefail
source /rpc.sh
check_l1
deadline=$((SECONDS+180))
for host in eez-proof-signer eez-proof-signer-2 eez-proof-signer-3; do
    until timeout 2 bash -c 'exec 3<>"/dev/tcp/$1/50061"' ready "$host" 2>/dev/null; do
        ((SECONDS<deadline)) || { echo 'Signer endpoint readiness timed out.' >&2; exit 1; }
        sleep 1
    done
done
echo 'EEZ_QUORUM_ENDPOINTS_READY members=3'
