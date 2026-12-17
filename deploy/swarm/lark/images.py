"""Check GHCR digests anonymously and bind runtime labels to the existing manifest."""
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from lifecycle import require, DeploymentError
from rollup import REPO, validate_images


def inspect(reference):
    # Registry-only Buildx inspection: no daemon, image import, or credentials.
    with tempfile.TemporaryDirectory(prefix='eez-anonymous-registry-') as directory:
        Path(directory, 'config.json').write_text('{"auths":{}}\n')
        try:
            result = subprocess.run(['docker', '--config', directory, 'buildx', 'imagetools',
                'inspect', '--format', '{"manifest":{{json .Manifest}},"image":{{json .Image}}}', reference],
                capture_output=True, text=True, timeout=60,
                env={key:value for key,value in os.environ.items() if key in (
                    'PATH','HOME','TMPDIR','XDG_RUNTIME_DIR','SSL_CERT_FILE','SSL_CERT_DIR',
                    'HTTP_PROXY','HTTPS_PROXY','NO_PROXY','http_proxy','https_proxy','no_proxy')})
        except (OSError, subprocess.SubprocessError):
            raise DeploymentError('anonymous image inspection did not complete') from None
        require(result.returncode == 0 and len(result.stdout) <= 8*1024*1024,
                'image is unavailable anonymously or registry inspection failed')
        try:
            data = json.loads(result.stdout)
        except ValueError:
            raise DeploymentError('invalid registry image metadata') from None
        require(isinstance(data, dict) and isinstance(data.get('manifest'), dict), 'missing image manifest')
        require(data['manifest'].get('digest') == reference.split('@', 1)[1], 'registry image digest mismatch')
        image = data.get('image')
        if isinstance(image, dict) and 'linux/amd64' in image:
            image = image['linux/amd64']
        require(isinstance(image, dict) and image.get('architecture') == 'amd64' and image.get('os') == 'linux',
                'image must provide linux/amd64')
        labels = image.get('config', {}).get('Labels') or {}
        require(isinstance(labels, dict), 'invalid image labels')
        return labels


def verify(images, manifest, *, runtime_roles=('node','signer','deploy')):
    validate_images(images)
    require(all(reference.partition('/')[0] == 'ghcr.io' for reference in images.values()), 'Lark images must use GHCR')
    # Reuse the repository's schema-2 source/pin/lock/platform/publication contract.
    spec = importlib.util.spec_from_file_location('eez_network_plan', REPO/'scripts/network-plan.py')
    planner = importlib.util.module_from_spec(spec); spec.loader.exec_module(planner)
    try:
        planner.plan({'schema':1,'name':'eez-lark','environment':'lark',
                      'l1_chain_id':686868,'l2_chain_id':696969}, manifest, REPO)
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        raise DeploymentError('runtime manifest does not match this checkout, pin or release contract') from None
    for role in ('node','signer','deploy'):
        require(images[role] == manifest['images'][role]['reference'], 'runtime image differs from its manifest')
    remote = subprocess.check_output(['git','-C',str(REPO),'remote','get-url','origin'],text=True).strip()
    match = re.fullmatch(r'(?:git@github.com:|https://github.com/)([^/]+/[^/]+?)(?:\.git)?',remote)
    require(match is not None, 'runtime source requires a GitHub origin')
    source = 'https://github.com/'+match[1]
    evidence = {}
    for role, reference in sorted(images.items()):
        labels = inspect(reference)
        if role in runtime_roles:
            expected = {'org.opencontainers.image.revision':manifest['root_commit'],
                        'org.opencontainers.image.source':source,
                        'io.eez.protocol.revision':manifest['protocol_commit'],
                        'io.eez.build.profile':'release'}
            require(all(labels.get(key) == value for key,value in expected.items()), 'runtime image identity mismatch')
        evidence[role] = {'reference':reference,'platform':'linux/amd64','anonymous':True}
    return evidence


def verify_node(image, manifest, installed):
    """Compatible node-only updates retain the installed signer/deploy identities.

    The full manifest still binds source, protocol, lockfile and published image
    references. Only the changed node must carry the new source revision; this
    path does not authorize an execution-rule or validation-identity upgrade.
    """
    return verify({**installed,'node':image},manifest,runtime_roles=('node',))
