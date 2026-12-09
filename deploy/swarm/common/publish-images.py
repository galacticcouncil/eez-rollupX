#!/usr/bin/env python3
"""Resume publication of exact manual staging images without rebuilding them."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys


def require(condition):
    if not condition:
        raise ValueError('manual image manifest, archive or local image identity mismatch')


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def publish(path):
    manifest = json.loads(path.read_text())
    require(manifest.get('schema') == 2 and manifest.get('build_method') == 'manual'
            and type(manifest.get('published')) is bool)
    require(manifest.get('platform') == 'linux/amd64' and manifest.get('profile') == 'release')
    require(set(manifest.get('images', {})) == {'node', 'signer', 'deploy'})
    require(manifest['root_commit'] == run('git', 'rev-parse', 'HEAD'))
    require(manifest['protocol_commit'] == run('git', 'ls-tree', 'HEAD', 'eez-core-protocol').split()[2])
    require(manifest['cargo_lock_sha256'] == hashlib.sha256(Path('Cargo.lock').read_bytes()).hexdigest())
    archive = path.parent/'runtime-binaries.tar.gz'
    with archive.open('rb') as stream:
        require(manifest['binaries_sha256'] == hashlib.file_digest(stream, 'sha256').hexdigest())
    source = run('git', 'remote', 'get-url', 'origin')
    source = re.sub(r'\.git$', '', source.replace('git@github.com:', 'https://github.com/'))
    for image in manifest['images'].values():
        ref = image['reference']
        require(isinstance(ref, str) and re.fullmatch(
            r'ghcr\.io/[a-z0-9][a-z0-9._/-]*(?::manual-[a-zA-Z0-9._-]+|@sha256:[0-9a-f]{64})', ref))
        metadata = json.loads(run('docker', 'image', 'inspect', ref, '--format', '{{json .}}'))
        labels = metadata.get('Config', {}).get('Labels', {})
        require(metadata['Id'] == image['image_id'] and metadata['Os'] == 'linux'
                and metadata['Architecture'] == 'amd64'
                and labels.get('org.opencontainers.image.source') == source
                and labels.get('org.opencontainers.image.revision') == manifest['root_commit']
                and labels.get('io.eez.protocol.revision') == manifest['protocol_commit']
                and labels.get('io.eez.build.profile') == 'release'
                and labels.get('io.eez.build.method') == 'manual')
        require(not manifest['published'] or '@sha256:' in ref)
    if manifest['published']:
        print('Manual images already published; verify anonymous registry access before deployment.')
        return
    # Leave the original local manifest intact until all pushes succeed. Repeating
    # a partial publication pushes the same verified bytes, never new builds.
    for role, image in manifest['images'].items():
        ref = image['reference']
        require(':manual-' in ref)
        subprocess.run(['docker', 'push', ref], check=True)
        digests = json.loads(run('docker', 'image', 'inspect', ref, '--format', '{{json .RepoDigests}}'))
        prefix = ref.split(':', 1)[0]+'@sha256:'
        matches = set(value for value in digests if value.startswith(prefix))
        require(len(matches) == 1)
        digest = matches.pop()
        require(bool(re.fullmatch(re.escape(prefix)+r'[0-9a-f]{64}', digest)))
        manifest['images'][role] = {**image, 'reference': digest}
    manifest['published'] = True
    temporary = path.with_name(path.name+'.tmp')
    temporary.write_text(json.dumps(manifest, indent=2)+'\n')
    temporary.replace(path)
    print('Published manual staging images; manifest updated with registry digests.')


if __name__ == '__main__':
    try:
        if len(sys.argv) != 2:
            raise ValueError('usage: publish-images.py MANIFEST')
        publish(Path(sys.argv[1]))
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError):
        print('Manual image publication failed; retain the manifest/images and inspect the failed step.', file=sys.stderr)
        sys.exit(1)
