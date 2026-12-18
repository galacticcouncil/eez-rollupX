"""Run a finite localnet validation job while holding the fixture-wallet lock."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from runtime import DockerRuntime, SIGNERS, docker, operation_lock
from scripts.reset import LOCAL, REPO, wait_job
from stack_config import load


def follow(stack, service, output, since):
    """Stream only the events used by the shared checks, without a Docker socket in the job."""
    logs = stack.enter_context(subprocess.Popen(
        ['docker', 'service', 'logs', '--follow', '--raw', '--since', since, service],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
    stack.callback(logs.terminate)
    stream = stack.enter_context(output.open('ab'))
    events = stack.enter_context(subprocess.Popen(
        ['grep', '--line-buffered', '-E',
         r'"event_name":"eez\.(sequencer\.slot\.decision|deriver\.(safe\.advanced|state\.diverged_)|'
         r'prover_client\.attested|composer\.(bundle\.(observed|dispatched)|cc_compose\.poison_eviction_completed)|'
         r'proof_signer\.window_signed)'], stdin=logs.stdout, stdout=stream))
    logs.stdout.close()
    stack.callback(events.terminate)
    return logs, events


def validate(mode):
    image = os.environ.get('EEZ_LOCALNET_VALIDATION_IMAGE')
    if not image:
        raise ValueError('select EEZ_LOCALNET_VALIDATION_IMAGE')
    active = docker('service', 'ls', '--filter', 'name=eez-localnet-validation-', '--format', '{{.Name}}')
    for name in active.split():
        states = docker('service', 'ps', '--format', '{{.CurrentState}}', name).splitlines()
        terminal = ('Complete ', 'Failed ', 'Rejected ', 'Shutdown ', 'Remove ')
        if not states or not all(state.startswith(terminal) for state in states):
            raise ValueError('another validation may still be using the fixture accounts')
    runtime = DockerRuntime(30)
    runtime.preflight()
    roles = ('execution', 'beacon', 'l2-node', 'proof-signer', *SIGNERS)
    if not set(roles).issubset(runtime.roles):
        raise ValueError('complete localnet quorum setup first')
    runtime.wait(roles, 1)
    images = {role: runtime.owned[role]['Spec']['TaskTemplate']['ContainerSpec']['Image'] for role in roles}
    images['validation'] = image
    ids = {role: docker('image', 'inspect', '--format', '{{.Id}}', ref).strip() for role, ref in images.items()}
    now = datetime.now(timezone.utc)
    name = 'eez-localnet-validation-' + now.strftime('%y%m%d%H%M') + '-' + secrets.token_hex(4)
    spec = load(LOCAL/'network.yml', 'cross-chain')
    check = spec['services']['check']
    check['command'] = [mode]
    check['environment'] = {'EEZ_VALIDATION_IMAGES': json.dumps(ids, sort_keys=True)}
    env = dict(os.environ, EEZ_LOCALNET_VALIDATION_VOLUME=name, EEZ_LOCALNET_CHECKOUT=str(REPO))
    with ExitStack() as stack:
        streams = []
        if mode == 'extended':
            folder = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix=name+'-')))
            check['volumes'].append({'type': 'bind', 'source': str(folder), 'target': '/events', 'read_only': True})
            for role in ('l2-node', 'proof-signer', *SIGNERS):
                path = folder / ('eez-node.log' if role == 'l2-node' else 'eez-proof-signer.log')
                streams.extend(follow(stack, runtime.roles[role], path, now.isoformat()))
        document = json.dumps(spec)
        docker('stack', 'config', '-c', '-', input=document, env=env)
        for key in ('protocol_out', 'protocol_cache'):
            docker('volume', 'create', spec['volumes'][key]['name'])
        docker('volume', 'create', name)
        print(f'Evidence volume {name}, service {name}_check', flush=True)
        docker('stack', 'deploy', '--detach=true', '--resolve-image', 'never', '-c', '-', name,
               input=document, env=env)
        wait_job(name+'_check', 18000 if mode == 'extended' else 5400)
        if any(process.poll() is not None for process in streams):
            raise RuntimeError('runtime event stream ended early, inspect the retained evidence')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', nargs='?', choices=('smoke', 'extended'), default='smoke')
    args = parser.parse_args()
    try:
        with operation_lock():
            validate(args.mode)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(f'localnet validation: {error}')
