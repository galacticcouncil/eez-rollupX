#!/usr/bin/env bash
# Same identity, advancement and finality checks for every explicitly selected network.
set -euo pipefail
source /rpc.sh
deadline=$((SECONDS + 3600))
while (( SECONDS < deadline )); do
    result=0
    check_l1 || result=$?
    if (( result == 2 )); then echo 'L1 identity does not match the expected genesis.' >&2; exit 1; fi
    if (( result != 0 )); then sleep 12; continue; fi
    first="$(rpc eth_blockNumber '[]' | jq -er .result)" || { sleep 12; continue; }
    sleep 24
    second="$(rpc eth_blockNumber '[]' | jq -er .result)" || { sleep 12; continue; }
    (( second > first )) || { sleep 12; continue; }
    curl -fsS --max-time 10 http://l1-beacon:5052/eth/v1/node/syncing |
        jq -e '.data.is_optimistic == false' >/dev/null || { sleep 12; continue; }
    finalized="$(rpc eth_getBlockByNumber '["finalized",false]' | jq -er '.result.number // "0x0"')" || { sleep 12; continue; }
    if (( finalized > 0 )); then
        echo "${EEZ_CHECK_PREFIX:?}_L1_READY chain=$EEZ_L1_CHAIN_ID head=$second finalized=$finalized"
        exit 0
    fi
    sleep 12
done
echo 'L1 readiness deadline expired; inspect the retained task.' >&2
exit 1
