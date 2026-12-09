#!/usr/bin/env bash
set -euo pipefail
source /rpc.sh
check_l1
sha256sum -c /out/deployment.sha256 >/dev/null
set -a
source /out/deployments.env
set +a
exec python3 /quorum-capabilities.py
