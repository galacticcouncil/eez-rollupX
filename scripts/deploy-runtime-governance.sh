#!/usr/bin/env bash
# Opt-in follow-on to deploy.sh. Public configuration only; use Foundry's
# keystore/hardware signer options. No keys are read, accepted, or printed here.
set -euo pipefail
if (( $# < 3 )); then
    echo "usage: bash scripts/deploy-runtime-governance.sh CONFIG.json GENESIS.json PINS-OUT.json [--account NAME --sender ADDRESS] [--broadcast]" >&2
    exit 2
fi
REPO="$(cd "$(dirname "$0")/.." && pwd)"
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
tuple="$(jq -er --slurpfile preflight "$identity" '
    def release: "(" + ([.runtimeVersion,.releaseHash,.nodeArtifactHash,.guestArtifactHash,.programVKey] | map(tostring) | join(",")) + ")";
    $preflight[0] as $identity |
    "(" + ([.manager,.authority,.source_domain,.min_delay,$identity.chain_id,$identity.genesis_hash,
        $identity.genesis_timestamp,$identity.l2_block_seconds,.min_notice,.cancel_notice] | map(tostring) | join(","))
        + "," + (.genesis_release | release) + ")"
' "$CONFIG")"
if ! output="$(cd "$REPO/contracts" && forge script script/DeployRuntimeGovernance.s.sol:DeployRuntimeGovernance \
    --sig 'run((address,address,bytes32,uint64,uint256,bytes32,uint64,uint64,uint64,uint64,(uint32,bytes32,bytes32,bytes32,bytes32)))' \
    "$tuple" --rpc-url "$EEZ_L1_RPC_URL" "$@")"; then
    printf '%s\n' "$output" >&2
    echo "deployment failed; inspect broadcast receipts and current owner before retrying" >&2
    exit 1
fi
printf '%s\n' "$output"
if ! "$broadcast"; then
    echo "Simulation only. No pins written. Add --broadcast for an intentional devnet handoff."
    exit 0
fi
controller="$(sed -nE 's/.*UPGRADE_CONTROLLER=(0x[0-9a-fA-F]{40}).*/\1/p' <<< "$output" | tail -1)"
schedule="$(sed -nE 's/.*EXECUTION_SCHEDULE=(0x[0-9a-fA-F]{40}).*/\1/p' <<< "$output" | tail -1)"
[[ -n "$controller" && -n "$schedule" ]] || { echo "cannot identify deployment; inspect broadcast receipts before retrying" >&2; exit 1; }
owner="$(cast call "$manager" 'owner()(address)' --rpc-url "$EEZ_L1_RPC_URL")"
[[ "${owner,,}" == "${controller,,}" ]] || { echo "manager handoff incomplete" >&2; exit 1; }
schedule_code="$(cast code "$schedule" --rpc-url "$EEZ_L1_RPC_URL")"
controller_code="$(cast code "$controller" --rpc-url "$EEZ_L1_RPC_URL")"
[[ "$schedule_code" != "0x" && "$controller_code" != "0x" ]] || { echo "deployment code missing" >&2; exit 1; }
schedule_hash="$(cast keccak "$schedule_code")"
controller_hash="$(cast keccak "$controller_code")"
# The allowlist is local operator policy; never populate it from on-chain entries.
# noclobber also protects against a concurrent invocation claiming the same file.
set -o noclobber
jq --arg schedule "$schedule" --arg controller "$controller" \
    --arg schedule_hash "$schedule_hash" --arg controller_hash "$controller_hash" '
    . as $identity |
    {schedule:$schedule, schedule_code_hash:$schedule_hash, controller:$controller,
     controller_code_hash:$controller_hash,
     l2_chain_id:($identity.chain_id | tostring), l2_genesis_hash:$identity.genesis_hash,
     l2_genesis_timestamp:$identity.genesis_timestamp, l2_block_seconds:$identity.l2_block_seconds}
     + $identity.reader_policy
' "$identity" > "$PINS_OUT"
echo "Wrote public reader pins to $PINS_OUT. Independently verify code/build hashes before use."
echo "No node execution path was enabled. Wait for L1 finality before inspecting the schedule."
