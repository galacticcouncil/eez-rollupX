"""Local Docker transport for the common guarded 2-of-3 rollout."""
import hashlib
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
sys.path.insert(0, str(COMMON))
import attestation as shared
from check_jobs import LIBRARIES, DEPENDENCIES, environment
from stack_config import load, merge
from runtime_lifecycle import job_complete, change

CAST_SHA256 = 'ccd95a4607ca3ebfcb88bb90e7235cdb7f0564f5f1afa17478d5fccabbb222cb'


def config_name(job, key):
    # Swarm limits config names to 64 characters. The job nonce is unique
    # per invocation, so the descriptive service step need not be repeated.
    return 'eez-localnet-hydrationx-quorum-' + job.rsplit('-', 1)[1] + '-' + key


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
            name = 'eez-localnet-hydrationx-quorum-' + step + '-' + secrets.token_hex(4)
            if retained:
                jobs[step] = name
                save()
            print('Submitting localnet quorum job ' + name, flush=True)
            args = []
            files = {**LIBRARIES, 'job': (script, '/job.sh'), **DEPENDENCIES.get(script.name,{})}
            for key, (source, target) in files.items():
                config = config_name(name, key)
                docker('config', 'create', '--label', 'com.docker.stack.namespace=eez-localnet-hydrationx-quorum', config, str(source))
                args += ['--config', 'source=' + config + ',target=' + target]
            config = config_name(name, 'input')
            docker('config', 'create', '--label', 'com.docker.stack.namespace=eez-localnet-hydrationx-quorum', config, '-', input=json.dumps(value))
            args += ['--config', 'source=' + config + ',target=/input.json']
            for key, value in environment(LOCAL/'network.yml').items(): args += ['--env', key + '=' + value]
            if script.name == 'quorum-capabilities.sh':
                args += ['--secret', 'source=eez-localnet-hydrationx-tls-probe,target=prover-tls']
            if check: args += ['--env', 'EEZ_QUORUM_CHECK_ONLY=1']
            docker('service', 'create', '--detach=true', '--name', name,
                   '--label', 'com.docker.stack.namespace=eez-localnet-hydrationx-quorum',
                   '--restart-condition', 'none', '--constraint', 'node.labels.platform.data==true',
                   '--limit-cpu', '1', '--limit-memory', '512M', '--log-driver', 'json-file',
                   '--log-opt', 'max-size=20m', '--log-opt', 'max-file=3', '--network', 'eez-localnet-l1_l1',
                   '--mount', 'type=volume,source=eez-localnet-414141-genesis,target=/public,readonly',
                   '--mount', 'type=volume,source=eez-localnet-hydrationx-424242-deployment,target=/out' + ('' if writable else ',readonly'),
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
    elif context['threshold'] == 2:
        raise ValueError('restore the existing attestation journal before resuming')
    else: save()
    if context['owner'] != owner:
        if not state.get('activated') or state['plan']['context']['manager'] != context['manager']:
            raise ValueError('quorum ownership changed before activation')
        from local_governance import run
        run('check-governance')
        return

    def start():
        l2 = load(LOCAL/'network.yml', 'l2')
        for index, derivation in ((2, 8), (3, 9)):
            name = 'eez-localnet-hydrationx-quorum-signer-' + str(index)
            existing = docker('secret', 'ls', '--filter', 'name=' + name, '--format', '{{.Name}}').split()
            if name not in existing:
                key = cast('wallet', 'private-key', *wallet(derivation))
                docker('secret', 'create', '--label', 'com.docker.stack.namespace=eez-localnet-hydrationx-quorum', name, '-',
                       input='EEZ_PROOF_SIGNER_KEY=' + key + '\n')
        spec = shared.signer_stack(load(LOCAL/'network.yml', 'signers'), {i: 'eez-localnet-hydrationx-quorum-signer-' + str(i) for i in (2, 3)})
        docker('stack', 'deploy', '--detach=true', '--resolve-image', 'never', '-c', '-', 'eez-localnet-hydrationx-signers',
               input=json.dumps(spec), env=env)
        job('ready', COMMON/'rollup/quorum-ready.sh', {}, retained=False)
        # Include the installed fee settings when refreshing the launchers.
        spec = merge(l2, load(LOCAL/'network.yml', 'l2-fees'))
        spec['services']['composer']['environment']['EEZ_PROVERS'] = shared.roster(state['plan']['members'])
        docker('stack', 'deploy', '--detach=true', '--resolve-image', 'never', '-c', '-', 'eez-localnet-hydrationx',
               input=json.dumps(spec), env=env)

    def agree():
        job('capabilities', COMMON/'rollup/quorum-capabilities.sh', {}, retained=False)

    shared.rollout(state, save, attesters, cast, wallet(0), 414141, lambda: context,
        lambda tx: job(tx['step'], COMMON/'rollup/transfer.sh', tx),
        lambda bindings: job('publish', COMMON/'rollup/quorum-bindings.sh', bindings, writable=True),
        start, agree, lambda bindings: job('verify', COMMON/'rollup/quorum-bindings.sh', bindings, check=True, retained=False))

    def canary(step, excluded=None):
        if state.get(step): return
        canaries = state.setdefault('canaries', {})
        if step not in canaries:
            logs = job(step + '-snapshot', COMMON/'rollup/snapshot.sh', {'sender': owner, 'target': 'l2'})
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
        logs = job(step + '-send', COMMON/'rollup/transfer.sh', tx)
        proofs = [json.loads(line.split('LARK_ROLLUP_TRANSFER ', 1)[1]) for line in logs.splitlines() if line.startswith('LARK_ROLLUP_TRANSFER ')]
        if len(proofs) != 1: raise ValueError('missing unique L2 canary receipt')
        job(step + '-settlement', COMMON/'rollup/settlement.sh', {**tx, **proofs[0]})
        # Retry only the read-only verification, keeping the original signed canary.
        job(step + '-posts', COMMON/'rollup/quorum-posts.sh',
            {'l1_start': tx['l1_start'], 'block_hash': proofs[0]['block_hash'], 'excluded': excluded},
            retained=False)
        state[step] = True
        save()
    canary('settlement')
    if not state.get('degraded'):
        roles = {'proof-signer-3': 'eez-localnet-hydrationx-signers_signer-3'}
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
