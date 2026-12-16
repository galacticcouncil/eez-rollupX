#!/usr/bin/env bash
# Verify all four explicit endpoints before any transaction or enclave lookup.
explicit_endpoints() {
    local name
    for name in EEZ_DEVNET_L1_RPC EEZ_DEVNET_L2_RPC EEZ_DEVNET_L1_FRONT EEZ_DEVNET_L2_FRONT; do
        case "${!name:-}" in
            http://*|https://*) export "$name" ;;
            *) echo "$name must be an explicit http(s) URL for local deployment checks" >&2; return 1 ;;
        esac
    done
    printf 'Using explicit network endpoints and local deployment bindings\n'
}
explicit_endpoints || return 1
