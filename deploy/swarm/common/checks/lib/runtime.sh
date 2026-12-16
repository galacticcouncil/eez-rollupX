#!/usr/bin/env bash
# Shared read-only checks. Mutating RPCs are explicit in the individual jobs.
set -euo pipefail
source /pbs-health.sh
source /genesis.sh
check_l1() {
    local expected chain genesis consensus
    expected="$(expected_genesis)" || return 2
    chain="$(rpc eth_chainId '[]' | jq -er .result)" || return 1
    [[ "$chain" == "$(printf '0x%x' "$EEZ_L1_CHAIN_ID")" ]] || return 2
    genesis="$(rpc eth_getBlockByNumber '["0x0",false]' | jq -er .result.hash)" || return 1
    [[ "$genesis" == "$(jq -er .genesis_hash <<< "$expected")" ]] || return 2
    consensus="$(curl -fsS --max-time 10 http://l1-beacon:5052/eth/v1/beacon/genesis)" || return 1
    jq -e --argjson expected "$expected" '.data.genesis_validators_root == $expected.genesis_validators_root and
      (.data.genesis_time|tonumber) == $expected.genesis_time' <<< "$consensus" >/dev/null || return 2
}
wait_builder() {
    local deadline=$((SECONDS + 1800)) head builder_head
    while (( SECONDS < deadline )); do
        if builder_ready "$(printf '0x%x' "$EEZ_L1_CHAIN_ID")"; then
            return
        fi
        sleep 2
    done
    echo 'Builder/relay/validator registration did not become ready.' >&2
    return 1
}
verify_canary() {
    local hash receipt number block canonical trace builder
    hash="$(jq -er .hash "${input:-/input.json}")" || return 1
    builder="$(jq -er .builder_address "${input:-/input.json}")" || return 1
    receipt="$(rpc eth_getTransactionReceipt "[\"$hash\"]" | jq -e .result)" || return 1
    jq -e --arg hash "$hash" --arg sender "$(jq -r .sender "${input:-/input.json}")" --arg builder "$builder" \
      '.status == "0x1" and .transactionHash == $hash and
       (.from | ascii_downcase) == ($sender | ascii_downcase) and
       (.to | ascii_downcase) == ($builder | ascii_downcase)' <<< "$receipt" >/dev/null || return 1
    number="$(jq -er .blockNumber <<< "$receipt")" || return 1
    block="$(rpc eth_getBlockByNumber "[\"$number\",false]" | jq -e .result)" || return 1
    canonical="$(jq -er .hash <<< "$block")" || return 1
    [[ "$canonical" == "$(jq -er .blockHash <<< "$receipt")" ]] || return 1
    # A local EL fallback pays the proposer directly. The builder uses its own coinbase.
    jq -e --arg builder "$builder" '(.miner | ascii_downcase) == ($builder | ascii_downcase)' \
        <<< "$block" >/dev/null || return 1
    trace="$(curl -fsS --max-time 10 \
      'http://relay-api:9062/relay/v1/data/bidtraces/proposer_payload_delivered?limit=100' |
      jq -ce --arg hash "$canonical" '[.[] | select(.block_hash == $hash)] |
        if length > 0 then .[0] else error("no canonical relay delivery") end')" || return 1
    jq -e '.builder_pubkey | test("^0x[0-9a-fA-F]{96}$")' <<< "$trace" >/dev/null || return 1
    if [[ -n "${EEZ_EXPECTED_BUILDER:-}" ]]; then
        [[ "${builder,,}" == "${EEZ_EXPECTED_BUILDER,,}" ]] || return 1
    fi
    if [[ -n "${EEZ_EXPECTED_BUILDER_KEY:-}" ]]; then
        [[ "$(jq -er .builder_pubkey <<< "$trace")" == "$EEZ_EXPECTED_BUILDER_KEY" ]] || return 1
    fi
    jq -nc --argjson chain "$EEZ_L1_CHAIN_ID" --arg hash "$hash" --arg block_hash "$canonical" --arg block_number "$number" \
        --arg builder_address "$builder" --arg builder_public_key "$(jq -r .builder_pubkey <<< "$trace")" \
        '{schema:1,chain_id:$chain,hash:$hash,block_hash:$block_hash,block_number:$block_number,
          builder_address:$builder_address,builder_public_key:$builder_public_key}'
}
