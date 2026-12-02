#!/usr/bin/env bash
# Run after canonical counter settlement; inspect all successful posts since admission.
set -euo pipefail
source /rpc.sh
check_l1
sha256sum -c /out/deployment.sha256 >/dev/null
source /out/deployments.env
[[ "$(cast call "$EEZ_ROLLUP_MANAGER_ADDRESS" 'threshold()(uint256)' --rpc-url http://execution:8545 | awk '{print $1}')" == 2 ]]
first="$(jq -er .l1_start /input.json)"
last="$(cast block-number --rpc-url http://execution:8545)"
[[ "$first" =~ ^0x[0-9a-f]{1,16}$ && "$last" =~ ^[0-9]{1,12}$ ]]
((first>=0 && last>=first && last-first<=256))
posts=0
for ((number=first; number<=last; number++)); do
    block="$(cast block "$number" --full --json --rpc-url http://execution:8545)"
    for hash in $(jq -r --arg registry "$EEZ_REGISTRY_ADDRESS" '.transactions[] |
      select((.to // "" | ascii_downcase)==$registry and (.input|startswith("0xe4a480e4"))) | .hash' <<< "$block"); do
        receipt="$(cast receipt "$hash" --json --rpc-url http://execution:8545)"
        [[ "$(jq -er .status <<< "$receipt")" == 0x1 ]] || continue
        [[ "$(jq -er .blockHash <<< "$receipt")" == "$(jq -er .hash <<< "$block")" ]]
        input="$(cast tx "$hash" input --rpc-url http://execution:8545)"
        excluded="$(jq -r '.excluded // empty' /input.json)"
        result="$(python3 /quorum-evidence.py /out/quorum/plan.json "$EEZ_ROLLUP_ID" "$excluded" <<< "$input")"
        echo "EEZ_QUORUM_POST hash=$hash evidence=$result"
        posts=$((posts+1))
    done
done
((posts>0)) || { echo 'No successful threshold-two settlement post observed.' >&2; exit 1; }
echo "EEZ_QUORUM_POSTS_VERIFIED posts=$posts"
