#!/usr/bin/env bash
# Opt-in follow-on to deploy.sh. Public configuration only; use Foundry's
# keystore/hardware signer options. No keys are read, accepted, or printed here.
set -euo pipefail
if (( $# < 3 )); then
    echo "usage: bash scripts/governance/deploy-runtime-governance.sh CONFIG.json GENESIS.json PINS-OUT.json [--account NAME --sender ADDRESS] [--broadcast]" >&2
    exit 2
fi
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
config_source="$(realpath "$1")"
GENESIS="$(realpath "$2")"
PINS_OUT="$3"
shift 3
: "${EEZ_L1_RPC_URL:?set EEZ_L1_RPC_URL}"
[[ ! -e "$PINS_OUT" ]] || { echo "refusing to overwrite $PINS_OUT" >&2; exit 1; }
[[ -d "$(dirname "$PINS_OUT")" ]] || { echo "pins output directory must already exist" >&2; exit 1; }
broadcast=false
for argument in "$@"; do
    case "$argument" in
        --broadcast) broadcast=true ;;
        --private-key|--private-key=*|--mnemonic*|--rpc-url*|--sig*|--resume|--skip-simulation)
            echo "unsupported option: use an external Foundry signer; keep the pinned RPC, signature, and simulation" >&2
            exit 2 ;;
    esac
done
# Validate and deploy from the same public config even if the operator edits it
# while Forge is running. Keep large release allowlists out of command arguments.
work_dir="$(mktemp -d)"
CONFIG="$work_dir/config.json"
identity="$work_dir/identity.json"
trap 'rm -f -- "$CONFIG" "$identity"; rmdir -- "$work_dir"' EXIT
cp -- "$config_source" "$CONFIG"
expected_chain="$(jq -er '.l1_chain_id' "$CONFIG")"
actual_chain="$(cast chain-id --rpc-url "$EEZ_L1_RPC_URL")"
[[ "$expected_chain" == "$actual_chain" ]] || { echo "L1 chain id mismatch" >&2; exit 1; }
# Rust uses the same genesis/header construction as the L2 node. Run after
# deploy.sh has finalized genesis.json's timestamp and fork configuration.
(cd "$REPO" && cargo +1.96.0 run --quiet --locked -p hydration-governance --example genesis_identity -- "$GENESIS" "$CONFIG") > "$identity"
manager="$(jq -er '.manager' "$CONFIG")"
registry="$(jq -er '.eez_registry' "$CONFIG")"
rollup_id="$(jq -er '.rollup_id' "$CONFIG")"
actual_registry="$(cast call "$manager" 'EEZContract()(address)' --rpc-url "$EEZ_L1_RPC_URL")"
actual_id="$(cast call "$manager" 'rollupId()(uint64)' --rpc-url "$EEZ_L1_RPC_URL" | awk '{print $1}')"
[[ "${registry,,}" == "${actual_registry,,}" && "$rollup_id" == "$actual_id" ]] || {
    echo "manager registry/rollup pin mismatch" >&2; exit 1;
}
# Legacy cadence settings are optional assertions against the rendered genesis.
block_seconds="$(jq -er '.l2_block_seconds' "$identity")"
if jq -e 'has("l2_block_seconds")' "$CONFIG" >/dev/null; then
    [[ "$(jq -r '.l2_block_seconds' "$CONFIG")" == "$block_seconds" ]] || {
        echo "configured L2 cadence disagrees with genesis" >&2; exit 1;
    }
fi
if [[ -v EEZ_L2_BLOCK_TIME_MS && "$EEZ_L2_BLOCK_TIME_MS" != "${block_seconds}000" ]]; then
    echo "EEZ_L2_BLOCK_TIME_MS disagrees with genesis" >&2; exit 1
fi
# Require explicit opt-in to both ownership transfers and a network-specific
# finality budget. Solidity repeats the role and timing checks before broadcast.
admin="$(jq -er '.manager_proxy_admin' "$CONFIG")"
roles="$(jq -er '
    def address: type == "string" and test("^0x[0-9a-fA-F]{40}$") and . != ("0x" + "0"*40);
    def seconds: type == "number" and . > 0 and . == floor and . <= 9007199254740991;
    (if has("min_delay") then .min_delay else 86400 end) as $delay |
    if ([.manager,.manager_proxy_admin,.authority,.technical_committee] | all(address)) and
        (.authority | ascii_downcase) != (.technical_committee | ascii_downcase) and
        (.source_domain | type == "string" and test("^0x[0-9a-fA-F]{64}$")) and
        ([$delay,.min_notice,.cancel_notice,.finality_budget] | all(seconds)) and
        .cancel_notice > .finality_budget and .min_notice > 2 * $delay + .cancel_notice
    then "(" + ([.manager,.manager_proxy_admin,.authority,.source_domain,.technical_committee,$delay] | map(tostring) | join(",")) + ")"
    else error("invalid governance roles or timing margins") end
