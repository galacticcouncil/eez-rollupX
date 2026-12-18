#!/bin/sh
set -eu
case "${1-}" in node|signer) ;; *) echo 'Expected node or signer.' >&2; exit 2 ;; esac
test "$#" -le 2 || { echo 'Expected role and optional role environment file.' >&2; exit 2; }
if [ "$#" -eq 2 ]; then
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
if [ "$#" -eq 2 ]; then . "$role_env"; fi
set +a
# Each task receives only its own bundle. Unpack it in private tmpfs storage.
umask 077
tls=$(mktemp -d /dev/shm/prover-tls.XXXXXX)
base64 -d < /run/secrets/prover-tls > "$tls/bundle.tar"
tar -xf "$tls/bundle.tar" -C "$tls"
rm "$tls/bundle.tar"
case "$1" in
    signer)
        export EEZ_PROOF_SIGNER_TLS_DIR="$tls"
        exec eez-proof-signer --listen-addr=0.0.0.0:50061 \
            --chain-config=/out/l2-genesis.json \
            --l1-chain-config=/out/l1-genesis.json --max-request-blocks=1024
        ;;
    node)
        export EEZ_PROVER_TLS_DIR="$tls"
        export EEZ_L1_TRUSTED_PEERS="$(cat /pbs/execution-peer.txt)"
        # Enabling debug also registers witness generation on both Composer fronts.
        api="${EEZ_L2_HTTP_API-eth,net,web3,trace}"
        case "$api" in
            eth,net,web3,trace|eth,net,web3,debug,trace) ;;
            *) echo 'Invalid L2 RPC API profile.' >&2; exit 2 ;;
        esac
        exec eez-composer node --chain=/out/l2-genesis.json --datadir=/data/l2 \
            --log.stdout.format=json --log.file.max-files=0 \
            --http --http.addr=0.0.0.0 --http.port=18688 --http.api="$api" \
            --authrpc.addr=127.0.0.1 --authrpc.port=18684 \
            --port=30640 --discovery.port=30640 --discovery.v5.port=30641 \
            --ipcdisable --disable-discovery
        ;;
    *) exit 2 ;;
esac
