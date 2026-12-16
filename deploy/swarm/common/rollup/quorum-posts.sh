#!/usr/bin/env bash
# Run after canonical counter settlement; verify the canary's exact post.
set -euo pipefail
source /rpc.sh
check_l1
sha256sum -c /out/deployment.sha256 >/dev/null
source /out/deployments.env
[[ "$(cast call "$EEZ_ROLLUP_MANAGER_ADDRESS" 'threshold()(uint256)' --rpc-url http://execution:8545 | awk '{print $1}')" == 2 ]]
first="$(jq -er .l1_start /input.json)"
canary="$(jq -er .block_hash /input.json)"
excluded="$(jq -r '.excluded // empty' /input.json)"
[[ "$first" =~ ^0x[0-9a-f]{1,16}$ && "$canary" =~ ^0x[0-9a-f]{64}$ ]]

# Correlation can lag the commitment. Look up the exact L2 receipt block rather
# than counting unrelated posts in a moving window, including pre-pause work.
correlation=
for ((attempt=0; attempt<30; attempt++)); do
    correlation="$(rpc eez_getSettlementByL2Block "[\"$canary\"]" composer 18998)"
    if jq -e '.result != null' <<< "$correlation" >/dev/null; then
        break
    fi
    sleep 2
done
hash="$(jq -er --arg canary "$canary" '.result |
    select(.canonicalL2 == true and .matchedL2Block.hash == $canary) |
    .l1TransactionHash' <<< "$correlation")" || { echo 'Missing canonical canary settlement.' >&2; exit 1; }
[[ "$hash" =~ ^0x[0-9a-f]{64}$ ]]

# Check the claimed transaction independently against the canonical L1 block.
receipt="$(rpc eth_getTransactionReceipt "[\"$hash\"]" | jq -e --arg hash "$hash" '
    .result | select(.transactionHash == $hash and .status == "0x1")')"
number="$(jq -er .blockNumber <<< "$receipt")"
[[ "$number" =~ ^0x[0-9a-f]{1,16}$ ]]
((number > first))
block_hash="$(jq -er .blockHash <<< "$receipt")"
jq -e --arg number "$number" --arg hash "$block_hash" '
    .result | .l1BlockNumber == $number and .l1BlockHash == $hash' <<< "$correlation" >/dev/null
input="$(rpc eth_getBlockByNumber "[\"$number\",true]" | jq -er \
    --arg block "$block_hash" --arg hash "$hash" --arg registry "$EEZ_REGISTRY_ADDRESS" '
    .result | select(.hash == $block) | .transactions[] |
    select(.hash == $hash and ((.to // "") | ascii_downcase) == ($registry | ascii_downcase)) | .input')"
result="$(python3 /quorum-evidence.py /out/quorum/plan.json "$EEZ_ROLLUP_ID" "$excluded" <<< "$input")"
echo "EEZ_QUORUM_POST hash=$hash evidence=$result"
echo 'EEZ_QUORUM_POSTS_VERIFIED posts=1'
