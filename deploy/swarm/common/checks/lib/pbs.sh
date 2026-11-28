#!/usr/bin/env bash
# Shared read-only PBS checks; profiles supply the chain and builder identities.
set -euo pipefail
rpc() {
    local method=$1 params=$2 host=${3:-execution} port=${4:-8545}
    curl -fsS --max-time 10 -H 'Content-Type: application/json' \
        --data "$(jq -nc --arg method "$method" --argjson params "$params" \
          '{jsonrpc:"2.0",id:1,method:$method,params:$params}')" "http://$host:$port"
}

builder_ready() {
    local chain=$1 head builder_head
    [[ "$chain" =~ ^0x[0-9a-f]+$ ]] || return 1
    [[ "$(rpc eth_chainId '[]' | jq -er .result)" == "$chain" ]] || return 1
    [[ "$(rpc eth_chainId '[]' builder | jq -er .result)" == "$chain" ]] || return 1
    head="$(rpc eth_blockNumber '[]' | jq -er .result)" || return 1
    builder_head="$(rpc eth_blockNumber '[]' builder | jq -er .result)" || return 1
    [[ "$head" == "$builder_head" ]] || return 1
    curl -fsS --max-time 5 http://builder-beacon:5052/eth/v1/node/syncing |
        jq -e '.data.is_syncing == false and .data.is_optimistic == false' >/dev/null || return 1
    curl -fsS --max-time 5 http://relay-housekeeper:9064/metrics >/dev/null || return 1
    curl -fsS --max-time 5 http://mev-boost:18550/eth/v1/builder/status >/dev/null || return 1
    curl -fsS --max-time 5 http://relay-api:9062/relay/v1/builder/validators |
        jq -e 'type == "array" and length > 0' >/dev/null || return 1
}

canonical_delivery() {
    local public_key=$1 builder=$2 delivered delivery height
    [[ "$public_key" =~ ^0x[0-9a-fA-F]{96}$ && "$builder" =~ ^0x[0-9a-fA-F]{40}$ ]] || return 1
    delivered="$(curl -fsS --max-time 10 \
        'http://relay-api:9062/relay/v1/data/bidtraces/proposer_payload_delivered?limit=100' |
        jq -er --arg key "$public_key" '[.[] | select(.builder_pubkey == $key)][0].block_hash')" || return 1
    [[ "$delivered" =~ ^0x[0-9a-fA-F]{64}$ ]] || return 1
    delivery="$(rpc eth_getBlockByHash "[\"$delivered\",false]" | jq -e .result)" || return 1
    jq -e --arg builder "$builder" '(.miner | ascii_downcase) == ($builder | ascii_downcase)' \
        <<< "$delivery" >/dev/null || return 1
    height="$(jq -er .number <<< "$delivery")" || return 1
    [[ "$(rpc eth_getBlockByNumber "[\"$height\",false]" | jq -er .result.hash)" == "$delivered" ]] || return 1
    jq -nc --arg hash "$delivered" --arg number "$height" '{hash:$hash,number:$number}'
}
