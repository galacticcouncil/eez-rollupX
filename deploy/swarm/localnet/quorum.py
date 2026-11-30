"""Local Docker transport for the common guarded 2-of-3 rollout."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time

from runtime import docker, operation_lock, DockerRuntime

LOCAL = Path(__file__).resolve().parent
COMMON = LOCAL.parent/'common'
REPO = LOCAL.parents[2]
# Keep the transport's filename compatible with the Lark transport's naming.
spec = importlib.util.spec_from_file_location('swarm_attestation', COMMON/'attestation.py')
shared = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shared)
sys.path.insert(0, str(COMMON))
from check_jobs import LIBRARIES, environment
from stack_config import load, merge
from runtime_lifecycle import job_complete, change

CAST_SHA256 = 'ccd95a4607ca3ebfcb88bb90e7235cdb7f0564f5f1afa17478d5fccabbb222cb'


def enable(env, timeout):
    image = env['EEZ_LOCALNET_DEPLOY_IMAGE']
    tools = REPO/'artifacts/localnet/tools'
    tools.mkdir(parents=True, exist_ok=True)
    tool = tools/'cast'
    if not tool.exists():
        container = docker('create', image).strip()
        try: docker('cp', '-L', container + ':/root/.foundry/bin/cast', str(tool))
        finally: docker('rm', container)
    if hashlib.sha256(tool.read_bytes()).hexdigest() != CAST_SHA256:
        raise ValueError('local deployment tool does not match pinned Foundry 1.7.1')

    def cast(*args):
        clean = {k: v for k, v in env.items() if not k.startswith(('ETH_', 'FOUNDRY_', 'DAPP_')) and k not in ('CHAIN', 'PRIVATE_KEY')}
        result = subprocess.run([str(tool), *args], capture_output=True, text=True, env=clean, timeout=30)
        if result.returncode: raise ValueError('pinned Foundry operation failed')
        return result.stdout.strip()

    fixture = json.loads((COMMON/'fixtures/ethereum-wallets.json').read_text())
    # These are public Hardhat fixtures, including the existing primary signer.
    def wallet(index):
        return ['--mnemonic', fixture['mnemonic'], '--mnemonic-derivation-path', fixture['derivation_path'] + str(index)]
    owner = cast('wallet', 'address', *wallet(0)).lower()
    attesters = [cast('wallet', 'address', *wallet(i)).lower() for i in (8, 9)]
    state = {}
    path = None

    def save():
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(state, indent=2) + '\n')
        os.replace(temporary, path)

    def job(step, script, value, writable=False, check=False, retained=True):
        jobs = state.setdefault('jobs', {})
        if retained and step in jobs:
            name = jobs[step]
        else:
            name = 'eez-localnet-quorum-' + step + '-' + secrets.token_hex(4)
            if retained:
                jobs[step] = name
                save()
            print('Submitting localnet quorum job ' + name, flush=True)
            args = []
            files = {**LIBRARIES, 'job': (script, '/job.sh')}
            if script.name == 'quorum-posts.sh': files['decoder'] = (COMMON/'rollup/quorum-evidence.py', '/quorum-evidence.py')
            for key, (source, target) in files.items():
                config = name + '-' + key
                docker('config', 'create', '--label', 'com.docker.stack.namespace=eez-localnet-quorum', config, str(source))
                args += ['--config', 'source=' + config + ',target=' + target]
            config = name + '-input'
            docker('config', 'create', '--label', 'com.docker.stack.namespace=eez-localnet-quorum', config, '-', input=json.dumps(value))
            args += ['--config', 'source=' + config + ',target=/input.json']
            for key, value in environment(LOCAL/'network.yml').items(): args += ['--env', key + '=' + value]
            args += ['--env', 'EEZ_L2_CHAIN_ID=424242']
            if check: args += ['--env', 'EEZ_QUORUM_CHECK_ONLY=1']
            docker('service', 'create', '--detach=true', '--name', name,
                   '--label', 'com.docker.stack.namespace=eez-localnet-quorum',
                   '--restart-condition', 'none', '--constraint', 'node.labels.platform.data==true',
                   '--limit-cpu', '1', '--limit-memory', '512M', '--log-driver', 'json-file',
                   '--log-opt', 'max-size=20m', '--log-opt', 'max-file=3', '--network', 'eez-localnet_l1',
                   '--mount', 'type=volume,source=eez-localnet-414141-genesis,target=/public,readonly',
                   '--mount', 'type=volume,source=eez-localnet-424242-deployment,target=/out' + ('' if writable else ',readonly'),
                   *args, '--entrypoint', 'bash', image, '/job.sh')
        deadline = time.monotonic() + timeout
        while True:
            tasks = docker('service', 'ps', '--no-trunc', '-q', name).split()
            observations = json.loads(docker('inspect', '--type', 'task', *tasks)) if tasks else []
            try:
                if job_complete([{'state': task['Status']['State']} for task in observations]): break
            except RuntimeError:
                raise RuntimeError('quorum job failed; inspect retained service ' + name) from None
            if time.monotonic() > deadline: raise ValueError('quorum job timed out; retain its journal and inspect ' + name)
            time.sleep(2)
        return docker('service', 'logs', '--raw', name)

    context_log = job('context', COMMON/'rollup/quorum-context.sh', {'sender': owner}, retained=False)
    records = [json.loads(line.split('EEZ_QUORUM_CONTEXT ', 1)[1]) for line in context_log.splitlines() if line.startswith('EEZ_QUORUM_CONTEXT ')]
    if len(records) != 1: raise ValueError('missing unique quorum context')
    context = records[0]
    path = REPO/'artifacts/localnet/attestation'/(shared.word(context['network_profile']) + '.json')
    if path.exists(): state = json.loads(path.read_text())
    else: save()

    def start():
        if 'agreement_not_before' not in state:
            state['agreement_not_before'] = time.time() - 2
            save()
        l2 = load(LOCAL/'network.yml', 'l2')
        for index, derivation in ((2, 8), (3, 9)):
            name = 'eez-localnet-quorum-signer-' + str(index)
            existing = docker('secret', 'ls', '--filter', 'name=' + name, '--format', '{{.Name}}').split()
            if name not in existing:
                key = cast('wallet', 'private-key', *wallet(derivation))
                docker('secret', 'create', '--label', 'com.docker.stack.namespace=eez-localnet-quorum', name, '-',
                       input='EEZ_PROOF_SIGNER_KEY=' + key + '\n')
        spec = shared.signer_stack(l2, {i: 'eez-localnet-quorum-signer-' + str(i) for i in (2, 3)})
        docker('stack', 'deploy', '--detach=true', '--resolve-image', 'never', '-c', '-', 'eez-localnet-signers',
               input=json.dumps(spec), env=env)
        # Include the installed fee settings when refreshing the launchers.
        spec = merge(l2, load(LOCAL/'network.yml', 'l2-fees'))
        spec['services']['eez-node']['environment']['EEZ_PROVERS'] = shared.roster(state['plan']['members'])
        docker('stack', 'deploy', '--detach=true', '--resolve-image', 'never', '-c', '-', 'eez-localnet-l2',
               input=json.dumps(spec), env=env)

    def agree():
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for line in docker('service', 'logs', '--raw', 'eez-localnet-l2_eez-node').splitlines():
                if shared.agreement(line, state['agreement_not_before']): return
            time.sleep(3)
        raise ValueError('three-member capability agreement not observed; threshold remains unchanged')

    shared.rollout(state, save, attesters, cast, wallet(0), 414141, lambda: context,
        lambda tx: job(tx['step'], LOCAL.parent/'lark/scripts/rollup-transfer.sh', tx),
        lambda bindings: job('publish', COMMON/'rollup/quorum-bindings.sh', bindings, writable=True),
        start, agree, lambda bindings: job('verify', COMMON/'rollup/quorum-bindings.sh', bindings, check=True))

    def canary(step, excluded=None):
        if state.get(step): return
        canaries = state.setdefault('canaries', {})
        if step not in canaries:
            logs = job(step + '-snapshot', LOCAL.parent/'lark/scripts/rollup-snapshot.sh', {'sender': owner, 'target': 'l2'})
            observations = [json.loads(line.split('LARK_ROLLUP_SNAPSHOT ', 1)[1]) for line in logs.splitlines() if line.startswith('LARK_ROLLUP_SNAPSHOT ')]
            if len(observations) != 1: raise ValueError('missing unique L2 canary snapshot')
            snapshot = observations[0]
            tx = {'step': step, 'sender': owner, 'recipient': '0x0000000000000000000000000000000000000800',
                  'data': '0xd09de08a', 'target': 'l2', 'nonce': snapshot['nonce'], 'value': '0x0',
                  'gas': 100000, 'gas_price': 2*int(snapshot['base_fee'], 16) + 2000000000}
            tx = shared.sign_transaction(tx, 424242, cast, wallet(0))
            tx.update(expected_counter_after=str(int(snapshot['counter'], 16) + 1), l1_start=snapshot['l1_start'])
            canaries[step] = tx
            save()
        tx = canaries[step]
        logs = job(step + '-send', LOCAL.parent/'lark/scripts/rollup-transfer.sh', tx)
        proofs = [json.loads(line.split('LARK_ROLLUP_TRANSFER ', 1)[1]) for line in logs.splitlines() if line.startswith('LARK_ROLLUP_TRANSFER ')]
        if len(proofs) != 1: raise ValueError('missing unique L2 canary receipt')
        job(step + '-settlement', LOCAL.parent/'lark/scripts/rollup-settlement.sh', {**tx, **proofs[0]})
        job(step + '-posts', COMMON/'rollup/quorum-posts.sh', {'l1_start': tx['l1_start'], 'excluded': excluded})
        state[step] = True
        save()
    canary('settlement')
    if not state.get('degraded'):
        roles = {'proof-signer-3': 'eez-localnet-signers_eez-proof-signer-3'}
        try:
            change(DockerRuntime(timeout, roles), 0)
            canary('degraded', state['plan']['members'][2]['proof_system'])
        finally:
            change(DockerRuntime(timeout, roles), 1)
    print('Localnet attestation: threshold=2, independent signers=3; normal and degraded settlement verified.', flush=True)


if __name__ == '__main__':
    try:
        with operation_lock(): enable(dict(os.environ), int(os.environ.get('EEZ_LOCALNET_SETUP_WAIT_SECONDS', '3600')))
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit('localnet quorum: ' + str(error))
