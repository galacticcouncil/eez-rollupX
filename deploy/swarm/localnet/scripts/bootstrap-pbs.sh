#!/usr/bin/env bash
set -euo pipefail
umask 022
source /pbs-health.sh
source /pbs-peers.sh
bindings="$(peer_bindings 0x651bd)"
jq -er .execution_peer <<< "$bindings" > /pbs/execution-peer.txt
jq -er .beacon_peer <<< "$bindings" > /pbs/beacon-peer.txt
jq -er .beacon_enr <<< "$bindings" > /pbs/beacon-enr.txt
echo 'Recorded public execution and beacon peer identities.'
[[ "${EEZ_LOCALNET_RELAY_PUBLIC_KEY:-}" =~ ^0x[0-9a-f]{96}$ ]]
sed "s/__RELAY_PUBLIC_KEY__/$EEZ_LOCALNET_RELAY_PUBLIC_KEY/" /builder.template.toml > /pbs/builder.toml
printf 'http://%s@relay-api:9062\n' "$EEZ_LOCALNET_RELAY_PUBLIC_KEY" > /pbs/relay-url.txt
curl -fsS http://l1-beacon:5052/eth/v1/beacon/genesis | jq -er .data.genesis_time > /pbs/genesis-time.txt
