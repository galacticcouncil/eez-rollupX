#!/usr/bin/env bash
# Submit only already-signed recorded bytes; uncertainty never authorizes another nonce.
set -euo pipefail
source /rpc.sh
check_l1
target="$(jq -er .target /input.json)"
case "$target" in
    l1) host=execution; port=8545; chain=$EEZ_L1_CHAIN_ID ;;
    l2) host=eez-node; port=18688; chain=${EEZ_L2_CHAIN_ID:?} ;;
    *) exit 1 ;;
esac
[[ "$(rpc eth_chainId '[]' "$host" "$port" | jq -er .result)" == "$(printf '0x%x' "$chain")" ]]
hash="$(jq -er .hash /input.json)"
sender="$(jq -er .sender /input.json)"
receipt="$(rpc eth_getTransactionReceipt "[\"$hash\"]" "$host" "$port" | jq -c .result)"
known="$(rpc eth_getTransactionByHash "[\"$hash\"]" "$host" "$port" | jq -c .result)"
if [[ "$receipt" == null && "$known" == null ]]; then
    [[ "$(rpc eth_getTransactionCount "[\"$sender\",\"pending\"]" "$host" "$port" | jq -er .result)" == "$(jq -er .nonce /input.json)" ]]
    raw="$(jq -er .raw /input.json)"
    rpc eth_sendRawTransaction "[\"$raw\"]" "$host" "$port" >/dev/null || true
fi
deadline=$((SECONDS+180))
while ((SECONDS<deadline)); do
    receipt="$(rpc eth_getTransactionReceipt "[\"$hash\"]" "$host" "$port" | jq -c .result)"
    if [[ "$receipt" != null ]]; then
        tx="$(rpc eth_getTransactionByHash "[\"$hash\"]" "$host" "$port" | jq -e .result)"
        jq -e --slurpfile expected /input.json '(.from|ascii_downcase)==$expected[0].sender and
          (if .to == null then $expected[0].recipient == null else
            (.to|ascii_downcase)==$expected[0].recipient end) and .hash==$expected[0].hash and
          .nonce==$expected[0].nonce and .value==$expected[0].value and .input==$expected[0].data' <<< "$tx" >/dev/null
        jq -e --arg hash "$hash" '.status=="0x1" and .transactionHash==$hash' <<< "$receipt" >/dev/null
        if jq -e '.recipient == null' /input.json >/dev/null; then
            jq -e --slurpfile expected /input.json \
              '(.contractAddress|ascii_downcase)==$expected[0].created_address' <<< "$receipt" >/dev/null
        fi
        number="$(jq -er .blockNumber <<< "$receipt")"
        canonical="$(rpc eth_getBlockByNumber "[\"$number\",false]" "$host" "$port" | jq -er .result.hash)"
        [[ "$canonical" == "$(jq -er .blockHash <<< "$receipt")" ]]
        echo "LARK_ROLLUP_TRANSFER $(jq -nc --arg hash "$hash" --arg target "$target" --arg block_hash "$canonical" --arg block_number "$number" \
          '{schema:1,hash:$hash,target:$target,block_hash:$block_hash,block_number:$block_number}')"
        exit 0
    fi
    sleep 2
done
echo 'Transaction receipt is inconclusive; retain its signed bytes and inspect.' >&2
exit 1
