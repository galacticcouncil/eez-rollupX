"""One-shot governance installation on an already qualified Swarm rollup."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import time

from attestation import address, word, sign_transaction
from recorded import send_recorded

ROOT = Path(__file__).resolve().parents[3]
SAFE_PACKAGE = ROOT/'artifacts/swarm/governance/safe.tgz'
SAFE_SHA256 = 'aa9793c1b0c4a298b977559181e0ac5fcdc89bf0ec993a6e24d76afc51ed0713'
CAST_SHA256 = 'ccd95a4607ca3ebfcb88bb90e7235cdb7f0564f5f1afa17478d5fccabbb222cb'
IDENTITY = ROOT/'target/debug/examples/genesis_identity'
ADMIN = '0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103'
ZERO = '0x' + '00'*20
OP = '(uint8,uint64,uint64,bytes32,address,bytes32)'
RELEASE = '(uint32,bytes32,bytes32,bytes32,bytes32)'
# L2 ID, governance delay, release notice, cancellation notice, finality budget (seconds).
NETWORKS = {414141: (424242, 120, 3600, 1800, 1500),
            686868: (696969, 86400, 604800, 3600, 1800)}


class GovernanceError(ValueError):
    """An operator-facing error without credential data."""


def require(ok, message):
    if not ok:
        raise GovernanceError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False) as f:
        json.dump(data, f, indent=2)
        f.write('\n')
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def genesis_release(manifest):
    """Swarm V0 uses the exact operator genesis file and two ECDSA runtime binaries."""
    require(set(manifest) == {'composer_sha256', 'genesis_sha256', 'signer_sha256'},
            'unexpected release manifest fields')
    for digest in manifest.values():
        word('0x'+digest)
    encoded = json.dumps(manifest, sort_keys=True, separators=(', ', ': ')).encode('utf-8')
    return dict(runtimeVersion=0, releaseHash='0x'+sha(encoded),
                nodeArtifactHash='0x'+manifest['composer_sha256'],
                guestArtifactHash='0x'+manifest['signer_sha256'], programVKey='0x'+'00'*32)


def artifacts():
    require(IDENTITY.is_file() and SAFE_PACKAGE.is_file(), 'run scripts/governance/prepare-swarm-governance.sh first')
    require(sha(SAFE_PACKAGE.read_bytes()) == SAFE_SHA256, 'unexpected Safe release archive')
    result = {}
    with tarfile.open(SAFE_PACKAGE) as archive:
        for name in ('Safe', 'SafeProxyFactory', 'SafeProxy'):
            prefix = '' if name == 'Safe' else 'proxies/'
            member = f'package/build/artifacts/contracts/{prefix}{name}.sol/{name}.json'
            result[name] = json.load(archive.extractfile(member))
    for name in ('GovernanceExecutor', 'AuthorityRegistry', 'RuntimeUpgrades'):
        artifact = json.loads((ROOT/f'contracts/out/{name}.sol/{name}.json').read_text())
        for source, metadata in artifact['metadata']['sources'].items():
            # Governance contracts only import one another.
            require(source.startswith('src/governance/'), 'unexpected governance source')
            result.setdefault('sources', {})[source] = metadata['keccak256']
        result[name] = dict(bytecode=artifact['bytecode']['object'],
                            deployedBytecode=artifact['deployedBytecode']['object'],
                            slots=artifact['deployedBytecode']['immutableReferences'])
    return result


def cast_runner(tool):
    tool = tool.resolve()
    require(sha(tool.read_bytes()) == CAST_SHA256, 'use the pinned Foundry 1.7.1 cast')
    def cast(*args):
        p = subprocess.run([tool, *map(str, args)], capture_output=True, text=True,
                           cwd=ROOT, timeout=45, env={'PATH': '/usr/bin:/bin', 'RUST_LOG': 'error'})
        require(p.returncode == 0, 'cast failed during ' + args[0])
        return p.stdout.strip()
    return cast


def tup(*fields):
    return '(' + ','.join(map(str, fields)) + ')'


def runtime_matches(artifact, code):
    expected = bytes.fromhex(artifact['deployedBytecode'][2:])
    actual = bytearray.fromhex(code[2:])
    if len(actual) != len(expected) or not actual:
        return False
    # Values embedded at these offsets are checked separately via the public getters.
    for slots in artifact.get('slots', {}).values():
        for slot in slots:
            a = slot['start']
            b = a + slot['length']
            actual[a:b] = expected[a:b]
    return actual == expected


class Deployment:
    def __init__(self, directory, chain, rpc, tool, plan, genesis, wallet=None):
        self.dir, self.chain, self.rpc = directory, chain, rpc
        self.l2, self.delay, self.notice, self.cancel, self.budget = NETWORKS[chain]
        self.cast = cast_runner(tool)
        self.wallet = wallet
        self.artifacts = artifacts()
        for source, digest in self.artifacts['sources'].items():
            require(self.cast('keccak', (ROOT/'contracts'/source).read_text()) == digest,
                    'governance source changed, rebuild the contracts')
        self.path = directory/'deployment.json'
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.manager = address(plan['manager'])
        self.registry = address(plan['registry'])
        self.members = plan['members']
        self.identity = json.loads(subprocess.check_output([IDENTITY, genesis], timeout=30))
        config = json.loads(genesis.read_text())['config']['rollupX']
        require(config['l1Reference']['chainId'] == chain and int(self.identity['chain_id']) == self.l2,
                'wrong genesis network')
        require(self.remote('eth_chainId') == hex(chain) and rpc('l2','eth_chainId',[]) == hex(self.l2),
                'wrong RPC network')
        require(rpc('l2','eth_getBlockByNumber',['0x0',False])['hash'] == self.identity['genesis_hash'],
                'L2 genesis mismatch')
        ref = config['l1Reference']
        require(self.block(hex(ref['number']))['hash'] == ref['hash'], 'wrong L1 genesis reference')
        self.admin = address('0x'+self.remote('eth_getStorageAt', self.manager, ADMIN, 'latest')[-40:])
        self.rollup = self.number(self.manager,'rollupId()')
        self.check_rollup()

    def remote(self, method, *params):
        return self.rpc('l1', method, list(params))

    def block(self, tag='latest'):
        return self.remote('eth_getBlockByNumber', tag, False)

    def data(self, *args):
        return self.cast('calldata', *args)

    def call(self, target, *args):
        return self.remote('eth_call', {'to':target, 'data':self.data(*args)}, 'latest')

    def addr(self, target, *args):
        result = self.call(target, *args)
        require(len(result) >= 66, 'missing address result')
        return address('0x'+result[26:66])

    def number(self, target, *args):
        return int(self.call(target, *args)[:66], 16)

    def check_rollup(self):
        require(self.rollup > 0 and self.addr(self.manager,'EEZContract()') == self.registry
                and self.addr(self.registry,'rollups(uint64)',self.rollup) == self.manager,
                'registry or rollup changed')
        require(self.number(self.manager,'threshold()') == 2 and len(self.members) == 3,
                'enable attestation quorum first')
        for member in self.members:
            proof = address(member['proof_system'])
            require(self.call(self.manager,'verificationKey(address)',proof) == word(member['vkey'])
                    and self.addr(proof,'signer()') == address(member['attester']), 'attestation changed')

    def tx(self, step, recipient, payload, gas, *, owner=False, value=0):
        journal = self.state['transactions']
        sender = self.state['deployer' if owner else 'authority']
        fields = dict(sender=sender, target='l1', recipient=recipient, data=payload, value=hex(value))
        if step not in journal:
            nonce = self.remote('eth_getTransactionCount',sender,'latest')
            require(nonce == self.remote('eth_getTransactionCount',sender,'pending'), 'busy sender, retry later')
            price = 2*int(self.block()['baseFeePerGas'],16) + 1_000_000_000
            require(price <= 100_000_000_000 and
                    int(self.remote('eth_getBalance',sender,'latest'),16) >= value + gas*price,
                    'check gas price and account funding')
            tx = dict(fields, gas=gas, gas_price=price, nonce=nonce)
            if recipient is None:
                computed = self.cast('compute-address',sender,'--nonce',int(nonce,16))
                tx['created_address'] = address(computed.split()[-1].lower())
            journal[step] = sign_transaction(tx, self.chain, self.cast, self.wallet[sender])
            write(self.path,self.state)
        tx = journal[step]
        require(all(tx[k] == v for k,v in fields.items()), 'transaction inputs changed for '+step)
        print('Confirming governance transaction '+step, flush=True)
        proof = send_recorded(self.rpc,tx,require)
        if 'receipt' not in tx:
            tx['receipt'] = proof
            write(self.path,self.state)
        require(tx['receipt'] == proof, 'receipt changed, reconcile the deployment')
        return tx

    def code(self, name, target):
        code = self.remote('eth_getCode',target,'latest')
        digest = self.cast('keccak',code)
        # A compiler metadata change (including a rename) must never rewrite
        # the exact runtime hash verified and saved at installation.
        if self.state.get('active') and name in ('RuntimeUpgrades', 'GovernanceExecutor'):
            pins = json.loads((self.dir/'pins.json').read_text())
            key = 'schedule' if name == 'RuntimeUpgrades' else 'controller'
            require(target == pins[key] and digest == pins[key+'_code_hash'], name+' deployment changed')
        else:
            require(runtime_matches(self.artifacts[name],code), name+' runtime mismatch')
        return digest

    def create(self, name, *constructor):
        payload = self.artifacts[name]['bytecode']
        if constructor:
            payload += self.cast('abi-encode',*constructor)[2:]
        target = self.tx(name,None,payload,7_000_000)['created_address']
        self.code(name,target)
        return target

    def safe(self):
        singleton = self.create('Safe')
        factory = self.create('SafeProxyFactory')
        setup = self.data('setup(address[],uint256,address,bytes,address,address,uint256,address)',
                          '['+','.join(self.state['owners'])+']',2,ZERO,'0x',ZERO,ZERO,0,ZERO)
        payload = self.data('createProxyWithNonce(address,bytes,uint256)',singleton,setup,0)
        tx = self.tx('committee',factory,payload,1_000_000)
        logs = self.remote('eth_getTransactionReceipt',tx['hash'])['logs']
        topic = self.cast('keccak','ProxyCreation(address,address)')
        matches = [l for l in logs if l['address']==factory and l['topics'][0]==topic]
        require(len(matches)==1, 'missing Safe creation event')
        safe = address('0x'+matches[0]['topics'][1][-40:])
        self.state.update(committee=safe, singleton=singleton)
        write(self.path,self.state)
        self.check_safe()

    def check_safe(self):
        safe = self.state['committee']
        self.code('SafeProxy',safe)
        self.code('Safe',self.state['singleton'])
        require(self.addr(safe,'masterCopy()') == self.state['singleton'], 'wrong Safe singleton')
        out = self.call(safe,'getOwners()')
        expected = self.cast('abi-encode','x(address[])','['+','.join(self.state['owners'])+']')
        require(out == expected and self.number(safe,'getThreshold()')==2,'wrong Safe owners or threshold')

    def check_contracts(self):
        st = self.state
        self.check_safe()
        executor, schedule = st['executor'], st['schedule']
        registry = self.addr(executor,'AUTHORITY_REGISTRY()')
        self.code('AuthorityRegistry',registry)
        require(registry == st['authority_registry'] and self.addr(registry,'CONTROLLER()') == executor
                and self.addr(registry,'authority()') == st['authority']
                and self.addr(registry,'technicalCommittee()') == st['committee']
                and self.call(registry,'sourceDomain()') == st['domain']
                and self.number(registry,'epoch()') == 1, 'governance roles changed')
        require(self.addr(executor,'EEZ_REGISTRY()') == self.registry
                and self.number(executor,'ROLLUP_ID()') == self.rollup
                and self.number(executor,'MIN_DELAY()') == self.delay
                and self.number(executor,'COMMITTEE_DELAY()') == 30*86400
                and self.number(executor,'EXECUTION_GRACE_PERIOD()') == 7*86400,
                'wrong executor policy')
        identity = self.identity
        require(self.addr(schedule,'CONTROLLER()') == executor
                and self.number(schedule,'L2_CHAIN_ID()') == self.l2
                and self.call(schedule,'L2_GENESIS_HASH()') == identity['genesis_hash']
                and self.number(schedule,'L2_GENESIS_TIMESTAMP()') == identity['genesis_timestamp']
                and self.number(schedule,'L2_BLOCK_SECONDS()') == identity['l2_block_seconds']
                and self.number(schedule,'MIN_NOTICE()') == self.notice
                and self.number(schedule,'CANCEL_NOTICE()') == self.cancel
                and self.call(schedule,'releaseAt(uint64)',0) == self.cast('abi-encode','x('+RELEASE+')',self.release()),
                'schedule does not match this network')
        return dict(schedule=schedule, schedule_code_hash=self.code('RuntimeUpgrades',schedule),
                    controller=executor, controller_code_hash=self.code('GovernanceExecutor',executor),
                    l1_chain_id=self.chain, eez_registry=self.registry, rollup_id=self.rollup,
                    l2_chain_id=str(self.l2), l2_genesis_hash=identity['genesis_hash'],
                    l2_genesis_timestamp=identity['genesis_timestamp'], l2_block_seconds=identity['l2_block_seconds'],
                    max_entries=100, supported_releases=[self.state['release']])

    def release(self):
        r = self.state['release']
        return tup(0,r['releaseHash'],r['nodeArtifactHash'],r['guestArtifactHash'],r['programVKey'])

    def install(self):
        st = self.state
        self.tx('fund-governance',st['authority'],'0x',21000,owner=True,value=10**18)
        self.safe()
        executor = self.create('GovernanceExecutor','x(address,uint64,address,bytes32,address,uint64)',
                               self.registry,self.rollup,st['authority'],st['domain'],st['committee'],self.delay)
        st.update(executor=executor, authority_registry=self.addr(executor,'AUTHORITY_REGISTRY()'))
        write(self.path,st)
        st['schedule'] = self.create('RuntimeUpgrades',
            'x(address,uint256,bytes32,uint64,uint64,uint64,uint64,'+RELEASE+')',
            executor,self.l2,self.identity['genesis_hash'],self.identity['genesis_timestamp'],
            self.identity['l2_block_seconds'],self.notice,self.cancel,self.release())
        write(self.path,st)

    def committee_call(self, step, payload, nonce):
        # Sign only the fixed rehearsal calls. Derive the Safe digest locally as
        # well as on chain so an RPC response alone cannot select what we sign.
        st = self.state
        safe = st['committee']
        digest = lambda *args: self.cast('keccak',self.cast('abi-encode',*args))
        domain = digest('x(bytes32,uint256,address)',
            self.cast('keccak','EIP712Domain(uint256 chainId,address verifyingContract)'),self.chain,safe)
        tag = self.cast('keccak','SafeTx(address to,uint256 value,bytes data,uint8 operation,uint256 safeTxGas,uint256 baseGas,uint256 gasPrice,address gasToken,address refundReceiver,uint256 nonce)')
        body = digest('x(bytes32,address,uint256,bytes32,uint8,uint256,uint256,uint256,address,address,uint256)',
                      tag,st['executor'],0,self.cast('keccak',payload),0,0,0,0,ZERO,ZERO,nonce)
        message = self.cast('keccak','0x1901'+domain[2:]+body[2:])
        args = [st['executor'],0,payload,0,0,0,0,ZERO,ZERO]
        types = 'address,uint256,bytes,uint8,uint256,uint256,uint256,address,address'
        require(self.call(safe,'getTransactionHash('+types+',uint256)',*args,nonce)==message,'Safe digest mismatch')
        signatures = '0x'+''.join(self.cast('wallet','sign','--no-hash',message,*self.wallet[a])[2:]
                                  for a in sorted(st['owners'][:2]))
        return self.tx(step,safe,self.data('execTransaction('+types+',bytes)',*args,signatures),700000)

    def rehearse(self):
        # Exercise only view calls. This cannot change keys, thresholds or release history.
        st = self.state
        payload = self.data('threshold()')
        executor = st['executor']
        for nonce, action in enumerate(('fast-track','veto','normal'), 1):
            if self.chain == 686868 and action == 'normal':
                continue  # Lark keeps the full 24-hour delay.
            op = tup(0,1,nonce,st['domain'],self.manager,self.cast('keccak',payload))
            oid = self.call(executor,'hashOperation('+OP+')',op)
            self.tx('queue-'+action,executor,self.data('schedule('+OP+',bytes)',op,payload),350000)
            execute = self.data('execute('+OP+',bytes)',op,payload)
            if action == 'normal':
                ready = int(self.call(executor,'entries(bytes32)',oid)[66:],16)
                require(ready <= int(time.time())+self.delay+60, 'check localnet clock')
                deadline = time.monotonic()+self.delay+90
                while int(self.block()['timestamp'],16) < ready:
                    require(time.monotonic()<deadline, 'waiting for localnet blocks, resume later')
                    time.sleep(6)
                self.tx(action,executor,execute,250000)
            elif action == 'veto':
                self.committee_call(action,self.data('cancel('+OP+')',op),1)
            else:
                tx = self.committee_call(action,execute,0)
                logs = self.remote('eth_getTransactionReceipt',tx['hash'])['logs']
                event = self.cast('keccak','OperationFastTracked(bytes32,address)')
                require(any(l['address']==executor and l['topics'][:2]==[event,oid] for l in logs),
                        'fast-track did not execute early, inspect before handoff')
            require(self.number(executor,'entries(bytes32)',oid)==(2 if action=='veto' else 3),
                    'governance rehearsal failed: '+action)
        st['rehearsed'] = True
        write(self.path,st)

    def owners(self):
        return [self.addr(a,'owner()') for a in (self.manager,self.admin)]

    def check(self):
        st = self.state
        require(st.get('active') and self.owners()==[st['executor']]*2, 'governance handoff incomplete')
        require(st['manager']==self.manager and st['proxy_admin']==self.admin
                and st['manifest']['genesis_sha256']==sha((self.dir/'genesis.json').read_bytes())
                and st['release']==genesis_release(st['manifest']), 'saved release or deployment changed')
        pins = self.check_contracts()
        require(json.loads((self.dir/'pins.json').read_text()) == pins,'reader pins changed')
        status = {key: st[key] for key in ('manager','proxy_admin','authority','owners','committee',
                                            'executor','authority_registry','schedule','active')}
        status['release_hash'] = st['release']['releaseHash']
        status.update(self.settlement())
        return status

    def settlement(self):
        # Pin the registry reads to a single L1 block, then resolve the committed
        # hash back to a canonical L2 height. A receipt alone is not progress.
        block = self.block()
        def read(signature):
            return self.remote('eth_call', dict(to=self.registry,data=self.data(signature,self.rollup)),
                               block['number'])
        verified = int(read('lastVerifiedBlock(uint64)'),16)
        root = word('0x'+read('rollups(uint64)')[66:130])
        l2 = self.rpc('l2','eth_getBlockByHash',[root,False])
        require(l2 and self.rpc('l2','eth_getBlockByNumber',[l2['number'],False])['hash']==root
                and self.block(block['number'])['hash']==block['hash'], 'commitment is not canonical')
        receipt = self.state['transactions']['transfer-admin']['receipt']
        height = int(receipt['block_number'],16)
        require(self.block(receipt['block_number'])['hash']==receipt['block_hash'],'handoff receipt changed')
        return dict(handoff_l1=height, last_verified_l1=verified, committed_l2=int(l2['number'],16),
                    settled_after_handoff=verified>height)

    def run(self, manifest, deployer, authority, owners, stage=False):
        require(len(owners)==3 and len(set([deployer,authority,*owners]))==5, 'distinct governance roles required')
        require(self.delay*2+self.cancel < self.notice and self.cancel > self.budget > 0, 'invalid notice policy')
        if self.state.get('active'):
            require(self.state['authority']==authority and self.state['owners']==owners,'wrong operator wallets')
            return self.check()
        lag = int(self.block()['timestamp'],16)-int(self.block('finalized')['timestamp'],16)
        require(0 <= lag < self.budget, 'L1 finality outside budget, retry when healthy')
        release = genesis_release(manifest)
        domain = self.cast('keccak',f'EEZ_SWARM_GOVERNANCE_{self.chain}_{self.registry}_{self.rollup}')
        initial = dict(manager=self.manager,proxy_admin=self.admin,authority=authority,deployer=deployer,
                       owners=owners,domain=domain,release=release,manifest=manifest)
        require(manifest['genesis_sha256']==sha((self.dir/'genesis.json').read_bytes()), 'genesis file changed')
        if not self.state:
            require(self.owners()==[deployer]*2,'both owners must be the recorded deployer')
            self.state.update(initial, transactions={})
            write(self.path,self.state)
        require(all(self.state[k]==v for k,v in initial.items()),'saved governance inputs changed')
        if not self.state.get('schedule'):
            self.install()
        pins = self.check_contracts()
        if not self.state.get('rehearsed'):
            self.rehearse()
        if stage:
            return dict(rehearsed=True, executor=self.state['executor'], owners=self.owners())
        self.check_rollup()
        executor = self.state['executor']
        if 'transfer-manager' not in self.state['transactions']:
            require(self.owners()==[deployer]*2, 'owner changed before handoff')
        for name, target in [('manager',self.manager),('admin',self.admin)]:
            step = 'transfer-'+name
            if step not in self.state['transactions']:
                require(self.addr(target,'owner()')==deployer, 'unexpected owner before '+step)
            self.tx(step,target,self.data('transferOwnership(address)',executor),150000,owner=True)
            require(self.addr(target,'owner()')==executor, 'inspect partial ownership transfer')
        write(self.dir/'pins.json',pins)
        self.state['active'] = True
        write(self.path,self.state)
        return self.check()


if __name__ == '__main__':
    artifacts()
    print('Swarm governance artifacts ready')
