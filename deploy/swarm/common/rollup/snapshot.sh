#!/usr/bin/env bash
set -euo pipefail
source /rpc.sh
check_l1
sender="$(jq -er .sender /input.json)"
target="$(jq -er .target /input.json)"
[[ "$sender" =~ ^0x[0-9a-f]{40}$ ]]
case "$target" in
    l1) host=execution; port=8545; chain=$EEZ_L1_CHAIN_ID ;;
    l2) host=eez-node; port=18688; chain=${EEZ_L2_CHAIN_ID:?} ;;
    *) exit 1 ;;
esac
deadline=$((SECONDS+1800))
while ((SECONDS<deadline)); do
    if block="$(rpc eth_getBlockByNumber '["latest",false]' "$host" "$port" | jq -e .result)"; then
        if [[ "$target" == l1 ]]; then break; fi
        timestamp="$(jq -er .timestamp <<< "$block")"
        lag=$(($(date +%s)-timestamp))
        if ((lag>=-2 && lag<=12)); then break; fi
    fi
    sleep 2
done
((SECONDS<deadline))
[[ "$(rpc eth_chainId '[]' "$host" "$port" | jq -er .result)" == "$(printf '0x%x' "$chain")" ]]
nonce="$(rpc eth_getTransactionCount "[\"$sender\",\"pending\"]" "$host" "$port" | jq -er .result)"
[[ "$nonce" == "$(rpc eth_getTransactionCount "[\"$sender\",\"latest\"]" "$host" "$port" | jq -er .result)" ]] || {
    echo 'Bootstrap wallet has unsettled transactions; inspect before signing.' >&2; exit 1;
}
balance="$(rpc eth_getBalance "[\"$sender\",\"latest\"]" "$host" "$port" | jq -er .result)"
counter=0x0
if [[ "$target" == l2 ]]; then
    test -f /out/deployment-complete
    sha256sum -c /out/deployment.sha256 >/dev/null
    counter="$(rpc eth_call '[{"to":"0x0000000000000000000000000000000000000800","data":"0x6d4ce63c"},"latest"]' "$host" "$port" | jq -er .result)"
fi
echo "LARK_ROLLUP_SNAPSHOT $(jq -nc --arg sender "$sender" --arg target "$target" --arg nonce "$nonce" \
  --arg balance "$balance" --arg base_fee "$(jq -er .baseFeePerGas <<< "$block")" --arg counter "$counter" \
  --arg l1_start "$(rpc eth_blockNumber '[]' | jq -er .result)" \
  '{schema:1,sender:$sender,target:$target,nonce:$nonce,balance:$balance,base_fee:$base_fee,counter:$counter,l1_start:$l1_start}')"
