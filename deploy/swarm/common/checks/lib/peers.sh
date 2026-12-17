#!/usr/bin/env bash
# Read public peer identities only; callers bind genesis and choose the target chain.
set -euo pipefail
peer_bindings() {
    local chain=$1 key address identity peer enr
    [[ "$(rpc eth_chainId '[]' | jq -er .result)" == "$chain" ]] || return 1
    key="$(rpc admin_nodeInfo '[]' | jq -er '.result.enode | capture("enode://(?<key>[0-9a-f]+)@").key')" || return 1
    [[ "$key" =~ ^[0-9a-f]{128}$ ]] || return 1
    address="$(getent ahostsv4 execution | awk 'NR == 1 {print $1}')" || return 1
    [[ "$address" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || return 1
    identity="$(curl -fsS --max-time 10 http://l1-beacon:5052/eth/v1/node/identity)" || return 1
    peer="$(jq -er .data.peer_id <<< "$identity")" || return 1
    [[ "$peer" =~ ^[a-zA-Z0-9]+$ ]] || return 1
    enr="$(jq -er .data.enr <<< "$identity")" || return 1
    [[ "$enr" =~ ^enr:[a-zA-Z0-9_-]{64,2048}$ ]] || return 1
    jq -nc --arg beacon_enr "$enr" --arg execution_peer "enode://$key@$address:30303" \
        --arg beacon_peer "/dns4/l1-beacon/tcp/9000/p2p/$peer" \
        '{schema:1,execution_peer:$execution_peer,beacon_peer:$beacon_peer,beacon_enr:$beacon_enr}'
}
