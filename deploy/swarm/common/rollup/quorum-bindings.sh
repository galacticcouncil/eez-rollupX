#!/usr/bin/env bash
# Validate registrations on canonical and embedded L1 before publishing a roster.
set -euo pipefail
trap 'echo "Quorum binding check failed at line $LINENO." >&2' ERR
umask 022
source /rpc.sh
check_l1
sha256sum -c /out/deployment.sha256 >/dev/null
source /out/deployments.env
[[ "$(jq -er .manager /input.json)" == "$EEZ_ROLLUP_MANAGER_ADDRESS" ]]
[[ "$(jq -er .registry /input.json)" == "$EEZ_REGISTRY_ADDRESS" ]]
jq -e '.members|length==3' /input.json >/dev/null
registered() {
local url index member system
for url in http://execution:8545 http://eez-node:18999; do
    [[ "$(cast chain-id --rpc-url "$url")" == "$EEZ_L1_CHAIN_ID" ]] || return 1
    for index in 0 1 2; do
        member="$(jq -c --argjson i "$index" '.members[$i]' /input.json)" || return 1
        system="$(jq -er .proof_system <<< "$member")" || return 1
        [[ "$(cast call "$system" 'signer()(address)' --rpc-url "$url" | tr '[:upper:]' '[:lower:]')" == "$(jq -er .attester <<< "$member")" ]] || return 1
        [[ "$(cast call "$EEZ_ROLLUP_MANAGER_ADDRESS" 'verificationKey(address)(bytes32)' "$system" --rpc-url "$url")" == "$(jq -er .vkey <<< "$member")" ]] || return 1
    done
done
}
deadline=$((SECONDS+1800))
until registered >/dev/null 2>&1; do
    ((SECONDS<deadline)) || { echo 'Embedded L1 has not imported quorum registrations.' >&2; exit 1; }
    sleep 3
done
if [[ "${EEZ_QUORUM_CHECK_ONLY-0}" == 1 ]]; then
    [[ "$(cast call "$EEZ_ROLLUP_MANAGER_ADDRESS" 'threshold()(uint256)' --rpc-url http://execution:8545 | awk '{print $1}')" == 2 ]]
    echo 'EEZ_QUORUM_REGISTERED threshold=2 members=3'
    exit 0
fi
# mkdir is an atomic claim; no second controller can replace a partial publish.
if [[ -d /out/quorum ]]; then
    cmp /input.json /out/quorum/plan.json
    test -f /out/quorum/ready
    (cd /out/quorum && sha256sum -c bindings.sha256)
    exit 0
fi
mkdir /out/quorum
cp /input.json /out/quorum/plan.json
for index in 2 3; do
    jq -r --argjson i "$((index-1))" '.members[$i] |
      "EEZ_ATTESTER_ADDRESS=\(.attester)\nEEZ_PROOF_SYSTEM=\(.proof_system)\nEEZ_ECDSA_PROOF_SYSTEM_ADDRESS=\(.proof_system)\nEEZ_VKEY=\(.vkey)"' \
      /input.json > "/out/quorum/member-$index.env"
done
printf 'EEZ_PROVERS=%s\n' "$(jq -er .roster /input.json)" > /out/quorum/node.env
(cd /out/quorum && sha256sum node.env member-2.env member-3.env > bindings.sha256)
touch /out/quorum/ready
echo 'EEZ_QUORUM_BINDINGS_PUBLISHED members=3'
