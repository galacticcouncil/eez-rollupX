"""Bind discovered persistent peer identities after all three beacons exist."""
from contextlib import redirect_stdout
import io
import hashlib
import json
import re
import shlex

from runtime import DockerRuntime, docker
from pathlib import Path
from beacon_config import mesh_addresses, peer_stack
import probes


def install(timeout, wait_job):
    owner = DockerRuntime(timeout)
    owner.preflight()
    output = io.StringIO()
    with redirect_stdout(output): probes.start('check-peers')
    match = re.search(r'Check task exit: docker service ps (\S+)', output.getvalue())
    if not match: raise ValueError('missing consensus identity job')
    name = match[1]
    print(output.getvalue(), end='', flush=True)
    wait_job(name, timeout)
    logs = docker('service', 'logs', '--raw', name)
    records = [json.loads(line.split('LARK_ROLLUP_PEERS ', 1)[1]) for line in logs.splitlines() if line.startswith('LARK_ROLLUP_PEERS ')]
    if len(records) != 1: raise ValueError('missing unique consensus identity result')
    peers = {role: node['identity']['peer_id'] for role, node in records[0]['nodes'].items()}
    for role in ('beacon', 'builder-beacon'):
        value = mesh_addresses(role, peers)
        service = owner.inspect((role,))[role]
        current = service['Spec']['TaskTemplate']['ContainerSpec']['Args']
        if not isinstance(current, list) or not current: raise ValueError('unexpected beacon command')
        command = [arg for arg in current if not arg.startswith('--libp2p-addresses=')]
        command.append('--libp2p-addresses=' + value)
        if command == current: continue
        docker('service', 'update', '--detach=true', '--args', shlex.join(command), owner.roles[role])
        owner.wait((role,), 1)
    content = json.dumps({'peer_ids': peers}, sort_keys=True)
    name = 'eez-localnet-beacon-peer-' + hashlib.sha256(content.encode()).hexdigest()[:12]
    existing = docker('config', 'ls', '--filter', 'name='+name, '--format', '{{.Name}}').split()
    if name not in existing:
        docker('config', 'create', '--label', 'com.docker.stack.namespace=eez-localnet-peers', name, '-', input=content)
    spec = peer_stack(Path(__file__).resolve().parent/'network.yml', name)
    docker('stack', 'deploy', '--detach=true', '--resolve-image', 'never', '-c', '-', 'eez-localnet-peers', input=json.dumps(spec))
    print('Consensus mesh installed; peer identities and datadirs retained.', flush=True)
