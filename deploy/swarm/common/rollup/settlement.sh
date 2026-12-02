#!/usr/bin/env bash
# Read-only canonical commitment/counter qualification after the recorded signed canary.
set -euo pipefail
source /rpc.sh
cast() { timeout 12 cast "$@" --rpc-timeout 10; }
check_l1
test -f /out/deployment-complete
sha256sum -c /out/deployment.sha256 >/dev/null
source /out/deployments.env
L1=http://execution:8545
L2=http://eez-node:18688
[[ "$(cast chain-id --rpc-url "$L2")" == "$EEZ_L2_CHAIN_ID" ]]
hash="$(jq -er .hash /input.json)"
height="$(jq -er .block_number /input.json)"
block_hash="$(jq -er .block_hash /input.json)"
after="$(jq -er .expected_counter_after /input.json)"
counter=0x0000000000000000000000000000000000000800
[[ "$(cast call "$counter" 'get()(uint256)' --block "$height" --rpc-url "$L2" | awk '{print $1}')" == "$after" ]]
deadline=$((SECONDS+1800))
for ((attempt=0; attempt<90 && SECONDS<deadline; attempt++)); do
    record="$(cast call "$EEZ_REGISTRY_ADDRESS" 'rollups(uint64)(address,bytes32,uint256)' "$EEZ_ROLLUP_ID" --rpc-url "$L1")"
    root="$(sed -n '2p' <<< "$record")"
    if [[ "$root" != "$EEZ_INITIAL_BLOCK_HASH" ]]; then
        if block="$(cast block "$root" --rpc-url "$L2" --json 2>/dev/null)"; then
            settled="$(jq -er .number <<< "$block")"
            if ((settled>=height)); then
                [[ "$(cast block "$settled" --rpc-url "$L2" --json | jq -er .hash)" == "$root" ]]
                [[ "$(cast call "$EEZ_REGISTRY_ADDRESS" 'rollups(uint64)(address,bytes32,uint256)' "$EEZ_ROLLUP_ID" --rpc-url "$L1" | sed -n '2p')" == "$root" ]]
                [[ "$(cast block "$height" --rpc-url "$L2" --json | jq -er .hash)" == "$block_hash" ]]
                [[ "$(cast receipt "$hash" --rpc-url "$L2" --json | jq -er .blockHash)" == "$block_hash" ]]
                [[ "$(cast call "$counter" 'get()(uint256)' --block "$settled" --rpc-url "$L2" | awk '{print $1}')" == "$after" ]]
                echo 'LARK_ROLLUP_SETTLED'
                exit 0
            fi
        fi
    fi
    sleep 12
done
echo 'Counter execution did not establish canonical L1 commitment advancement.' >&2
exit 1
