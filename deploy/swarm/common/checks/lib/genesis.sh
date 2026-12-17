#!/usr/bin/env bash
# Two explicit metadata layouts, normalized to the same expected-genesis receipt.
set -euo pipefail
expected_genesis() {
    local root=${EEZ_GENESIS_ROOT:-/public} chain=${EEZ_L1_CHAIN_ID:?Missing expected chain ID}
    [[ "$chain" =~ ^[1-9][0-9]{0,9}$ ]] || return 2
    case "${EEZ_GENESIS_SOURCE:?Missing genesis metadata layout}" in
        prepared)
            test -f "$root/prepared" || return 2
            (cd "$root" && sha256sum -c genesis.sha256 >/dev/null) || return 2
            jq -ce --argjson chain "$chain" 'select(.l1_chain_id == $chain)' "$root/prepared.json" || return 2
            ;;
        fixture)
            [[ "$(jq -er .config.chainId "$root/metadata/genesis.json")" == "$chain" ]] || return 2
            jq -ce --argjson chain "$chain" '{l1_chain_id:$chain,
              genesis_hash:.latest_execution_payload_header.block_hash,
              genesis_validators_root:.genesis_validators_root,genesis_time:(.genesis_time|tonumber)}' \
              "$root/parsed/parsedConsensusGenesis.json" || return 2
            ;;
        *) echo 'Unsupported genesis metadata layout.' >&2; return 2 ;;
    esac
}
