#!/usr/bin/env bash
# Deploy/resume only the exact six transactions bound to this devnet genesis.
set -euo pipefail
exec python3 "$(cd "$(dirname "$0")" && pwd)/deploy.py"
