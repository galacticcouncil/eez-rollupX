#!/usr/bin/env bash
# Export only public chain configuration from a read-only deployment mount.
# Chunk records stay below Docker's log-frame size.
set -euo pipefail
test -f /out/deployment-complete
(cd / && sha256sum -c /out/deployment.sha256) >/dev/null
jq -e '.config.chainId == 696969 and .config.rollupX and .config.hydration' /out/l2-genesis.json >/dev/null
index=0
while IFS= read -r chunk; do
    printf 'EEZ_FORK_CONFIG %s %s\n' "$index" "$chunk"
    index=$((index + 1))
done < <(base64 -w 4096 /out/l2-genesis.json)
