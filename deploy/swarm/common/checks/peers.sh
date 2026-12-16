#!/usr/bin/env bash
# Read-only evidence for the three private consensus nodes and both L1 views.
set -euo pipefail
source /rpc.sh
check_l1
expected="$(expected_genesis)"
results='{}'
for node in beacon builder-beacon hydrationx-beacon; do
    port=5052
    [[ "$node" != hydrationx-beacon ]] || port=5252
    host=$node
    [[ $host != beacon ]] || host=l1-beacon
    base="http://$host:$port"
    genesis="$(curl -fsS --max-time 10 "$base/eth/v1/beacon/genesis")"
    jq -e --argjson expected "$expected" '.data.genesis_validators_root==$expected.genesis_validators_root and
        (.data.genesis_time|tonumber)==$expected.genesis_time' <<< "$genesis" >/dev/null
    identity="$(curl -fsS --max-time 10 "$base/eth/v1/node/identity" | jq -c '.data|{peer_id,enr,p2p_addresses}')"
    sync="$(curl -fsS --max-time 10 "$base/eth/v1/node/syncing" | jq -c .data)"
    peers="$(curl -fsS --max-time 10 "$base/lighthouse/peers" |
        jq -c 'if type=="object" then .data else . end | map({peer_id,score:.peer_info.score,
            connection_status:.peer_info.connection_status,is_trusted:.peer_info.is_trusted})')"
    results="$(jq -c --arg node "$node" --argjson identity "$identity" --argjson sync "$sync" --argjson peers "$peers" \
        '.+{($node):{identity:$identity,sync:$sync,peers:$peers}}' <<< "$results")"
done
canonical="$(rpc eth_getBlockByNumber '["latest",false]' execution 8545 | jq -c '.result|{number,hash,timestamp}')"
embedded="$(rpc eth_getBlockByNumber '["latest",false]' composer 18999 | jq -c '.result|{number,hash,timestamp}')"
latest="$(rpc eth_getBlockByNumber '["latest",false]' composer 18688 | jq -ce '.result|select(.!=null)|{number,hash,timestamp}')" || latest=null
safe="$(rpc eth_getBlockByNumber '["safe",false]' composer 18688 | jq -ce '.result|select(.!=null)|{number,hash,timestamp}')" || safe=null
echo "LARK_ROLLUP_PEERS $(jq -nc --argjson nodes "$results" --argjson canonical "$canonical" --argjson embedded "$embedded" \
    --argjson latest "$latest" --argjson safe "$safe" \
    '{schema:1,nodes:$nodes,canonical_l1:$canonical,embedded_l1:$embedded,l2:{latest:$latest,safe:$safe}}')"
