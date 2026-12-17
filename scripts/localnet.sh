#!/usr/bin/env bash
# Server-local Swarm lifecycle; run with Docker administration permissions.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo/deploy/swarm/localnet"
image=ethpandaops/ethereum-genesis-generator@sha256:017f8bdbd454d2fcf4e0f65f6c64b5bc4c991f5846220e9be188145fa85875db
stack=eez-localnet-l1
prep=eez-localnet-414141-prep
case "${1:-}" in
    upgrade-v1)
        exec python3 "$repo/deploy/swarm/localnet/runtime_upgrade.py" "${@:2}"
        ;;
    validate)
        exec python3 "$repo/deploy/swarm/localnet/validate.py" "${@:2}"
        ;;
    resume)
        exec python3 "$repo/deploy/swarm/localnet/scripts/reset.py" --resume "${@:2}"
        ;;
    reset)
        exec python3 "$repo/deploy/swarm/localnet/scripts/reset.py" "${@:2}"
        ;;
    enable-governance|stage-governance|check-governance)
        exec python3 "$repo/deploy/swarm/localnet/local_governance.py" "$1"
        ;;
    enable-quorum)
        exec python3 "$repo/deploy/swarm/localnet/quorum.py"
        ;;
    fund-reserves)
        exec python3 "$repo/deploy/swarm/localnet/funding.py"
        ;;
    repair-peers)
        exec python3 "$repo/deploy/swarm/localnet/scripts/reset.py" --repair-peers
        ;;
    up|down|stop|l2-stop|explorer-stop)
        exec python3 "$repo/deploy/swarm/localnet/runtime.py" "$1"
        ;;
    status-all)
        for component in eez-localnet-l1 eez-localnet-pbs eez-localnet-builder eez-localnet-boost eez-localnet-hydrationx eez-localnet-hydrationx-signers eez-localnet-peers eez-localnet-explorers; do
            docker service ls --filter "label=com.docker.stack.namespace=$component"
        done
        ;;
    explorer-prepare)
        for role in postgres l1 hydrationx; do
            secret="eez-localnet-explorer-$role-password"
            if ! docker secret inspect "$secret" >/dev/null 2>&1; then
                openssl rand -hex 32 | docker secret create "$secret" -
            fi
        done
        for chain in l1 hydrationx; do
            secret="eez-localnet-explorer-$chain-web-secret"
            if ! docker secret inspect "$secret" >/dev/null 2>&1; then
                openssl rand -base64 64 | docker secret create "$secret" -
            fi
        done
        for volume in eez-localnet-explorers-postgres eez-localnet-414141-explorer-cache eez-localnet-hydrationx-424242-explorer-cache; do
            docker volume create "$volume"
        done
        ;;
    explorer-start)
        : "${EEZ_LOCALNET_BLOCKSCOUT_IMAGE:?Select the built backend fork image}"
        : "${EEZ_LOCALNET_EXPLORER_FRONTEND_IMAGE:?Select a compatible frontend image}"
        components=(explorers)
        case "${EEZ_LOCALNET_EXPLORER_ACCESS-overlay}" in
            overlay) ;;
            private-host)
                systemctl is-active --quiet eez-explorer-private-ports.service || {
                    echo 'Install and start explorer-private-ports.service before publishing backends.' >&2
                    exit 1
                }
                components+=(explorers-access)
                ;;
            *) echo 'EEZ_LOCALNET_EXPLORER_ACCESS must be overlay or private-host.' >&2; exit 1 ;;
        esac
        definition="$(python3 "$repo/scripts/render-swarm.py" localnet "${components[@]}")"
        docker stack deploy --detach=true --resolve-image never -c - eez-localnet-explorers <<< "$definition"
        ;;
    prepare)
        if docker service inspect "${prep}_prepare" >/dev/null 2>&1; then
            echo 'Preparation already exists. Inspect its result; never regenerate existing state.' >&2
            exit 1
        fi
        for role in genesis execution beacon validators; do
            docker volume create "eez-localnet-414141-$role"
        done
        if ! docker secret inspect eez-localnet-engine-jwt >/dev/null 2>&1; then
            openssl rand -hex 32 | docker secret create eez-localnet-engine-jwt -
        fi
        definition="$(python3 "$repo/scripts/render-swarm.py" localnet prepare)"
        docker stack deploy --detach=true -c - "$prep" <<< "$definition"
        echo "Inspect preparation: docker service ps ${prep}_prepare --no-trunc"
        ;;
    start)
        if docker service inspect eez-localnet_execution >/dev/null 2>&1; then
            echo 'Legacy localnet installed. Use its original checkout or plan a full reset.' >&2
            exit 1
        fi
        # A completed preparation is required; starting clients never generates genesis.
        state="$(docker service ps --no-trunc --format '{{.CurrentState}}' "${prep}_prepare")"
        [[ "$state" == Complete* ]] || { echo 'Require successful preparation before starting.' >&2; exit 1; }
        definition="$(python3 "$repo/scripts/render-swarm.py" localnet l1)"
        docker stack deploy --detach=true -c - "$stack" <<< "$definition"
        ;;
    status)
        docker service ls --filter "name=$stack"
        for role in execution beacon validator; do
            docker service ps "${stack}_$role" --no-trunc
        done
        ;;
    check|check-pbs|check-all|check-explorers|check-peers|probe-pbs)
        exec python3 "$repo/deploy/swarm/localnet/probes.py" "$1"
        ;;
    builder-start)
        exec python3 "$repo/deploy/swarm/localnet/builder.py"
        ;;
    l2-deploy)
        : "${EEZ_LOCALNET_DEPLOY_IMAGE:?Build and select the deployment image first}"
        if docker service inspect eez-localnet-hydrationx-deploy_deploy >/dev/null 2>&1; then
            echo 'L2 deployment already submitted. Inspect receipts; do not broadcast again.' >&2
            exit 1
        fi
        for role in deployment broadcast node beacon; do
            docker volume create "eez-localnet-hydrationx-424242-$role"
        done
        definition="$(python3 "$repo/scripts/render-swarm.py" localnet l2-deploy)"
        docker stack deploy --detach=true --resolve-image never -c - eez-localnet-hydrationx-deploy <<< "$definition"
        ;;
    l2-start)
        : "${EEZ_LOCALNET_NODE_IMAGE:?Select the built node image}"
        : "${EEZ_LOCALNET_SIGNER_IMAGE:?Select the built signer image}"
        state="$(docker service ps --no-trunc --format '{{.CurrentState}}' eez-localnet-hydrationx-deploy_deploy)"
        [[ "$state" == Complete* ]] || { echo 'Require successful L2 deployment before starting.' >&2; exit 1; }
        definition="$(python3 "$repo/scripts/render-swarm.py" localnet l2)"
        signers="$(python3 "$repo/scripts/render-swarm.py" localnet signers)"
        docker stack deploy --detach=true --resolve-image never -c - eez-localnet-hydrationx-signers <<< "$signers"
        docker stack deploy --detach=true --resolve-image never -c - eez-localnet-hydrationx <<< "$definition"
        ;;
    l2-status)
        docker stack ps eez-localnet-hydrationx-signers --no-trunc
        for role in composer beacon; do
            docker service ps "eez-localnet-hydrationx_$role" --no-trunc
        done
        ;;
    *)
        echo 'usage: bash scripts/localnet.sh reset [--yes]|resume|upgrade-v1 {schedule,install,probe,verify} REVISION|validate [smoke|extended]|enable-quorum|stage-governance|enable-governance|check-governance|fund-reserves|repair-peers|up|down|status-all|check-all|check-explorers|check-peers|prepare|start|status|check|check-pbs|probe-pbs|stop|builder-start|l2-deploy|l2-start|l2-status|l2-stop|explorer-prepare|explorer-start|explorer-stop' >&2
        exit 2
        ;;
esac
