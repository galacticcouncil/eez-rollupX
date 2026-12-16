#!/usr/bin/env bash
# Explicit Swarm/public bindings work without a Kurtosis package in the image.
case "${EEZ_USE_LOCAL_DEPLOYMENTS:-0}" in
    1)
        source "$REPO/testing/network/scripts/endpoints.sh" >/dev/null
        source "$REPO/testing/network/scripts/lib.sh"
        ;;
    0)
        K="$REPO/testing/kurtosis"
        ENCLAVE="${KURTOSIS_ENCLAVE:-eez-ci}"
        source "$K/ports.sh" >/dev/null
        source "$K/scripts/lib.sh"
        ;;
    *) echo "EEZ_USE_LOCAL_DEPLOYMENTS must be 0 or 1" >&2; exit 1 ;;
esac
