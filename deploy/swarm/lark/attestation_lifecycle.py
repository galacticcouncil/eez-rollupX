"""Live quorum upgrade: private signing stays on the operator machine."""
from copy import deepcopy
import hashlib
import json
import re

from attestation import rollout, roster, signer_stack
from lifecycle import PREFIX, private_write, require
from pbs import CAST_SHA256, public_record
from public_rpc import bind as bind_public, rpc as public_rpc, receipt as public_receipt, send_recorded

SIGNERS = PREFIX + '-signers'
L2 = PREFIX + '-l2'


class AttestationLifecycle:
    def enable_quorum(self, tool):
        require(self.rollup.get('phase') in ('ready', 'started'), 'qualify and start the rollup before its quorum upgrade')
        require(hashlib.sha256(tool.read_bytes()).hexdigest() == CAST_SHA256, 'use the pinned Foundry tool')
        self.guard_runtime()
        self.ensure_beacon_peers(self.rollup['l1_sync_repair']['peer_ids'])
        if 'quorum' not in self.rollup:
            private_write(self.state.directory/'state-before-quorum.json', json.dumps(self.data, indent=2) + '\n')
            self.rollup['quorum'] = {'members': {}, 'phase': 'provisioning'}
            self.state.save()
        quorum = self.rollup['quorum']
        for index in (2, 3):
            name = 'quorum-signer-' + str(index)
            mnemonic = self.state.directory/(name + '-mnemonic')
            if not mnemonic.exists():
                require(str(index) not in quorum['members'] and not (self.state.directory/(name + '-env')).exists(),
                        'quorum key files are incomplete; recover instead of regenerating')
                generated = json.loads(self.cast(tool, 'wallet', 'new-mnemonic', '--words', '24', '--json'))
                phrase = generated.get('mnemonic', '')
                require(bool(re.fullmatch(r'(?:[a-z]+ ){23}[a-z]+', phrase)), 'invalid generated quorum mnemonic')
                private_write(mnemonic, phrase)
            self.private_file(mnemonic.name)
            wallet = ['--mnemonic', str(mnemonic), '--mnemonic-derivation-path', "m/44'/60'/0'/0/0"]
            address = self.cast(tool, 'wallet', 'address', *wallet).lower()
            key = self.cast(tool, 'wallet', 'private-key', *wallet).lower()
            require(bool(re.fullmatch(r'0x[0-9a-f]{64}', key)) and int(key, 16) > 0, 'invalid quorum signing key')
            require(str(index) not in quorum['members'] or quorum['members'][str(index)] == address,
                    'quorum signer identity changed')
            quorum['members'][str(index)] = address
            content = 'EEZ_PROOF_SIGNER_KEY=' + key
            path = self.state.directory/(name + '-env')
            if not path.exists(): private_write(path, content + '\n')
            require(self.private_file(path.name) == content, 'quorum role secret changed')
            self.state.save()
            self.secret(path.name)
        cast = lambda *args: self.cast(tool, *args)
        wallet = ['--mnemonic', str(self.state.directory/'rollup-deployer-mnemonic'),
                  '--mnemonic-derivation-path', "m/44'/60'/0'/0/0"]
        # Completed Docker task logs are not a durable transaction receipt store.
        # Reconcile exact signed hashes on-chain before resuming any saved plan.
        confirmations={}
        if 'plan' in quorum:
            signed=[{key:tx[key] for key in ('hash','sender','recipient','nonce','value','data','created_address') if key in tx}
                    for tx in quorum['plan']['transactions'] if 'hash' in tx]
            if self.data.get('access'):
                bind_public(self)
                observed=[public_receipt(self,{**tx,'target':'l1'}) for tx in signed]
                record={'receipts':[value if value else {'hash':tx['hash'],'confirmed':False}
                    for tx,value in zip(signed,observed)]}
                for value in record['receipts']:
                    if 'block_hash' in value:value['confirmed']=True
            else:
                quorum['reconcile_count']=quorum.get('reconcile_count',0)+1;self.state.save()
                record=public_record(self.job_rollup('q-reconcile-'+str(quorum['reconcile_count']),
                    '../common/rollup/quorum-receipts.sh',{'transactions':signed}), 'EEZ_QUORUM_RECEIPTS')
            confirmations={item['hash']:item for item in record['receipts'] if item.get('confirmed')}
            require({item['hash'] for item in record['receipts']}=={tx['hash'] for tx in signed},
                    'quorum receipt reconciliation returned the wrong transactions')
            quorum['confirmed_receipts']=confirmations;self.state.save()

        def context():
            return public_record(self.job_rollup('quorum-context', '../common/rollup/quorum-context.sh',
                {'sender': self.rollup['accounts']['deployer']}, deployment=True), 'EEZ_QUORUM_CONTEXT')

        def submit(transaction):
            if transaction['hash'] in confirmations:return
            print('Confirming quorum owner transaction ' + transaction['step'] + '.', flush=True)
            if self.data.get('access'):proof=send_recorded(self,transaction)
            else:proof = public_record(self.job_rollup('quorum-' + transaction['step'],
                '../common/rollup/transfer.sh', transaction), 'LARK_ROLLUP_TRANSFER')
            require(proof['hash'] == transaction['hash'], 'quorum transaction receipt mismatch')

        def publish(bindings):
            quorum['publish_count']=quorum.get('publish_count',0)+1;self.state.save()
            self.quorum_bindings_job('publish-'+str(quorum['publish_count']), bindings, writable=True)

        def start():
            launcher = self.config('../common/rollup/start.sh')
            base = deepcopy(self.data['stacks'][L2]['compose'])
            for mount in base['services']['eez-proof-signer']['configs']:
                if mount['target'] == '/l2-start.sh':
                    base['configs'][mount['source']] = {'external': True, 'name': launcher}
            spec = signer_stack(base, {i: PREFIX + '-quorum-signer-' + str(i) + '-env' for i in (2, 3)})
            self.initial_stack(SIGNERS, spec)
            self.wait_stack(SIGNERS, {role: 1 for role in spec['services']})
            def wire(spec, role):
                for mount in spec['services'][role]['configs']:
                    if mount['target'] == '/l2-start.sh':
                        spec['configs'][mount['source']] = {'external': True, 'name': launcher}
            def project(item, role, spec):
                if role not in ('eez-node', 'eez-proof-signer'): return
                mounts = [mount for mount in item.get('configs', []) if mount.get('configTarget') == '/l2-start.sh']
                require(len(mounts) == 1, 'unexpected rollup launcher mounts')
                mounts[0].update(id=self.data['resources']['configs'][launcher], configName=launcher)
                if role == 'eez-node':
                    item['variables'] = [{'name': key, 'value': value} for key, value in sorted(spec['services'][role]['environment'].items())]
            # The primary's launcher update can restart it. Complete that update
            # and wait for all endpoints before starting the explicit Composer.
            self.transition(L2, 'quorum_signer_launcher_v2', lambda spec:wire(spec,'eez-proof-signer'), project)
            quorum['ready_count']=quorum.get('ready_count',0)+1;self.state.save()
            self.job_rollup('q-ready-'+str(quorum['ready_count']), '../common/rollup/quorum-ready.sh',read_logs=False)
            def node(spec):
                wire(spec,'eez-node')
                spec['services']['eez-node']['environment']['EEZ_PROVERS'] = roster(quorum['plan']['members'])
            self.transition(L2, 'quorum_node_launcher_v2', node, project)

        def agree():
            quorum['capability_count']=quorum.get('capability_count',0)+1;self.state.save()
            self.job_rollup('q-caps-'+str(quorum['capability_count']),
                '../common/rollup/quorum-capabilities.sh',deployment=True,read_logs=False)
            quorum['capability_agreement']={'members':3,'validation':'locally derived identity and effective limits',
                                            'job':'q-caps-'+str(quorum['capability_count'])}
            self.state.save()

        def verify(bindings):
            quorum['verify_count'] = quorum.get('verify_count', 0) + 1
            self.state.save()
            self.quorum_bindings_job('verify-' + str(quorum['verify_count']), bindings)

        rollout(quorum, self.state.save, [quorum['members'][str(i)] for i in (2, 3)], cast, wallet,
                686868, context, submit, publish, start, agree,
                verify)
        quorum['phase'] = 'active'
        self.state.save()
        self.qualify_quorum(tool)
        return {'threshold': 2, 'members': quorum['plan']['members'], 'phase': 'active',
                'settlement_qualified': True}

    def qualify_quorum(self, tool):
        quorum = self.rollup['quorum']
        def canary(step, excluded=None):
            if quorum.get(step): return
            snapshot=None
            if self.data.get('access') and 'quorum-'+step not in self.rollup['transactions']:
                bind_public(self)
                sender=self.rollup['accounts']['poster']
                block=public_rpc(self,'l2','eth_getBlockByNumber',['latest',False])
                nonce=public_rpc(self,'l2','eth_getTransactionCount',[sender,'pending'])
                require(nonce==public_rpc(self,'l2','eth_getTransactionCount',[sender,'latest']), 'poster has unsettled L2 transactions')
                snapshot={'schema':1,'target':'l2','sender':sender,'nonce':nonce,'base_fee':block['baseFeePerGas'],
                    'balance':public_rpc(self,'l2','eth_getBalance',[sender,'latest']),
                    'counter':public_rpc(self,'l2','eth_call',[{'to':'0x0000000000000000000000000000000000000800','data':'0x6d4ce63c'},'latest']),
                    'l1_start':public_rpc(self,'l1','eth_blockNumber',[])}
            transaction = self.signed_rollup_transaction('quorum-' + step, tool, 'l2',
                '0x0000000000000000000000000000000000000800', 0, '0xd09de08a',snapshot=snapshot)
            if self.data.get('access'):
                proof=send_recorded(self,transaction)
            else:proof = self.transfer_rollup('quorum-' + step, transaction)
            self.job_rollup('quorum-' + step + '-settlement', '../common/rollup/settlement.sh',
                            {**transaction, **proof}, deployment=True,read_logs=False)
            require('l1_start' in transaction, 'quorum canary has no recorded L1 admission block')
            self.job_rollup('quorum-' + step + '-posts', '../common/rollup/quorum-posts.sh',
                            {'l1_start': transaction['l1_start'], 'excluded': excluded}, deployment=True,read_logs=False)
            quorum[step] = True
            self.state.save()
        canary('settlement')
        if not quorum.get('degraded'):
            try:
                self.scale_role(SIGNERS, 'eez-proof-signer-3', 0)
                canary('degraded', quorum['plan']['members'][2]['proof_system'])
            finally:
                self.scale_role(SIGNERS, 'eez-proof-signer-3', 1)

    def quorum_bindings_job(self, step, bindings, writable=False):
        def build():
            spec = self.runtime_job(self.config('../common/rollup/quorum-bindings.sh'))
            job = spec['services']['job']
            job['image'] = self.rollup['images']['deploy']
            data = self.public_config('quorum-' + step, bindings)
            job['configs'].append({'source': 'input', 'target': '/input.json'})
            spec['configs']['input'] = {'external': True, 'name': data}
            job['volumes'].append('deployment:/out' + ('' if writable else ':ro'))
            spec['volumes']['deployment'] = {'external': True, 'name': PREFIX + '-696969-deployment'}
            if not writable: job['environment']['EEZ_QUORUM_CHECK_ONLY'] = '1'
            return spec
        return self.retained_job(self.rollup['jobs'], 'quorum-' + step, PREFIX + '-quorum-' + step, build,read_logs=False)
