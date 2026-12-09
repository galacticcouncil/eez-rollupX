#!/usr/bin/env bash
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
case "${1-}" in
    fork) shift ;;
    ''|-h|--help)
        echo 'Usage: scripts/devnet.sh fork --fork-url URL --l1-url URL --chain-config FILE [options]'
        exit 0
        ;;
    *) echo "Unknown devnet command: $1. Use 'fork' (or --help)." >&2; exit 2 ;;
esac
if [[ -n "${EEZ_DEVNET_BIN_DIR-}" ]]; then
    binary="$EEZ_DEVNET_BIN_DIR/eez-devnet"
    [[ -x "$binary" ]] || { echo "Missing $binary; build eez-devnet for this checkout." >&2; exit 1; }
    exec "$binary" "$@"
fi
cd "$repo"
exec cargo +1.96.0 run --locked -p eez-devnet -- "$@"
