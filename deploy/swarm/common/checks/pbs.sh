#!/usr/bin/env bash
set -euo pipefail
source /rpc.sh
input=${EEZ_PBS_PROOF:?Missing retained canary proof}
check_l1
wait_builder
hash="$(jq -er .hash "$input")"
receipt="$(rpc eth_getTransactionReceipt "[\"$hash\"]" | jq -e .result)"
number="$(jq -er .blockNumber <<< "$receipt")"
block="$(rpc eth_getBlockByNumber "[\"$number\",false]" | jq -e .result)"
jq -e --slurpfile expected "$input" '.status == "0x1" and .blockHash == $expected[0].block_hash' \
    <<< "$receipt" >/dev/null
[[ "$(jq -er .hash <<< "$block")" == "$(jq -er .block_hash "$input")" ]]
builder="$(jq -er .builder_address "$input")"
public_key="$(jq -er .builder_public_key "$input")"
if [[ -n "${EEZ_EXPECTED_BUILDER:-}" ]]; then
    [[ "${builder,,}" == "${EEZ_EXPECTED_BUILDER,,}" ]]
fi
if [[ -n "${EEZ_EXPECTED_BUILDER_KEY:-}" ]]; then
    [[ "$public_key" == "$EEZ_EXPECTED_BUILDER_KEY" ]]
fi
# Verify the retained canary and a canonical delivery from its builder identity.
# An idle builder need not emit empty bids; probe-pbs submits explicit private work.
delivery="$(canonical_delivery "$public_key" "$builder")"
delivered="$(jq -er .hash <<< "$delivery")"
height="$(jq -er .number <<< "$delivery")"
echo "${EEZ_CHECK_PREFIX:?}_PBS_READY $(jq -nc --argjson chain "$EEZ_L1_CHAIN_ID" --arg hash "$hash" --arg block_hash "$(jq -r .hash <<< "$block")" \
    --arg delivered_block_hash "$delivered" --arg delivered_block_number "$height" \
    '{schema:1,chain_id:$chain,hash:$hash,block_hash:$block_hash,delivered_block_hash:$delivered_block_hash,
      delivered_block_number:$delivered_block_number}')"
