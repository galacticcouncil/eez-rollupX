#!/usr/bin/env bash
# Keep only the three genesis-bound, operator-selected beacon identities connected.
set -euo pipefail
source /rpc.sh
check_l1
expected="$(expected_genesis)"
declare -A enrs=() addresses=() ports=() current=()
nodes=(beacon builder-beacon hydrationx-beacon)
mkdir -p /tmp/beacon-peers
# Validate every endpoint before adding trust on any endpoint.
for node in "${nodes[@]}"; do
    ports[$node]=5052
    [[ "$node" != hydrationx-beacon ]] || ports[$node]=5252
    host=$node
    [[ $host != beacon ]] || host=l1-beacon
    base="http://$host:${ports[$node]}"
    genesis="$(curl -fsS --max-time 5 "$base/eth/v1/beacon/genesis")"
    jq -e --argjson expected "$expected" '.data.genesis_validators_root==$expected.genesis_validators_root and
      (.data.genesis_time|tonumber)==$expected.genesis_time' <<< "$genesis" >/dev/null
    identity="$(curl -fsS --max-time 5 "$base/eth/v1/node/identity")"
    [[ "$(jq -er .data.peer_id <<< "$identity")" == "$(jq -er --arg node "$node" '.peer_ids[$node]' /input.json)" ]]
    enrs[$node]="$(jq -er .data.enr <<< "$identity")"
    [[ "${enrs[$node]}" =~ ^enr:[a-zA-Z0-9_-]{64,2048}$ ]]
    addresses[$node]="$(jq -er '.data.p2p_addresses | select(type=="array" and length>0) | sort | join(",")' <<< "$identity")"
    current[$node]="$(curl -fsS --max-time 5 "$base/lighthouse/peers")"
done
for source_node in "${nodes[@]}"; do
    host=$source_node
    [[ $host != beacon ]] || host=l1-beacon
    base="http://$host:${ports[$source_node]}"
    for target in "${nodes[@]}"; do
        [[ "$target" != "$source_node" ]] || continue
        peer="$(jq -er --arg node "$target" '.peer_ids[$node]' /input.json)"
        cache="/tmp/beacon-peers/$source_node-$target.enr"
        prior=''
        [[ ! -f "$cache" ]] || prior="$(< "$cache")"
        prior_address=''
        [[ ! -f "$cache.address" ]] || prior_address="$(< "$cache.address")"
        # ENR sequence/attestation subnet changes alone must not flap a live link.
        if [[ "$prior_address" == "${addresses[$target]}" ]] &&
            jq -e --arg peer "$peer" 'if type=="object" then .data else . end |
              any(.[]; .peer_id==$peer and .peer_info.is_trusted==true and
                  .peer_info.connection_status.status=="connected")' <<< "${current[$source_node]}" >/dev/null; then
            continue
        fi
        if [[ -n "$prior" ]] && jq -e --arg peer "$peer" 'if type=="object" then .data else . end |
              any(.[]; .peer_id==$peer and .peer_info.is_trusted==true)' <<< "${current[$source_node]}" >/dev/null; then
            curl -fsS --max-time 5 -H 'Content-Type: application/json' \
                --data "$(jq -nc --arg enr "$prior" '{enr:$enr}')" "$base/lighthouse/remove_peer" >/dev/null
        fi
        curl -fsS --max-time 5 -H 'Content-Type: application/json' \
            --data "$(jq -nc --arg enr "${enrs[$target]}" '{enr:$enr}')" "$base/lighthouse/add_peer" >/dev/null
        printf '%s\n' "${enrs[$target]}" > "$cache.tmp"
        mv "$cache.tmp" "$cache"
        printf '%s\n' "${addresses[$target]}" > "$cache.address"
        echo "Beacon peer refreshed: $source_node -> $target"
    done
done
