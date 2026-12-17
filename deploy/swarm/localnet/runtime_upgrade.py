"""One trusted V0 to V1 rehearsal on an installed hydrationX localnet."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import time

from runtime import DockerRuntime, ROLES, SIGNERS, docker, operation_lock
from local_governance import run, task
from governance import IDENTITY, OP, RELEASE, ROOT, require, sha, tup, write
from attestation import sign_transaction
from recorded import receipt, send_recorded

LAUNCHER = Path(__file__).resolve().parents[1]/'common/rollup/start.sh'
READER = ROOT/'target/debug/examples/runtime_schedule'
SIGNER_ROLES = ('proof-signer', *SIGNERS)
ROLES_V1 = (*SIGNER_ROLES, 'l2-node')
COUNTER = '0x0000000000000000000000000000000000000800'
MARKER = '0x075eb1ed'  # runtimeVersion()


def images(revision):
    """Measure actual binaries, including the follower shipped with the Composer."""
    require(re.fullmatch('[a-f0-9]{40}', revision), 'specify the full runtime source revision')
    refs, hashes = {}, {}
    for kind, bins in [('node', ('composer', 'follower')), ('proof-signer', ('proof-signer',))]:
        tag = 'eez-localnet-' + kind + ':' + revision[:8]
        meta = json.loads(docker('image', 'inspect', tag))[0]
        labels = meta['Config']['Labels']
        require(labels['org.opencontainers.image.revision'] == revision and
                labels['io.eez.protocol.revision'] == '84a5b5207880f192a6a5896cbfe0bac5249db47f',
                'runtime source or protocol mismatch')
        refs[kind] = dict(tag=tag, id=meta['Id'])
        paths = ['/usr/local/bin/eez-' + binary for binary in bins]
        output = docker('run', '--rm', '--network', 'none', '--read-only', '--entrypoint',
                        'sha256sum', meta['Id'], *paths)
        for binary, line in zip(bins, output.splitlines(), strict=True):
            digest, path = line.split()
            require(re.fullmatch('[0-9a-f]{64}', digest) and path == '/usr/local/bin/eez-'+binary,
                    'bad binary digest')
            hashes[binary] = digest
    return dict(revision=revision, images=refs, binaries=hashes, launcher=sha(LAUNCHER.read_bytes()))


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def document(genesis, height):
    require(type(height) is int and 0 < height < 2**64, 'invalid activation block')
    doc = json.loads(genesis)
    config = doc['config']
    require(config['chainId'] == 424242 and config['rollupX']['l1Reference']['chainId'] == 414141,
            'only localnet is supported')
    require('runtimeV1Block' not in config['hydration'], 'already configured for V1')
    config['hydration']['runtimeV1Block'] = height
    return encode(doc)


def release(manifest):
    hashes = manifest['binaries']
    return dict(runtimeVersion=1, releaseHash='0x'+sha(encode(manifest)),
                nodeArtifactHash='0x'+hashes['composer'], guestArtifactHash='0x'+hashes['proof-signer'],
                programVKey='0x'+'00'*32)


def prepare(d, build, create):
    """Bind the plan to the installed V0, exact image IDs, binaries and one chain file."""
    root = d.dir/'runtime-v1'
    path = root/'plan.json'
    previous = json.loads(path.read_text()) if path.exists() else None
    require(previous or create, 'schedule the upgrade first')
    require(READER.is_file(), 'prepare the governance tools first')
    genesis = (d.dir/'genesis.json').read_bytes()
    start, interval = d.identity['genesis_timestamp'], d.identity['l2_block_seconds']
    if previous:
        height = previous['height']
    else:
        require(d.number(d.state['schedule'], 'entryCount()') == 1, 'unexpected schedule')
        now = int(d.block()['timestamp'], 16)
        # Allow ten minutes for the timelock, inclusion and setup beyond MIN_NOTICE.
        height = (now + d.notice + 600 - start + interval - 1) // interval
    data = document(genesis, height)
    manifest = dict(**build, chain_sha256=sha(data), original_sha256=sha(genesis),
                    predecessor=d.state['release']['releaseHash'], height=height)
    v1 = release(manifest)
    pins = json.loads((d.dir/'pins.json').read_text())
    pins['supported_releases'].append(v1)
    args = (manifest['predecessor'], tup(*v1.values()), height)
    sig = '(bytes32,'+RELEASE+',uint64)'
    payload = d.data('schedule'+sig, *args)
    st = d.state
    op = tup(0, 1, height, st['domain'], st['schedule'], d.cast('keccak', payload))
    plan = dict(height=height, activation=start+interval*height, manifest=manifest, release=v1,
                payload=payload, operation=op, upgrade=d.call(st['schedule'], 'hashUpgrade'+sig, *args))
    chain = root/'chain.json'
    if previous:
        require(previous == plan and chain.read_bytes() == data and
                json.loads((root/'pins.json').read_text()) == pins, 'upgrade inputs changed')
    else:
        root.mkdir(exist_ok=True, mode=0o700)
        chain.write_bytes(data)
        write(root/'pins.json', pins)
    identity = json.loads(subprocess.check_output([IDENTITY, chain], timeout=30))
    require(identity == d.identity, 'chain document changed the genesis block')
    if not previous:
        write(path, plan)
    return plan


def check_tail(d, plan):
    schedule = d.state['schedule']
    expected = d.cast('abi-encode', 'x(uint64,bytes32,'+RELEASE+')',
                      plan['height'], plan['upgrade'], tup(*plan['release'].values()))
    require(d.number(schedule, 'entryCount()') == 2 and
            d.call(schedule, 'entryAt(uint256)', 1) == expected, 'V1 cancelled or schedule changed')


def schedule(d, plan):
    executor = d.state['executor']
    op, payload = plan['operation'], plan['payload']
    oid = d.call(executor, 'hashOperation('+OP+')', op)
    def entry():
        value = d.call(executor, 'entries(bytes32)', oid)
        return int(value[:66], 16), int(value[66:], 16)
    state, ready = entry()
    if state == 0:
        require(int(d.block()['timestamp'],16)+d.delay+d.notice+48 < plan['activation'],
                'insufficient notice for queued operation')
        require(not d.number(executor, 'nonceUsed(uint8,uint64,uint64)', 0, 1, plan['height']),
                'operation nonce already consumed')
        d.tx('queue-runtime-v1', executor, d.data('schedule('+OP+',bytes)', op, payload), 450000)
        state, ready = entry()
    if state == 1:
        deadline = time.monotonic()+d.delay+90
        while int(d.block()['timestamp'],16) < ready:
            require(time.monotonic() < deadline, 'timelock pending, resume later')
            time.sleep(6)
        state, _ = entry()
        if state == 1:
            require(int(d.block()['timestamp'],16)+d.notice+24 < plan['activation'],
                    'insufficient notice for execution')
            d.tx('execute-runtime-v1', executor, d.data('execute('+OP+',bytes)', op, payload), 800000)
    require(entry()[0] == 3, 'operation cancelled or not executed')
    check_tail(d, plan)


def finalized(d, plan, url):
    """Only trust a finalized view covering the entire cancellation window."""
    check_tail(d, plan)
    require(int(d.block('finalized')['timestamp'],16) + d.cancel >= plan['activation'],
            'cancellation deadline has not finalized')
    for height, expected in ((plan['height']-1, d.state['release']), (plan['height'], plan['release'])):
        output = subprocess.check_output([READER, d.dir/'runtime-v1/pins.json', str(height)],
                                         env={'EEZ_L1_RPC_URL': url}, text=True, timeout=60)
        require(json.loads(output.split('\n',1)[1]) == expected, 'finalized release mismatch')


def describe(plan):
    return {key:plan[key] for key in ('height','activation','upgrade','release')}


def wait_for_finality(d, plan):
    cutoff = plan['activation'] - d.cancel
    print('Waiting for L1 to finalize the cancellation deadline', cutoff, flush=True)
    while True:
        check_tail(d, plan)
        require(time.time()+180 < plan['activation'], 'finality too late for safe installation')
        if int(d.block('finalized')['timestamp'],16) >= cutoff:
            return
        time.sleep(30)


def marker(d, block, active):
    from local_governance import ExecutionReverted
    try:
        value = d.rpc('l2', 'eth_call', [dict(to=COUNTER, data=MARKER), block])
    except ExecutionReverted as error:
        require(not active and error.args == ('0x'+b'counter: unknown selector'.hex(),),
                'unexpected counter revert at '+block)
    else:
        require(active and value == '0x'+format(1, '064x'), 'unexpected runtime marker at '+block)


def config(kind, data):
    """Swarm configs are immutable. Reuse an existing one only for identical bytes."""
    import base64
    name = 'eez-localnet-hydrationx-v1-'+kind+'-'+sha(data)[:16]
    label = 'com.docker.stack.namespace=eez-localnet-hydrationx'
    names = docker('config', 'ls', '--filter', 'label='+label, '--format', '{{.Name}}').split()
    if name not in names:
        docker('config', 'create', '--label', label, name, '-', input=data.decode())
    spec = json.loads(docker('config', 'inspect', name))[0]['Spec']
    require(base64.b64decode(spec['Data']) == data, 'wrong Swarm config')
    return name


def roles():
    group = DockerRuntime(120, {k: ROLES[k] if k in ROLES else SIGNERS[k] for k in ROLES_V1})
    group.preflight()
    return group


def command(role, digest=None):
    env_file = '/run/secrets/signer-env' if role in SIGNERS else '/l2-fixtures.env'
    args = ['sh', '/l2-start.sh', 'node' if role == 'l2-node' else 'signer', env_file]
    if digest:
        args[1] = '/v1-start.sh'
        args.append(digest)
    return args


def installed(group, plan, selected):
    for role in selected:
        node = role == 'l2-node'
        kind = 'node' if node else 'proof-signer'
        binary = 'composer' if node else 'proof-signer'
        manifest = plan['manifest']
        cid = task(role)
        spec = group.inspect([role])[role]['Spec']['TaskTemplate']['ContainerSpec']
        require(spec['Command'] == command(role, manifest['chain_sha256']) and
                docker('inspect','--format','{{.Image}}',cid).strip() == manifest['images'][kind]['id'],
                'unexpected installed runtime for '+role)
        for path, digest in [('/runtime-v1.json', manifest['chain_sha256']),
                             ('/usr/local/bin/eez-'+binary, manifest['binaries'][binary])]:
            require(docker('exec',cid,'sha256sum',path).split()[0] == digest, 'installed digest mismatch')


def preflight(group, d):
    group.wait(ROLES_V1, 1)
    for role in ROLES_V1:
        spec = group.owned[role]['Spec']['TaskTemplate']['ContainerSpec']
        require(spec['Command'] == command(role), 'expected original launcher for '+role)
        binary = 'composer' if role == 'l2-node' else 'proof-signer'
        digest = docker('exec',task(role),'sha256sum','/usr/local/bin/eez-'+binary).split()[0]
        require(digest == d.state['manifest']['composer_sha256' if role == 'l2-node' else 'signer_sha256'],
                'running binary differs from registered V0')
    marker(d, 'latest', False)


def install(group, plan, chain):
    """Keep the original deployment mount, arguments, peer data and role secrets."""
    manifest = plan['manifest']
    launcher = LAUNCHER.read_bytes()
    require(sha(chain) == manifest['chain_sha256'] and sha(launcher) == manifest['launcher'],
            'runtime files changed before installation')
    launch_config = config('start', launcher)
    chain_config = config('chain', chain)
    require(plan['activation'] > time.time()+180, 'insufficient time for the coordinated cutover')
    group.apply(['l2-node'], 0)
    group.apply(SIGNER_ROLES, 0)
    for role in ROLES_V1:
        group.inspect([role])
        ref = manifest['images']['node' if role=='l2-node' else 'proof-signer']
        require(docker('image','inspect','--format','{{.Id}}',ref['tag']).strip() == ref['id'],
                'image tag moved')
        docker('service','update','--detach=true','--no-resolve-image','--image',ref['tag'],
               '--config-add','source='+launch_config+',target=/v1-start.sh',
               '--config-add','source='+chain_config+',target=/runtime-v1.json',
               '--entrypoint',' '.join(command(role, manifest['chain_sha256'])), group.roles[role])
    updated = roles()
    updated.apply(SIGNER_ROLES, 1)
    installed(updated, plan, SIGNER_ROLES)
    updated.apply(['l2-node'], 1)
    installed(updated, plan, ['l2-node'])


def probe(d, plan):
    """Make an ordinary read-only counter call in a transaction to trigger a batch."""
    path = d.dir/'runtime-v1/probe.json'
    sender = d.state['deployer']
    fields = dict(sender=sender, target='l2', recipient=COUNTER, value='0x0', data=MARKER)
    if path.exists():
        tx = json.loads(path.read_text())
        require(all(tx[k] == v for k,v in fields.items()), 'saved marker differs')
    else:
        nonce = d.rpc('l2','eth_getTransactionCount',[sender,'latest'])
        require(nonce == d.rpc('l2','eth_getTransactionCount',[sender,'pending']), 'fixture wallet busy')
        block = d.rpc('l2','eth_getBlockByNumber',['latest', False])
        price = 2*int(block['baseFeePerGas'],16) + 2_000_000_000
        require(price <= 100_000_000_000, 'unexpected L2 gas price')
        tx = sign_transaction(dict(**fields,nonce=nonce,gas=100000,gas_price=price),
                              d.l2, d.cast, d.wallet[sender])
        write(path,tx)
    proof = send_recorded(d.rpc,tx,require)
    number = int(proof['block_number'],16)
    require(number >= plan['height'], 'marker transaction preceded activation')
    print('Marker included at L2', number, 'waiting for canonical settlement', flush=True)
    deadline = time.monotonic()+360
    while d.settlement()['committed_l2'] < number:
        require(time.monotonic() < deadline, 'marker has not settled, retain the receipt and check again')
        time.sleep(8)
    require(receipt(d.rpc,tx,require) == proof, 'marker receipt changed')
    return proof


def verify(d, plan, *, submit=False):
    height = plan['height']
    head = int(d.rpc('l2','eth_blockNumber',[]),16)
    require(head > height, 'waiting for blocks after the upgrade')
    for block in (height-1,height,height+1):
        marker(d, hex(block), block >= height)
    evidence = {'marker':probe(d,plan)} if submit else {}
    status = d.settlement()
    require(status['committed_l2'] > height, 'waiting for canonical settlement after activation')
    return {**describe(plan), **status, **evidence, 'head':head}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('schedule','install','verify','probe'))
    parser.add_argument('revision', help='full commit used for the locally built images')
    args = parser.parse_args()
    with operation_lock():
        build = images(args.revision)
        group = roles()

        def operate(d, url):
            plan = prepare(d, build, args.action == 'schedule')
            if args.action == 'schedule':
                preflight(group, d)
                print(json.dumps(describe(plan)), flush=True)
                schedule(d, plan)
                return describe(plan)
            if args.action == 'install':
                wait_for_finality(d, plan)
                d.check()
            finalized(d, plan, url)
            if args.action in ('verify','probe'):
                installed(group, plan, ROLES_V1)
                return verify(d, plan, submit=args.action == 'probe')
            preflight(group, d)
            require(int(d.block()['timestamp'],16)+180 < plan['activation'],
                    'insufficient L1 time left for upgrade')
            return plan, (d.dir/'runtime-v1/chain.json').read_bytes()

        result = run('check-governance', upgrade=operate)
        if args.action == 'install':
            plan, chain = result
            install(group, plan, chain)
            result = describe(plan)
        print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
