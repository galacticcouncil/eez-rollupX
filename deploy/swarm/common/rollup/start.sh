#!/bin/sh
set -eu
case "${1-}" in node|signer) ;; *) echo 'Expected node or signer.' >&2; exit 2 ;; esac
test "$#" -le 3 || { echo 'Expected role, optional role file and optional runtime document digest.' >&2; exit 2; }
if [ "$#" -ge 2 ]; then
    test -n "$2" && test -r "$2" || { echo 'Role environment file is not readable.' >&2; exit 2; }
    case "$2" in */*) role_env=$2 ;; *) role_env=./$2 ;; esac
fi
test -f /out/deployment-complete
(cd / && sha256sum -c /out/deployment.sha256)
set -a
. /out/deployments.env
# Quorum bindings are public and published separately from immutable genesis.
if [ -f /out/quorum/ready ]; then
    (cd /out/quorum && sha256sum -c bindings.sha256)
    case "$1" in
        node) . /out/quorum/node.env ;;
        signer)
            case "${EEZ_SIGNER_INDEX-1}" in
                1) ;;
                2|3) . "/out/quorum/member-${EEZ_SIGNER_INDEX}.env" ;;
                *) echo 'Invalid signer index.' >&2; exit 2 ;;
            esac
            ;;
    esac
elif [ "${EEZ_SIGNER_INDEX-1}" != 1 ]; then
    echo 'Quorum bindings are not published.' >&2; exit 1
fi
# Local stacks pass their public fixtures; Lark can mount a role-specific secret.
# Keep process environment -> deployment bindings -> role file precedence.
if [ "$#" -ge 2 ]; then . "$role_env"; fi
set +a
chain=/out/l2-genesis.json
if [ "$#" -eq 3 ]; then
    # The original deployment stays read-only. Never fall back on a missing upgrade.
    case "$3" in *[!0-9a-f]*) exit 2 ;; esac
    test "${#3}" -eq 64
    chain=/runtime-v1.json
    printf '%s  %s\n' "$3" "$chain" | sha256sum -c -
fi
case "$1" in
    signer)
        exec eez-proof-signer --listen-addr=0.0.0.0:50061 \
            --chain-config="$chain" \
            --l1-chain-config=/out/l1-genesis.json --max-request-blocks=1024
        ;;
    node)
        export EEZ_L1_TRUSTED_PEERS="$(cat /pbs/execution-peer.txt)"
        # Enabling debug also registers witness generation on both Composer fronts.
        api="${EEZ_L2_HTTP_API-eth,net,web3,trace}"
        case "$api" in
            eth,net,web3,trace|eth,net,web3,debug,trace) ;;
            *) echo 'Invalid L2 RPC API profile.' >&2; exit 2 ;;
        esac
        exec eez-composer node --chain="$chain" --datadir=/data/l2 \
            --log.stdout.format=json --log.file.max-files=0 \
            --http --http.addr=0.0.0.0 --http.port=18688 --http.api="$api" \
            --authrpc.addr=127.0.0.1 --authrpc.port=18684 \
            --port=30640 --discovery.port=30640 --discovery.v5.port=30641 \
            --ipcdisable --disable-discovery
        ;;
    *) exit 2 ;;
esac
