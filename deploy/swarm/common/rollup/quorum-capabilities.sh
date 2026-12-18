#!/usr/bin/env bash
set -euo pipefail
source /rpc.sh
check_l1
sha256sum -c /out/deployment.sha256 >/dev/null
set -a
source /out/deployments.env
set +a
umask 077
EEZ_PROVER_TLS_DIR=$(mktemp -d /dev/shm/probe.XXXXXX)
export EEZ_PROVER_TLS_DIR
base64 -d < /run/secrets/prover-tls | tar -xf - -C "$EEZ_PROVER_TLS_DIR"
exec python3 /quorum-capabilities.py
