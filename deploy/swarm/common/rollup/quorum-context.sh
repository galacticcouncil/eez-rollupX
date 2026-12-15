#!/usr/bin/env bash
# Read-only deployment/owner snapshot. No keys enter this job.
set -euo pipefail
trap 'echo "Quorum context failed at line $LINENO." >&2' ERR
source /rpc.sh
check_l1
test -f /out/deployment-complete
sha256sum -c /out/deployment.sha256 >/dev/null
source /out/deployments.env
EEZ_ATTESTER_ADDRESS=${EEZ_ATTESTER_ADDRESS,,}
EEZ_REGISTRY_ADDRESS=${EEZ_REGISTRY_ADDRESS,,}
EEZ_ECDSA_PROOF_SYSTEM_ADDRESS=${EEZ_ECDSA_PROOF_SYSTEM_ADDRESS,,}
EEZ_ROLLUP_MANAGER_ADDRESS=${EEZ_ROLLUP_MANAGER_ADDRESS,,}
url=http://execution:8545
sender="$(jq -er .sender /input.json)"
[[ "$sender" =~ ^0x[0-9a-f]{40}$ ]]
manager=${EEZ_ROLLUP_MANAGER_ADDRESS:?}
owner="$(cast call "$manager" 'owner()(address)' --rpc-url "$url" | tr '[:upper:]' '[:lower:]')"
threshold="$(cast call "$manager" 'threshold()(uint256)' --rpc-url "$url" | awk '{print $1}')"
# Only the original owner may start a migration. Once activated the original
# signed plan is reconciled even after a governance handoff.
[[ "$threshold" == 2 || ( "$threshold" == 1 && "$owner" == "$sender" ) ]]
[[ "$(cast call "$EEZ_ECDSA_PROOF_SYSTEM_ADDRESS" 'signer()(address)' --rpc-url "$url" | tr '[:upper:]' '[:lower:]')" == "$EEZ_ATTESTER_ADDRESS" ]]
[[ "$(cast call "$manager" 'verificationKey(address)(bytes32)' "$EEZ_ECDSA_PROOF_SYSTEM_ADDRESS" --rpc-url "$url")" == "$EEZ_VKEY" ]]
profile="$(eez-genesis-block-hash /out/l2-genesis.json --network-profile /out/l1-genesis.json)"
bytecode="$(forge inspect --root /repo/contracts ECDSAProofSystem bytecode)"
block="$(rpc eth_getBlockByNumber '["latest",false]' | jq -e .result)"
nonce="$(rpc eth_getTransactionCount "[\"$sender\",\"latest\"]" | jq -er .result)"
pending="$(rpc eth_getTransactionCount "[\"$sender\",\"pending\"]" | jq -er .result)"
[[ "$nonce" == "$pending" ]]
jq -nc --argjson threshold "$threshold" --arg sender "$sender" --arg owner "$owner" --arg manager "$manager" \
 --arg registry "$EEZ_REGISTRY_ADDRESS" --arg attester "$EEZ_ATTESTER_ADDRESS" \
 --arg proof_system "$EEZ_ECDSA_PROOF_SYSTEM_ADDRESS" --arg vkey "$EEZ_VKEY" \
 --arg network_profile "$profile" --arg bytecode "$bytecode" --arg nonce "$nonce" --arg pending_nonce "$pending" \
 --arg balance "$(rpc eth_getBalance "[\"$sender\",\"latest\"]" | jq -er .result)" \
 --arg base_fee "$(jq -er .baseFeePerGas <<< "$block")" \
 '{schema:1,threshold:$threshold,sender:$sender,owner:$owner,manager:$manager,registry:$registry,
 attester:$attester,proof_system:$proof_system,vkey:$vkey,network_profile:$network_profile,
 bytecode:$bytecode,nonce:$nonce,pending_nonce:$pending_nonce,balance:$balance,base_fee:$base_fee}' |
 sed 's/^/EEZ_QUORUM_CONTEXT /'
