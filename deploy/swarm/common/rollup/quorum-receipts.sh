#!/usr/bin/env bash
# Reconcile previously signed owner transactions from canonical L1, never submit.
set -euo pipefail
source /rpc.sh
check_l1
results='[]'
while IFS= read -r expected; do
    hash="$(jq -er .hash <<< "$expected")"
    receipt="$(rpc eth_getTransactionReceipt "[\"$hash\"]" | jq -c .result)"
    if [[ "$receipt" == null ]]; then
        results="$(jq -c --arg hash "$hash" '.+[{hash:$hash,confirmed:false}]' <<< "$results")"
        continue
    fi
    tx="$(rpc eth_getTransactionByHash "[\"$hash\"]" | jq -e .result)"
    jq -e --argjson expected "$expected" '(.from|ascii_downcase)==$expected.sender and
      (if .to==null then $expected.recipient==null else (.to|ascii_downcase)==$expected.recipient end) and
      .hash==$expected.hash and .nonce==$expected.nonce and .value==$expected.value and .input==$expected.data' <<< "$tx" >/dev/null
    jq -e --arg hash "$hash" '.status=="0x1" and .transactionHash==$hash' <<< "$receipt" >/dev/null
    if jq -e '.recipient==null' <<< "$expected" >/dev/null; then
        jq -e --argjson expected "$expected" '(.contractAddress|ascii_downcase)==$expected.created_address' <<< "$receipt" >/dev/null
    fi
    number="$(jq -er .blockNumber <<< "$receipt")"
    canonical="$(rpc eth_getBlockByNumber "[\"$number\",false]" | jq -er .result.hash)"
    [[ "$canonical" == "$(jq -er .blockHash <<< "$receipt")" ]]
    results="$(jq -c --arg hash "$hash" --arg block_hash "$canonical" --arg block_number "$number" \
      '.+[{hash:$hash,confirmed:true,block_hash:$block_hash,block_number:$block_number}]' <<< "$results")"
done < <(jq -c '.transactions[]' /input.json)
echo "EEZ_QUORUM_RECEIPTS $(jq -nc --argjson receipts "$results" '{schema:1,receipts:$receipts}')"
