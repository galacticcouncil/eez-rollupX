#!/usr/bin/env bash
# Server-local Swarm lifecycle; run with Docker administration permissions.
set -euo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo/deploy/swarm/local"
image=ethpandaops/ethereum-genesis-generator@sha256:017f8bdbd454d2fcf4e0f65f6c64b5bc4c991f5846220e9be188145fa85875db
stack=eez-devnet
prep=eez-devnet-414141-prep
case "${1:-}" in
    reset)
        exec python3 "$repo/deploy/swarm/local/scripts/reset.py" "${@:2}"
        ;;
    up|down|stop|l2-stop|explorer-stop)
        exec python3 "$repo/deploy/swarm/local/runtime.py" "$1"
        ;;
    status-all)
        for component in eez-devnet eez-devnet-pbs eez-devnet-builder eez-devnet-boost eez-devnet-l2 eez-devnet-explorers; do
            docker service ls --filter "label=com.docker.stack.namespace=$component"
        done
        ;;
    explorer-prepare)
        for role in postgres l1 l2; do
            secret="eez-devnet-explorer-$role-password"
            if ! docker secret inspect "$secret" >/dev/null 2>&1; then
                openssl rand -hex 32 | docker secret create "$secret" -
            fi
        done
        for chain in l1 l2; do
            secret="eez-devnet-explorer-$chain-web-secret"
            if ! docker secret inspect "$secret" >/dev/null 2>&1; then
                openssl rand -base64 64 | docker secret create "$secret" -
            fi
        done
        for volume in eez-devnet-explorers-postgres eez-devnet-414141-explorer-cache eez-devnet-424242-explorer-cache; do
            docker volume create "$volume"
        done
        ;;
    explorer-start)
        : "${EEZ_DEVNET_BLOCKSCOUT_IMAGE:?Select the built backend fork image}"
        : "${EEZ_DEVNET_EXPLORER_FRONTEND_IMAGE:?Select a compatible frontend image}"
        components=(explorers)
        case "${EEZ_DEVNET_EXPLORER_ACCESS-overlay}" in
            overlay) ;;
            private-host)
                systemctl is-active --quiet eez-explorer-private-ports.service || {
                    echo 'Install and start explorer-private-ports.service before publishing backends.' >&2
                    exit 1
                }
                components+=(explorers-access)
                ;;
            *) echo 'EEZ_DEVNET_EXPLORER_ACCESS must be overlay or private-host.' >&2; exit 1 ;;
        esac
        definition="$(python3 "$repo/scripts/render-swarm.py" local "${components[@]}")"
        docker stack deploy --detach=true --resolve-image never -c - eez-devnet-explorers <<< "$definition"
        ;;
    prepare)
        if docker service inspect "${prep}_prepare" >/dev/null 2>&1; then
            echo 'Preparation already exists. Inspect its result; never regenerate existing state.' >&2
            exit 1
        fi
        for role in genesis execution beacon validators; do
            docker volume create "eez-devnet-414141-$role"
        done
        if ! docker secret inspect eez-devnet-engine-jwt >/dev/null 2>&1; then
            openssl rand -hex 32 | docker secret create eez-devnet-engine-jwt -
        fi
        definition="$(python3 "$repo/scripts/render-swarm.py" local prepare)"
        docker stack deploy --detach=true -c - "$prep" <<< "$definition"
        echo "Inspect preparation: docker service ps ${prep}_prepare --no-trunc"
        ;;
    start)
        # A completed preparation is required; starting clients never generates genesis.
        state="$(docker service ps --no-trunc --format '{{.CurrentState}}' "${prep}_prepare")"
        [[ "$state" == Complete* ]] || { echo 'Require successful preparation before starting.' >&2; exit 1; }
        definition="$(python3 "$repo/scripts/render-swarm.py" local l1)"
        docker stack deploy --detach=true -c - "$stack" <<< "$definition"
        ;;
    status)
        docker service ls --filter "name=$stack"
        for role in execution beacon validator; do
            docker service ps "${stack}_$role" --no-trunc
        done
        ;;
    check|check-pbs|check-all|check-explorers|probe-pbs)
        exec python3 "$repo/deploy/swarm/local/probes.py" "$1"
        ;;
    builder-start)
        exec python3 "$repo/deploy/swarm/local/builder.py"
        ;;
    l2-deploy)
        : "${EEZ_DEVNET_DEPLOY_IMAGE:?Build and select the deployment image first}"
        if docker service inspect eez-devnet-l2-deploy_deploy >/dev/null 2>&1; then
            echo 'L2 deployment already submitted. Inspect receipts; do not broadcast again.' >&2
            exit 1
        fi
        for role in deployment broadcast node beacon; do
            docker volume create "eez-devnet-424242-$role"
        done
        definition="$(python3 "$repo/scripts/render-swarm.py" local l2-deploy)"
        docker stack deploy --detach=true --resolve-image never -c - eez-devnet-l2-deploy <<< "$definition"
        ;;
    l2-start)
        : "${EEZ_DEVNET_NODE_IMAGE:?Select the built node image}"
        : "${EEZ_DEVNET_SIGNER_IMAGE:?Select the built signer image}"
        state="$(docker service ps --no-trunc --format '{{.CurrentState}}' eez-devnet-l2-deploy_deploy)"
        [[ "$state" == Complete* ]] || { echo 'Require successful L2 deployment before starting.' >&2; exit 1; }
        definition="$(python3 "$repo/scripts/render-swarm.py" local l2)"
        docker stack deploy --detach=true --resolve-image never -c - eez-devnet-l2 <<< "$definition"
        ;;
    l2-status)
        for role in eez-node eez-proof-signer eez-beacon; do
            docker service ps "eez-devnet-l2_$role" --no-trunc
        done
        ;;
    *)
        echo 'usage: bash scripts/local-devnet.sh reset [--yes]|up|down|status-all|check-all|check-explorers|prepare|start|status|check|check-pbs|probe-pbs|stop|builder-start|l2-deploy|l2-start|l2-status|l2-stop|explorer-prepare|explorer-start|explorer-stop' >&2
        exit 2
        ;;
esac
