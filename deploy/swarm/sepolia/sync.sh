#!/bin/sh
# The two databases share a host with other applications. Leave 256 GiB free.
set -eu
has_space() {
    df -Pk /data | awk 'NR == 2 {ok = ($4 >= 268435456)} END {exit !ok}'
}
has_space || { echo "Insufficient free space on /data" >&2; exit 1; }
"$@" &
client=$!
stop_client() {
    kill -TERM "$client" 2>/dev/null || true
    wait "$client" || true
}
trap 'stop_client; exit 0' TERM INT
while kill -0 "$client" 2>/dev/null; do
    sleep 30 &
    wait "$!"
    if ! has_space; then
        echo "Stopping Sepolia sync to preserve free space" >&2
        stop_client
        exit 1
    fi
done
wait "$client"
