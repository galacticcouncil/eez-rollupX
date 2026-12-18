#!/usr/bin/env bash
# Build the deployment bytecode as the operator, before any reset or signing.
set -euo pipefail
cd "$(dirname "$0")/../.."
dir=artifacts/swarm/governance
mkdir -p "$dir"
if [[ ! -f $dir/safe.tgz ]]; then
    curl -fsSL --max-time 120 https://registry.npmjs.org/@safe-global/safe-contracts/-/safe-contracts-1.4.1-2.tgz -o "$dir/safe.tgz.part"
    mv "$dir/safe.tgz.part" "$dir/safe.tgz"
fi
forge --version | grep -q 'Version: 1.7.1$'
forge build --root contracts
cargo +1.96.0 build --locked -p hydration-governance --examples --features alloy-provider/reqwest-rustls-tls
python3 deploy/swarm/common/governance.py
