#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
if [[ "${1-}" == fork ]]; then
    shift
    if [[ -n "${EEZ_DEVNET_BIN_DIR-}" ]]; then
        binary="$EEZ_DEVNET_BIN_DIR/eez-devnet"
        [[ -x "$binary" ]] || { echo "Missing $binary; build eez-devnet for this checkout." >&2; exit 1; }
        exec "$binary" "$@"
    fi
    cd "$repo"
    exec cargo +1.96.0 run --locked -p eez-devnet -- "$@"
fi
exec python3 "$repo/deploy/devnet/devnet.py" "$@"
