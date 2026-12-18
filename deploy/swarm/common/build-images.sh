#!/usr/bin/env bash
# Build and publish manual staging images; never update release/latest tags.
set -euo pipefail
root="$(git rev-parse --show-toplevel)"
cd "$root"
prefix="${1:?usage: build-images.sh ghcr.io/OWNER/NAME NEW_OUTPUT_DIRECTORY}"
output="${2:?usage: build-images.sh ghcr.io/OWNER/NAME NEW_OUTPUT_DIRECTORY}"
[[ "$prefix" =~ ^ghcr\.io/[a-z0-9][a-z0-9-]*/[a-z0-9][a-z0-9._-]*$ ]] || exit 2
git diff --quiet HEAD
[[ -z "$(git ls-files --others --exclude-standard -- Cargo.toml Cargo.lock crates scripts contracts eez-core-protocol Dockerfile.runtime deploy/Dockerfile.deploy deploy/Dockerfile.deploy.dockerignore)" ]]
revision="$(git rev-parse HEAD)"
protocol="$(git ls-tree HEAD eez-core-protocol | awk '{print $3}')"
[[ "$(git -C eez-core-protocol rev-parse --show-toplevel)" == "$root/eez-core-protocol" ]]
[[ "$(git -C eez-core-protocol rev-parse HEAD)" == "$protocol" ]]
git submodule foreach --recursive --quiet 'git diff --quiet HEAD'
[[ "$(docker info --format '{{.Architecture}}')" == x86_64 ]]
[[ "$(docker buildx inspect default | awk '$1 == "Driver:" {print $2}')" == docker ]]
source_url="$(git remote get-url origin | sed -E 's#^git@github.com:#https://github.com/#; s#\.git$##')"
[[ "$source_url" =~ ^https://github\.com/[^/]+/[^/]+$ ]]
mkdir "$output"
output="$(cd "$output" && pwd)"
work="$(mktemp -d /tmp/eez-manual-images.XXXXXXXX)"
container=''
cleanup() {
    if [[ -n "$container" ]]; then docker rm "$container" >/dev/null; fi
    rm -rf "$work"
}
trap cleanup EXIT
mkdir "$work/context" "$work/bin"
# Only tracked, committed sources enter the context; operator files never do.
git archive "$revision" | tar -x -C "$work/context"
while read -r commit path rest; do
    [[ "$commit" == [0-9a-f]* && "$path" != /* && "$path" != *..* ]]
    mkdir -p "$work/context/$path"
    git -C "$path" archive "$commit" | tar -x -C "$work/context/$path"
done < <(git submodule status --recursive)
tag="manual-$(date -u +%y%m%d%H%M)-$revision"
labels=(--label "org.opencontainers.image.source=$source_url"
        --label "org.opencontainers.image.revision=$revision"
        --label "io.eez.protocol.revision=$protocol"
        --label io.eez.build.profile=release --label io.eez.build.method=manual)
build=(docker buildx build --builder default --platform linux/amd64 --load --provenance=false
       --resource cpu-period=100000 --resource cpu-quota=600000
       --resource memory=24g --resource memory-swap=24g "${labels[@]}")
node="$prefix-node:$tag"
signer="$prefix-proof-signer:$tag"
deploy="$prefix-deploy:$tag"
runtime=("${build[@]}" -f "$work/context/Dockerfile.runtime"
         --build-arg RUST_IMAGE=rust:1.96.0-bookworm
         --build-arg RUNTIME_IMAGE=debian:bookworm-slim)
"${runtime[@]}" --target node -t "$node" "$work/context"
"${runtime[@]}" --target signer -t "$signer" "$work/context"
"${build[@]}" -f "$work/context/deploy/Dockerfile.deploy" \
    --build-arg "EEZ_NODE_IMAGE=$node" -t "$deploy" "$work/context"
for role in node signer; do
    image="$node"; files=(eez-composer eez-follower eez-genesis-state-root eez-genesis-block-hash)
    if [[ "$role" == signer ]]; then image="$signer"; files=(eez-proof-signer); fi
    container="$(docker create "$image")"
    for file in "${files[@]}"; do docker cp "$container:/usr/local/bin/$file" "$work/bin/$file"; done
    docker rm "$container" >/dev/null; container=''
done
tar -czf "$output/runtime-binaries.tar.gz" -C "$work" bin
images='{}'
for role in node signer deploy; do
    case "$role" in node) image="$node";; signer) image="$signer";; deploy) image="$deploy";; esac
    id="$(docker image inspect "$image" --format '{{.Id}}')"
    images="$(jq -c --arg role "$role" --arg reference "$image" --arg id "$id" \
        '. + {($role):{reference:$reference,image_id:$id}}' <<< "$images")"
done
jq -n --arg revision "$revision" --arg protocol "$protocol" \
    --arg lock "$(sha256sum Cargo.lock | awk '{print $1}')" \
    --arg binaries "$(sha256sum "$output/runtime-binaries.tar.gz" | awk '{print $1}')" \
    --argjson images "$images" \
    '{schema:2,root_commit:$revision,protocol_commit:$protocol,cargo_lock_sha256:$lock,
      platform:"linux/amd64",profile:"release",published:false,images:$images,binaries_sha256:$binaries,
      build_method:"manual",qualification:"live-staging-checks-pending"}' > "$output/manifest.json"
python3 "$(dirname "${BASH_SOURCE[0]}")/publish-images.py" "$output/manifest.json"
echo "Manual staging images and manifest ready: $output"
