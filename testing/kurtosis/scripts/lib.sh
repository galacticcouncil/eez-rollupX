#!/usr/bin/env bash
# Kurtosis adapter for the shared validation helpers.
source "$(dirname "${BASH_SOURCE[0]}")/../../network/scripts/lib.sh"

if [[ "${EEZ_USE_LOCAL_DEPLOYMENTS:-0}" != 1 ]]; then
    load_deployment_artifact() {
        kurtosis files download "$ENCLAVE" eez-deployments "$1" >/dev/null
    }

    capture_runtime_log() {
        timeout 30s kurtosis service logs -a "$ENCLAVE" "$1" >"$2" 2>&1
    }

    load_chain_inputs() {
        local endpoint
        EEZ_L2_GENESIS="$1/l2-genesis.json"
        kurtosis files download "$ENCLAVE" el_cl_genesis_data "$1/network" >/dev/null
        EEZ_L1_CHAIN_CONFIG="$1/network/genesis.json"
        endpoint="${EEZ_L1_BEACON_URL:-$(kurtosis port print "$ENCLAVE" cl-1-lighthouse-reth http)}"
        case "$endpoint" in
            http://*|https://*) BEACON_URL="$endpoint" ;;
            ?*) BEACON_URL="http://$endpoint" ;;
            *) echo "missing beacon endpoint" >&2; return 1 ;;
        esac
    }
fi

yaml_value() { # <key> → scalar from the kurtosis args file
    local value
    # `-m1` not `| head -1`: head closes the pipe, grep takes SIGPIPE, and
    # pipefail then fails the whole pipeline.
    value=$(grep -m1 -E "^[[:space:]]*$1:" "${KURTOSIS_ARGS_FILE:-$K/args.yaml}" 2>/dev/null \
        | sed -E 's/^[^:]*:[[:space:]]*//; s/^#.*$//; s/[[:space:]]+#.*$//; s/[[:space:]]+$//') || return 1
    # Callers read simple booleans and integers. Accept either YAML quote
    # style, but do not turn a mismatched quote into an enabled setting.
    case "$value" in
        \"*\"|\'*\') value="${value:1:${#value}-2}" ;;
    esac
    printf '%s\n' "$value"
}
