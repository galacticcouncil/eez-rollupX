#!/usr/bin/env bash
# Read-only observation of an existing local fixture network. Never reprepare it.
set -euo pipefail
source /rpc.sh
source /pbs-peers.sh
check_l1
test -s /pbs/builder.toml
test -s /pbs/relay-url.txt
proof="$(peer_bindings "$(printf '0x%x' "$EEZ_L1_CHAIN_ID")")"
echo "EEZ_BUILDER_BINDINGS $proof"
