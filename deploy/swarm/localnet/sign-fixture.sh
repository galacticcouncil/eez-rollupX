#!/usr/bin/env bash
# Local fixture signing only. Submission and proof validation are shared with Lark.
set -euo pipefail
source /rpc.sh
source /l2-fixtures.env
check_l1
wait_builder
[[ "${EEZ_CANARY_ID:?Missing durable probe ID}" =~ ^[a-zA-Z0-9-]{1,96}$ ]]
base="/pbs/probes/$EEZ_CANARY_ID"
mkdir -p /pbs/probes
if [[ ! -d "$base" ]]; then
    mkdir "$base"
    sender="$(cast wallet address --private-key "$EEZ_L1_POSTER_KEY")"
    nonce="$(rpc eth_getTransactionCount "[\"$sender\",\"latest\"]" | jq -er .result)"
    [[ "$nonce" == "$(rpc eth_getTransactionCount "[\"$sender\",\"pending\"]" | jq -er .result)" ]]
    [[ "$nonce" =~ ^0x[0-9a-f]{1,15}$ ]]
    raw="$(cast mktx --legacy --chain "$EEZ_L1_CHAIN_ID" --nonce "$((nonce))" \
        --gas-limit 21000 --gas-price 2gwei --value 0.01ether \
        --rpc-url http://127.0.0.1:1 --rpc-timeout 1 --private-key "$EEZ_L1_POSTER_KEY" "$EEZ_EXPECTED_BUILDER")"
    hash="$(cast keccak "$raw")"
    jq -nc --arg sender "$sender" --arg builder_address "$EEZ_EXPECTED_BUILDER" \
        --arg nonce "$nonce" --arg raw "$raw" --arg hash "$hash" \
        '{sender:$sender,builder_address:$builder_address,nonce:$nonce,raw:$raw,hash:$hash}' > "$base/input.tmp"
    mv "$base/input.tmp" "$base/input.json"
fi
# A partial journal is never replaced with a newly signed nonce.
test -s "$base/input.json"
export EEZ_PROOF_OUTPUT=/pbs/canary.json
exec bash /canary.sh "$base/input.json"
