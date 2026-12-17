#!/usr/bin/env bash
set -euo pipefail
[[ "${EEZ_BEACON_FEE_RECIPIENT:?Missing fee recipient}" =~ ^0x[0-9a-fA-F]{40}$ ]]
peer="$(< /pbs/beacon-peer.txt)"
if [[ ${EEZ_BEACON_BOOTSTRAP_ENR+x} ]]; then
    bootstrap=$EEZ_BEACON_BOOTSTRAP_ENR
elif [[ -f /pbs/beacon-enr.txt ]]; then
    bootstrap="$(< /pbs/beacon-enr.txt)"
else
    bootstrap=$peer
fi
[[ "$peer" =~ ^/dns4/l1-beacon/tcp/9000/p2p/[a-zA-Z0-9]+$ ]]
[[ "$bootstrap" == "$peer" || "$bootstrap" =~ ^enr:[a-zA-Z0-9_-]{64,2048}$ ]] || {
    echo 'Invalid beacon bootstrap ENR.' >&2; exit 1;
}
exec lighthouse bn --testnet-dir=/genesis/metadata --datadir=/beacon \
    --logfile-max-number=0 \
    --execution-endpoint=http://composer:18551 --execution-jwt=/run/secrets/engine-jwt \
    --http --http-address=0.0.0.0 --http-port=5252 --enable-private-discovery \
    --boot-nodes="$bootstrap" --libp2p-addresses="$peer" \
    --enr-address="${HOSTNAME:?Missing Docker task hostname}" --discovery-port=9000 --enr-udp-port=9000 --disable-enr-auto-update \
    --checkpoint-sync-url=http://l1-beacon:5052 --supernode --subscribe-all-subnets \
    --suggested-fee-recipient="$EEZ_BEACON_FEE_RECIPIENT"