' "$CONFIG")"
tuple="$(jq -er --arg roles "$roles" --slurpfile preflight "$identity" '
    def release: "(" + ([.runtimeVersion,.releaseHash,.nodeArtifactHash,.guestArtifactHash,.programVKey] | map(tostring) | join(",")) + ")";
    $preflight[0] as $identity |
    "(" + ([$roles,$identity.chain_id,$identity.genesis_hash,
        $identity.genesis_timestamp,$identity.l2_block_seconds,.min_notice,.cancel_notice,.finality_budget] | map(tostring) | join(","))
        + "," + (.genesis_release | release) + ")"
' "$CONFIG")"
if ! output="$(cd "$REPO/contracts" && forge script script/DeployRuntimeGovernance.s.sol:DeployRuntimeGovernance \
    --sig 'run(((address,address,address,bytes32,address,uint64),uint256,bytes32,uint64,uint64,uint64,uint64,uint64,(uint32,bytes32,bytes32,bytes32,bytes32)))' \
    "$tuple" --slow --rpc-url "$EEZ_L1_RPC_URL" "$@")"; then
    printf '%s\n' "$output" >&2
    echo "deployment failed; inspect broadcast receipts and current owner before retrying" >&2
    exit 1
fi
printf '%s\n' "$output"
if ! "$broadcast"; then
    echo "Simulation only. Deployment preflight passed. No handoff or pins written. Add --broadcast for an intentional devnet handoff."
    exit 0
fi
executor="$(sed -nE 's/.*GOVERNANCE_EXECUTOR=(0x[0-9a-fA-F]{40}).*/\1/p' <<< "$output" | tail -1)"
schedule="$(sed -nE 's/.*EXECUTION_SCHEDULE=(0x[0-9a-fA-F]{40}).*/\1/p' <<< "$output" | tail -1)"
[[ -n "$executor" && -n "$schedule" ]] || { echo "cannot identify deployment; inspect broadcast receipts before retrying" >&2; exit 1; }
schedule_code="$(cast code "$schedule" --rpc-url "$EEZ_L1_RPC_URL")"
executor_code="$(cast code "$executor" --rpc-url "$EEZ_L1_RPC_URL")"
[[ "$schedule_code" != "0x" && "$executor_code" != "0x" ]] || { echo "deployment code missing" >&2; exit 1; }
schedule_hash="$(cast keccak "$schedule_code")"
executor_hash="$(cast keccak "$executor_code")"
controller="$(cast call "$schedule" 'CONTROLLER()(address)' --rpc-url "$EEZ_L1_RPC_URL")"
[[ "${controller,,}" == "${executor,,}" ]] || { echo "wrong schedule executor" >&2; exit 1; }
# Simulate the handoff against the confirmed contracts before signing either transfer.
if ! (cd "$REPO/contracts" && forge script script/DeployGovernanceExecutor.s.sol:DeployGovernanceExecutor \
    --sig 'handoff((address,address,address,bytes32,address,uint64),address)' \
    "$roles" "$executor" --slow --rpc-url "$EEZ_L1_RPC_URL" "$@"); then
    echo "handoff failed; inspect both owners and receipts before retrying" >&2
    exit 1
fi
for target in "$manager" "$admin"; do
    owner="$(cast call "$target" 'owner()(address)' --rpc-url "$EEZ_L1_RPC_URL")"
    [[ "${owner,,}" == "${executor,,}" ]] || { echo "governance handoff incomplete; inspect both owners" >&2; exit 1; }
done
# The allowlist is local operator policy; never populate it from on-chain entries.
# noclobber also protects against a concurrent invocation claiming the same file.
set -o noclobber
jq --arg schedule "$schedule" --arg executor "$executor" \
    --arg schedule_hash "$schedule_hash" --arg executor_hash "$executor_hash" '
    . as $identity |
    {schedule:$schedule, schedule_code_hash:$schedule_hash, controller:$executor,
     controller_code_hash:$executor_hash,
     l2_chain_id:($identity.chain_id | tostring), l2_genesis_hash:$identity.genesis_hash,
     l2_genesis_timestamp:$identity.genesis_timestamp, l2_block_seconds:$identity.l2_block_seconds}
     + $identity.reader_policy
' "$identity" > "$PINS_OUT"
echo "Wrote public reader pins to $PINS_OUT. Independently verify code/build hashes before use."
echo "No node execution path was enabled. Wait for L1 finality before inspecting the schedule."
