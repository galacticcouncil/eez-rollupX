#!/usr/bin/env bash
# State-changing local test; all signing identities are public fixtures.
set -euo pipefail
test -f /out/deployment-complete
sha256sum -c /out/deployment.sha256 >/dev/null
source /l2-fixtures.env
export EEZ_USE_LOCAL_DEPLOYMENTS=1
export EEZ_DEPLOYMENTS_FILE=/out/deployments.env
export EEZ_L2_GENESIS=/out/l2-genesis.json
export EEZ_L1_CHAIN_CONFIG=/out/l1-genesis.json
export EEZ_DEVNET_L1_RPC=http://execution:8545
export EEZ_DEVNET_L2_RPC=http://composer:18688
export EEZ_DEVNET_L1_FRONT=http://composer:18999
export EEZ_DEVNET_L2_FRONT=http://composer:18998
export EEZ_L1_BEACON_URL=http://l1-beacon:5052
export EEZ_CI_RESULT_DIR=/evidence
mode="${1-smoke}"
case "$mode" in
    smoke)
        export EEZ_PROTOCOL_SCENARIOS='counter counterL2 nestedCounter'
        export EEZ_PROTOCOL_SUITE_TIMEOUT=1800
        target_eth=5
        ;;
    extended)
        export EEZ_PROTOCOL_SCENARIOS=all
        export EEZ_PROTOCOL_SUITE_TIMEOUT=7200
        export EEZ_FEES_L1_TO_L2_ENABLED=true EEZ_FEES_L2_TO_L1_ENABLED=true
        export EEZ_RUNTIME_LOG_DIR=/events
        test -r /events/eez-node.log && test -r /events/eez-proof-signer.log || {
            echo "Extended validation needs the localnet event collector" >&2
            exit 1
        }
        # One ETH per pinned Core worker, nine ten-ETH source accounts and setup gas.
        workers=$(find eez-core-protocol/script/e2e/scenarios -mindepth 3 -name 'E2E*.s.sol' \
            -not -path '*/shared/*' -print | wc -l)
        (( workers > 0 ))
        target_eth=$((workers + 100))
        ;;
    *) echo "Expected smoke or extended" >&2; exit 2 ;;
esac
export EEZ_PROTOCOL_MAX_PARALLEL=1 EEZ_PROTOCOL_VERIFY_WORKERS=1

[[ "$(timeout 10 cast chain-id --rpc-url "$EEZ_DEVNET_L1_RPC")" == 414141 ]]
[[ "$(timeout 10 cast chain-id --rpc-url "$EEZ_DEVNET_L2_RPC")" == 424242 ]]
# A fresh external evidence volume prevents overwriting a preceding run.
mkdir /evidence/started
finish() {
    local status=$?
    if [[ "$mode" == extended ]]; then
        cp /events/*.log /evidence/ || status=1
    fi
    printf '%s\n' "$status" > /evidence/exit-code
    exit "$status"
}
trap finish EXIT

forge --version > /evidence/foundry-version
sha256sum /usr/local/bin/e2e-causal-verify /usr/local/bin/verify_blob_evidence \
    > /evidence/verifiers.sha256
git rev-parse HEAD > /evidence/configuration-revision
# git archive omits the submodule pointer. Restore it in the disposable
# container so both this check and the shared runner use the mounted Core repo.
if [[ ! -e eez-core-protocol/.git ]]; then
    printf '%s\n' 'gitdir: ../.git/modules/eez-core-protocol' > eez-core-protocol/.git
fi
git -C eez-core-protocol rev-parse HEAD > /evidence/protocol-revision
# The mounted Git metadata identifies the checkout. Compare the image's tracked
# contracts and scenario scripts to those objects before spending fixture funds.
if [[ "$(< /evidence/protocol-revision)" != "$(git ls-tree HEAD eez-core-protocol | awk '{print $3}')" ]] ||
   ! git -C eez-core-protocol diff --quiet HEAD -- src script foundry.toml; then
    echo "Validation image and checkout must use the same Core pin" >&2
    exit 1
fi
cp /out/deployment.sha256 /evidence/
printf '%s\n' "${EEZ_VALIDATION_IMAGES:-null}" > /evidence/images.json
printf '%s\n' "$mode" > /evidence/mode
printf '%s\n' "$EEZ_PROTOCOL_SCENARIOS" > /evidence/scenarios
# Record only public bindings. Never copy a role environment into evidence.
( source "$EEZ_DEPLOYMENTS_FILE"; printf '%s\n' "${EEZ_ROLLUP_ID:?}" ) > /evidence/rollup-id

# Use the runner's existing public account #2, separate from the poster.
export PK=0x5de4111afa1a4b94908f83103eb1f1706367c2e68ca870fc3fb9a804cdab365a
sender=$(cast wallet address --private-key "$PK")
balance=$(timeout 10 cast balance "$sender" --rpc-url "$EEZ_DEVNET_L1_RPC")
[[ "$balance" =~ ^[0-9]+$ ]]
deficit=$(echo "$target_eth * 10^18 - $balance" | bc)
if [[ "$deficit" =~ ^[1-9][0-9]*$ ]]; then
    funding=$(timeout 20 cast send "$sender" --value "$deficit" --gas-limit 21000 \
        --private-key "$EEZ_L1_POSTER_KEY" --rpc-url "$EEZ_DEVNET_L1_RPC" --async)
    printf '%s\n' "$funding" > /evidence/funding-transaction
    timeout 120 cast receipt "$funding" --confirmations 1 --json \
        --rpc-url "$EEZ_DEVNET_L1_RPC" > /evidence/funding-receipt.json
    jq -e '.status == "0x1"' /evidence/funding-receipt.json >/dev/null
fi
if [[ "$mode" == extended ]]; then
    timeout 5400 bash testing/network/scripts/verify-cross-chain-waves.sh
fi
bash testing/network/scripts/run-protocol-e2e.sh
if [[ "$mode" == extended ]]; then
    jq -e --argjson count "$workers" '
        .suite.complete == true and .suite.selected == $count and .suite.discovered == $count and
        .suite.excluded_from_all == [] and (.passed | length == $count) and
        .failed == [] and .skipped == []
    ' /evidence/protocol-e2e/summary.json >/dev/null
fi
