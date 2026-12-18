"""Guarded Lark rollup provisioning over the existing namespace/state transport."""
import base64
from copy import deepcopy
import hashlib
import json
import re
import secrets
from pathlib import Path

from lifecycle import PREFIX, L1, L2, SIGNERS, ROOT, digest, private_write, require
from beacon_config import configure as configure_beacon, mesh_addresses, peer_stack
from check_jobs import requirements,readonly_command,DEPENDENCIES
from pbs import PbsLifecycle, RUNTIME_ROLES, RELAY, BUILDER, CAST_SHA256, public_record, quantity, FUNDING
from rollup import ACCOUNTS, prepare
from images import verify as verify_images, verify_node
from public_rpc import bind as bind_public, rpc as public_rpc, send_recorded, snapshot as public_snapshot
from access import ACCESS, prepare as prepare_access, preflight as access_preflight, verify as verify_access
from attestation_lifecycle import AttestationLifecycle
import prover_tls
from attestation import signer_stack

EXPLORERS = PREFIX+'-explorers'
PEERS = PREFIX+'-peers'
ROLLUP_ROLES = {**RUNTIME_ROLES, 'proof-signer':(SIGNERS,'signer-1'),
                'l2-beacon':(L2,'beacon'), 'l2-node':(L2,'composer'),
                'explorer-db':(EXPLORERS,'postgres'),
                **{name:(EXPLORERS,name) for name in (
                    'l1-blockscout','hydrationx-blockscout','l1-web','hydrationx-web','l1-gateway','hydrationx-gateway','verifier')}}


class RollupLifecycle(AttestationLifecycle, PbsLifecycle):
    def export_fork_config(self, output):
        require(self.rollup.get('phase') in ('ready', 'started'), 'start the rollup before exporting its public genesis')
        output = Path(output).expanduser().resolve()
        require(not output.exists(), 'refusing to overwrite an existing fork configuration')
        counter = self.rollup.get('fork_config_exports', 0) + 1
        logs = self.job_rollup('fork-config-' + str(counter), '../common/rollup/fork-config.sh', deployment=True)
        chunks = {}
        for item in logs:
            line = item.get('line', '').strip()
            if not line.startswith('EEZ_FORK_CONFIG '):
                continue
            fields = line.split()
            require(len(fields) == 3 and fields[1].isdigit(), 'malformed public genesis record')
            index = int(fields[1])
            require(index not in chunks and index < 2048, 'duplicate or oversized public genesis export')
            chunks[index] = fields[2]
        require(chunks and sorted(chunks) == list(range(len(chunks))), 'incomplete public genesis export')
        raw = base64.b64decode(''.join(chunks[i] for i in range(len(chunks))), validate=True)
        require(len(raw) <= 4 * 1024 * 1024, 'public genesis export is too large')
        genesis = json.loads(raw)
        require(genesis.get('config', {}).get('chainId') == 696969 and
                'rollupX' in genesis['config'] and 'hydration' in genesis['config'], 'unexpected exported chain profile')
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open('x') as stream:
            stream.write(json.dumps(genesis, indent=2) + '\n')
        self.rollup['fork_config_exports'] = counter
        self.state.save()
        return {'public_genesis': str(output), 'sha256': hashlib.sha256(output.read_bytes()).hexdigest()}

    def upgrade_node(self, image, manifest):
        require(self.rollup.get('phase') in ('ready','started'), 'start and qualify the rollup before a node update')
        self.guard_runtime()
        evidence=verify_node(image,manifest,self.rollup['images'])
        name='node_upgrade_'+digest({'image':image,'fee_cap':FUNDING['fee_cap_wei']})[:12]
        def update(spec):
            node=spec['services']['composer'];node['image']=image
            node['environment'].update(EEZ_L1_POSTBATCH_MAX_FEE_PER_GAS=FUNDING['fee_cap_wei'],
                EEZ_L1_POSTBATCH_MAX_FEE_PER_BLOB_GAS=FUNDING['fee_cap_wei'],
                EEZ_L1_POSTBATCH_MAX_PRIORITY_FEE='1000000000')
        def project(item,role,spec):
            if role=='composer':
                repository,image_digest=image.split('@',1)
                item['repository'].update(name=repository,image=repository,tag='',imageDigest=image_digest)
                item['variables']=[{'name':key,'value':value} for key,value in sorted(spec['services'][role]['environment'].items())]
        # A previous transition to B is no longer proof of B after a rollback
        # to A. guard_runtime reconciles any pending attempt before this comparison.
        current = self.data['stacks'][L2]['compose']
        desired = deepcopy(current)
        update(desired)
        if current != desired:
            attempt = sum(key.startswith('node_upgrade_') for key in self.pbs)
            self.transition(L2, name + '_' + str(attempt), update, project)
        require(self.verify_stack(L2)['compose'] == desired, 'Composer update did not install the requested settings')
        self.rollup['images']['node']=image
        self.rollup.setdefault('node_upgrades',{})[name]={'image':image,'manifest_sha256':digest(manifest),'evidence':evidence}
        self.state.save()
        return {'image':image,'phase':'running','source_revision':manifest['root_commit']}

    def fund_reserves(self, tool):
        require(hashlib.sha256(tool.read_bytes()).hexdigest()==CAST_SHA256, 'select pinned Foundry 1.7.1')
        require(self.data.get('access'), 'reserve replenishment requires established public EEZ fronts')
        self.guard_runtime();bind_public(self)
        plan=digest(FUNDING)[:12]
        records=self.rollup.setdefault('operational_funding',{}).setdefault(plan,{})
        sender=self.data['receipt']['treasury'].lower()
        accounts={'builder':self.pbs['builder_address'].lower(),
                  'poster':self.rollup['accounts']['poster'],'deployer':self.rollup['accounts']['deployer']}
        replicas=self.data['stacks'][BUILDER]['compose']['services']['builder']['deploy']['replicas']
        try:
            # A live builder can bid the incoming coinbase top-up back to the
            # proposer. Canonical fallback must include funding while it is off.
            self.scale_role(BUILDER,'builder',0)
            for role,recipient in accounts.items():
                previous='reserves-'+plan+'-'+role
                if previous in self.rollup['transactions']:
                    send_recorded(self,self.rollup['transactions'][previous])
                step=previous+'-held'
                if step in self.rollup['transactions']:
                    transaction=self.rollup['transactions'][step]
                else:
                    if records.get(role,{}).get('reserve_verified'):continue
                    before=int(public_rpc(self,'l1','eth_getBalance',[recipient,'latest']),16)
                    target=int(FUNDING[role+'_target_wei'])
                    if before>=target:
                        records[role]={'target_wei':str(target),'before_wei':str(before),'reserve_verified':True};self.state.save();continue
                    transaction=self.signed_rollup_transaction(step,tool,'l1',recipient,target-before,
                        snapshot=public_snapshot(self,'l1',sender))
                proof=send_recorded(self,transaction)
                require(int(public_rpc(self,'l1','eth_getBalance',[recipient,'latest']),16)>=int(FUNDING[role+'_target_wei']),
                        'reserve not retained; reconcile funding before restarting the builder')
                records[role]={'target_wei':FUNDING[role+'_target_wei'],'hash':transaction['hash'],
                               'receipt':proof,'reserve_verified':True};self.state.save()
        finally:
            self.scale_role(BUILDER,'builder',replicas)
        return {'years':FUNDING['years'],'balances':{role:public_rpc(self,'l1','eth_getBalance',[address,'latest']) for role,address in accounts.items()}}

    @property
    def rollup(self):
        return self.data['rollup']

    def runtime_roles(self):
        roles = dict(ROLLUP_ROLES) if self.data.get('rollup') else super().runtime_roles()
        if self.data.get('access'):roles = {**roles,'access':(ACCESS,'gateway')}
        if self.data.get('rollup', {}).get('quorum', {}).get('signers_started'):
            roles.update({'proof-signer-'+str(i):(SIGNERS,'signer-'+str(i)) for i in (2,3)})
        if PEERS in self.data['stacks']:roles['beacon-peers']=(PEERS,'beacon-peers')
        return roles

    def ensure_beacon_peers(self, ids):
        mesh_addresses('beacon', ids)  # Reject duplicate/unknown identities before deployment.
        config=self.public_config('beacon-peer-identities', {'peer_ids':ids})
        spec=peer_stack(ROOT/'network.yml', config)
        spec['services']['beacon-peers']['deploy']['placement']['constraints']=['node.id == '+self.data['node_id']]
        self.materialize_configs(spec)
        if PEERS in self.data['stacks'] and digest(spec)!=digest(self.data['stacks'][PEERS]['compose']):
            def update(target):
                target.clear();target.update(deepcopy(spec))
            def project(item, role, target):
                require(role=='beacon-peers', 'unexpected peer-manager role')
                mounts={mount['configTarget']:mount for mount in item.get('configs',[])}
                expected=target['services'][role]['configs']
                require(set(mounts)=={mount['target'] for mount in expected}, 'peer-manager mounts changed')
                for mount in expected:
                    name=target['configs'][mount['source']]['name']
                    mounts[mount['target']].update(id=self.data['resources']['configs'][name],configName=name)
            self.transition(PEERS,'beacon_peers_'+digest(spec)[:12],update,project)
        else:self.initial_stack(PEERS, spec)
        self.wait_stack(PEERS, {'beacon-peers':1})

    def runtime_preflight(self):
        super().runtime_preflight()
        self.collision_check()
        if self.data.get('access'):
            require(access_preflight(self.api,self.data['access']) == self.data['access']['network_id'],
                    'Lark gateway network identity changed')

    def expose(self):
        require(self.data.get('rollup',{}).get('phase') in ('ready','started'), 'start and qualify the rollup before publishing access')
        self.guard_runtime()
        bundle=prepare_access(self.data['node_id'])
        network=access_preflight(self.api,bundle)
        if self.data.get('access'):
            require(self.data['access']['input_sha256']==digest(bundle), 'access configuration changed; reconcile before redeployment')
        else:
            backup=self.state.directory/'state-before-access.json'
            if backup.exists():
                require(digest(json.loads(self.private_file('state-before-access.json')))==digest(self.data),
                        'pre-access backup differs; inspect before recovery')
            else:private_write(backup,json.dumps(self.data,indent=2)+'\n')
            self.data['schema']=4
            self.data['access']={'phase':'installing','hosts':bundle['hosts'],'network_id':network,'input_sha256':digest(bundle)}
            self.state.save()
        for name, content in bundle['configs'].items():
            self.resource('configs', name, {'configName': name, 'data': content})
        if ACCESS not in self.data['stacks']:
            spec=deepcopy(bundle['stack']);spec['services']['gateway']['deploy']['replicas']=0
            self.initial_stack(ACCESS,spec)
        else:self.verify_stack(ACCESS)
        self.scale_role(ACCESS,'gateway',1)
        print('Waiting for public EEZ HTTPS/RPC/explorer readiness.',flush=True)
        self.data['access']['qualification']=verify_access(bundle['hosts'])
        self.data['access']['phase']='ready';self.state.save()
        return self.status()

    def guard_runtime(self):
        for name, operation in list(self.pbs.items()):
            if isinstance(operation,dict) and operation.get('status')=='pending':
                if name.startswith('beacon_peers_'):
                    self.transition(PEERS,name,lambda spec:None)
                elif name in ('quorum_node_launcher_v2',) or name.startswith('node_upgrade_'):
                    self.transition(L2,name,lambda spec:None)
        self.runtime_preflight()

    def diagnose(self):
        if not self.data.get('rollup'):return super().diagnose()
        self.guard_runtime()
        counter=self.rollup.get('diagnostic_count',0)+1
        self.rollup['diagnostic_count']=counter;self.state.save()
        logs=self.job_rollup('peers-'+str(counter),'../common/checks/peers.sh')
        return public_record(logs,'LARK_ROLLUP_PEERS')

    def repair_l1_sync(self):
        require(self.data.get('rollup'), 'install the rollup before repairing its L1 sync')
        operations=((L1,'beacon_udp_repair'),(BUILDER,'builder_beacon_udp_repair'),(L2,'rollup_beacon_udp_repair'),
                    (L1,'beacon_mesh_repair_v2'),(BUILDER,'builder_beacon_mesh_repair_v2'),(L2,'rollup_beacon_mesh_repair_v2'))
        for stack,name in operations:
            if self.pbs.get(name,{}).get('status')=='pending':self.transition(stack,name,lambda spec:None)
        self.guard_runtime()
        if 'l1_sync_repair' not in self.rollup:
            backup=self.state.directory/'state-before-l1-sync-repair.json'
            if backup.exists():
                require(digest(json.loads(self.private_file(backup.name)))==digest(self.data), 'repair backup differs; inspect before recovery')
            else:private_write(backup,json.dumps(self.data,indent=2)+'\n')
            self.rollup['l1_sync_repair']={'phase':'updating'};self.state.save()
        repair=self.rollup['l1_sync_repair']
        if 'peer_ids' not in repair:
            before=self.diagnose()
            ids={role:node['identity']['peer_id'] for role,node in before['nodes'].items()}
            require(set(ids)=={'beacon','builder-beacon','hydrationx-beacon'} and
                    all(re.fullmatch(r'[a-zA-Z0-9]{6,128}',peer) for peer in ids.values()), 'invalid private beacon identities')
            require(self.pbs['bindings']['beacon_peer'].endswith('/'+ids['beacon']), 'canonical peer identity changed')
            repair['peer_ids']=ids;self.state.save()
        repair['phase']='updating';self.state.save()
        ids=repair['peer_ids']
        self.ensure_beacon_peers(ids)
        launcher=self.config('../common/rollup/lighthouse-start.sh')
        def discovery(spec,role):
            configure_beacon(spec,role,launcher,ids)
            command=spec['services'][role]['command']
            command[:]=[arg for arg in command if arg!='--debug-level=debug']
        self.transition(L1,'beacon_mesh_repair_v2',lambda spec:discovery(spec,'beacon'),self.project_beacon_launcher)
        if 'bootstrap_enr' not in repair:
            repair['peer_info_attempt']=repair.get('peer_info_attempt',0)+1;self.state.save()
            peer=public_record(self.run_job('repair-mesh-peer-info-'+str(repair['peer_info_attempt']),'peer-info.sh'),'LARK_BEACON_PEER')
            enr=peer.get('beacon_enr','')
            require(bool(re.fullmatch(r'enr:[a-zA-Z0-9_-]{64,2048}',enr)), 'invalid canonical bootstrap ENR')
            require(ids['beacon']==peer.get('peer_id'), 'canonical peer identity changed')
            repair['bootstrap_enr']=enr;self.state.save()
        enr=repair['bootstrap_enr']
        def builder(spec):
            discovery(spec,'builder-beacon')
            command=spec['services']['builder-beacon']['command']
            command[:]=['--boot-nodes='+enr if arg.startswith('--boot-nodes=') else arg for arg in command]
            command[:]=[arg for arg in command if arg!='--subscribe-all-subnets']
        self.transition(BUILDER,'builder_beacon_mesh_repair_v2',builder,self.project_beacon_launcher)
        config=self.config('../common/rollup/beacon-start.sh')
        def rollup(spec):
            require(spec['services']['beacon']['entrypoint']==['bash','/l2-beacon-start.sh'], 'unexpected dedicated beacon launcher')
            spec['configs']['beacon_start_v1']={'external':True,'name':config}
            spec['services']['beacon'].setdefault('environment',{})['EEZ_BEACON_BOOTSTRAP_ENR']=enr
        def project(item,role,spec):
            if role!='beacon':return
            matches=[value for value in item.get('configs',[]) if value.get('configTarget')=='/l2-beacon-start.sh']
            require(len(matches)==1,'unexpected beacon config mounts')
            matches[0].update(id=self.data['resources']['configs'][config],configName=config)
            item['variables']=[{'name':key,'value':value} for key,value in sorted(spec['services'][role]['environment'].items())]
        self.transition(L2,'rollup_beacon_mesh_repair_v2',rollup,project)
        repair['phase']='checking';self.state.save()
        self.rollup_check()
        after=self.diagnose()
        require(int(after['canonical_l1']['number'],16)-int(after['embedded_l1']['number'],16) in range(4),
                'embedded L1 has not caught up to canonical L1')
        for node in after['nodes'].values():
            require(any(peer['connection_status']['status']=='connected' for peer in node['peers']) and
                    int(node['sync']['sync_distance'])<3 and not node['sync']['el_offline'] and
                    not node['sync'].get('is_syncing',False) and not node['sync'].get('is_optimistic',False), 'private beacon has not reconnected and caught up')
        repair.update(phase='ready',canonical_l1=after['canonical_l1'],embedded_l1=after['embedded_l1'])
        self.state.save()
        return self.status()

    def collision_check(self):
        # Check exact names/IDs; never adopt a task or secret created outside this state.
        auto_networks = set()
        for stack, entry in self.data['stacks'].items():
            definitions = entry['compose'].get('networks', {'default':{}})
            auto_networks.update(definition.get('name', stack+'_'+name) for name, definition in definitions.items()
                                 if not definition.get('external'))
        for kind, field in (('stacks','stackName'), ('services','serviceName'), ('volumes','volumeName'),
                            ('secrets','secretName'), ('configs','configName'), ('networks','networkName')):
            recorded = self.data[kind] if kind in ('stacks','services') else self.data['resources'].get(kind,{})
            for item in self.api.get(kind):
                name = item.get(field,'')
                if not (name == PREFIX or name.startswith((PREFIX+'-',PREFIX+'_'))):continue
                if kind == 'networks' and name in auto_networks:continue
                require(name in recorded, 'unknown EEZ resource exists; refusing rollup resource adoption')
                if kind not in ('stacks',):
                    require(recorded[name] != 'pending' and recorded[name] == item.get('id'),
                            'EEZ resource identity changed or an earlier POST is inconclusive')

    def claim_rollup(self, images, manifest, evidence):
        require(self.data.get('pbs',{}).get('qualified'), 'qualify the existing PBS before adding the rollup')
        self.guard_runtime()
        require(all(service['deploy']['replicas']==1 for stack in (L1,RELAY,BUILDER)
                    for service in self.data['stacks'][stack]['compose']['services'].values()),
                'start the existing L1/PBS before rollup bootstrap')
        self.collision_check()
        credential_names={'deployer-env','node-env','signer-env',
            'explorer-postgres-password','explorer-l1-password','explorer-hydrationx-password',
            'explorer-l1-web-secret','explorer-hydrationx-web-secret'}
        credential_names.update(prover_tls.NAMES)
        for role in ACCOUNTS:
            stem='rollup-'+role.replace('_','-')
            credential_names.update((stem+'.json',stem+'-mnemonic'))
        require(not any((self.state.directory/name).exists() for name in credential_names),
                'rollup credential files exist without ownership state; inspect before adoption')
        backup=self.state.directory/'state-before-rollup.json'
        if backup.exists():
            require(digest(json.loads(self.private_file('state-before-rollup.json')))==digest(self.data),
                    'pre-rollup backup differs; inspect before recovery')
        else:private_write(backup,json.dumps(self.data,indent=2)+'\n')
        self.data['schema'] = 3  # Older L1/PBS-only helpers must reject this extended lifecycle.
        self.data['rollup'] = {'phase':'credentials','images':images,'manifest_sha256':digest(manifest),
                              'image_checks':evidence,'accounts':{},'jobs':{},'transactions':{}}
        self.state.save()

    def credentials_rollup(self, tool):
        for role in sorted(ACCOUNTS):
            stem='rollup-'+role.replace('_','-')
            filename=stem+'.json'
            path=self.state.directory/filename
            mnemonic_name=stem+'-mnemonic'
            mnemonic_path=self.state.directory/mnemonic_name
            if not mnemonic_path.exists():
                require(not path.exists(), 'rollup wallet exists without its mnemonic; recover rather than regenerate')
                generated=json.loads(self.cast(tool,'wallet','new-mnemonic','--words','24','--json'))
                mnemonic=generated.get('mnemonic') if isinstance(generated,dict) else None
                require(isinstance(mnemonic,str) and bool(re.fullmatch(r'(?:[a-z]+ ){23}[a-z]+',mnemonic)),
                        'invalid generated rollup mnemonic')
                private_write(mnemonic_path,mnemonic)
            require(bool(re.fullmatch(r'(?:[a-z]+ ){23}[a-z]+',self.private_file(mnemonic_name))), 'invalid private mnemonic file')
            wallet_args=['--mnemonic',str(mnemonic_path),'--mnemonic-derivation-path',"m/44'/60'/0'/0/0"]
            address=self.cast(tool,'wallet','address',*wallet_args).lower()
            private=self.cast(tool,'wallet','private-key',*wallet_args).lower()
            require(bool(re.fullmatch(r'0x[0-9a-f]{40}',address)) and
                    bool(re.fullmatch(r'0x[0-9a-f]{64}',private)) and int(private,16)>0, 'invalid derived private wallet')
            if not path.exists():private_write(path,json.dumps({'address':address,'private_key':private}))
            wallet=json.loads(self.private_file(filename))
            require(wallet.get('address')==address and wallet.get('private_key')==private,
                    'private rollup wallet does not match its mnemonic')
            require(role not in self.rollup['accounts'] or self.rollup['accounts'][role] == address,
                    'private rollup wallet changed; refusing credential replacement')
            self.rollup['accounts'][role]=address
            self.state.save()
        def key(role):
            return json.loads(self.private_file('rollup-'+role.replace('_','-')+'.json'))['private_key']
        files={'deployer-env':'EEZ_DEPLOY_KEY='+key('deployer')+'\nEEZ_L1_POSTER_KEY='+key('poster')+'\nEEZ_PROOF_SIGNER_KEY='+key('attester')+'\n',
               'node-env':'EEZ_L1_POSTER_KEY='+key('poster')+'\n',
               'signer-env':'EEZ_PROOF_SIGNER_KEY='+key('attester')+'\n'}
        for name, content in files.items():
            path=self.state.directory/name
            if not path.exists():private_write(path,content)
            require(self.private_file(name)==content.strip(), 'private role file changed; reconcile before deployment')
        for name in ('explorer-postgres-password','explorer-l1-password','explorer-hydrationx-password',
                     'explorer-l1-web-secret','explorer-hydrationx-web-secret'):
            path=self.state.directory/name
            if not path.exists():private_write(path,secrets.token_hex(64 if name.endswith('web-secret') else 32))
            require(bool(re.fullmatch(r'[0-9a-f]{128}' if name.endswith('web-secret') else r'[0-9a-f]{64}',self.private_file(name))),
                    'invalid explorer credential file')
        if 'tls_hashes' not in self.rollup:
            require('bundle' not in self.rollup, 'existing deployment needs coordinated prover TLS migration')
            for name, content in prover_tls.issue().items():
                private_write(self.state.directory/name, content)
            self.rollup['tls_hashes'] = {name: digest(self.private_file(name)) for name in prover_tls.NAMES}
            self.state.save()
        require(self.rollup['tls_hashes'] == {name: digest(self.private_file(name)) for name in prover_tls.NAMES},
                'prover TLS bundle changed')
        values={'schema':1,'node_id':self.data['node_id'],'receipt':self.data['receipt'],
                'images':self.rollup['images'],'accounts':self.rollup['accounts'],
                'l2_prefunds':{address:str(10**24) for address in self.rollup['accounts'].values()}}
        bundle=prepare(values)
        commands=self.data['stacks'][BUILDER]['compose']['services']['builder-beacon']['command']
        bootstrap=[command.split('=',1)[1] for command in commands if command.startswith('--boot-nodes=enr:')]
        require(len(bootstrap)==1,'qualified PBS must supply the canonical beacon ENR')
        bundle['stacks'][L2]['services']['beacon']['environment']['EEZ_BEACON_BOOTSTRAP_ENR']=bootstrap[0]
        if 'bundle' in self.rollup:
            require(digest(self.rollup['bundle']) == digest(bundle), 'rollup source/configuration changed; use the matching checkout')
        else:
            self.rollup['bundle']=bundle
            self.state.save()
        return bundle

    def job_rollup(self, step, filename, value=None, *, deployment=False, explorers=False, read_logs=True):
        def build():
            config=self.config(filename)
            spec=self.runtime_job(config)
            job=spec['services']['job']
            job['image']=self.rollup['images']['deploy']
            data=self.public_config(step,value or {}, L2)
            job['configs'].append({'source':'input','target':'/input.json'})
            spec['configs']['input']={'external':True,'name':data}
            for role,(path,target) in DEPENDENCIES.get(Path(filename).name,{}).items():
                config=self.config(str(path))
                job['configs'].append({'source':role,'target':target})
                spec['configs'][role]={'external':True,'name':config}
            if Path(filename).name == 'quorum-capabilities.sh':
                spec.setdefault('secrets', {})['tls_probe'] = {'external': True, 'name': L2+'-tls-probe'}
                job.setdefault('secrets', []).append({'source': 'tls_probe', 'target': 'prover-tls'})
            scripts=(Path(filename).name,) if filename.startswith('../common/checks/') else ()
            needs=requirements(scripts)
            if scripts:
                readonly_command(scripts)  # Reject signed/unknown payloads before adding retries.
                job['entrypoint']=['timeout','1800','bash','-c','until bash /job.sh; do sleep 12; done']
            if deployment or needs['deployment']:
                job['volumes'].append('deployment:/out:ro')
                spec['volumes']['deployment']={'external':True,'name':L2+'-696969-deployment'}
            if explorers or needs['explorers']:
                job['networks'].append('explorers')
                spec['networks']['explorers']={'external':True,'name':EXPLORERS+'_explorers'}
            return spec
        return self.retained_job(self.rollup['jobs'],step,L2+'-'+step,build,read_logs=read_logs)

    def signed_rollup_transaction(self, step, tool, target, recipient, amount, data='0x', *, snapshot=None):
        if step in self.rollup['transactions']:
            previous=self.rollup['transactions'][step]
            require(all(previous[key]==value for key,value in {'target':target,'recipient':recipient,'value':hex(amount),'data':data}.items()),
                    'recorded transaction inputs changed; refusing replacement')
            return previous
        require((target in ('l1','l2') and data=='0x') or (target=='l2' and data=='0xd09de08a'), 'unsupported bootstrap transaction')
        sender=self.data['receipt']['treasury'].lower() if target=='l1' else self.rollup['accounts']['poster']
        if snapshot is None:
            snapshot=public_record(self.job_rollup(step+'-snapshot','../common/rollup/snapshot.sh',
                {'sender':sender,'target':target},deployment=target=='l2'),'LARK_ROLLUP_SNAPSHOT')
        require(snapshot.get('sender') == sender and snapshot.get('target') == target, 'wrong transaction snapshot')
        nonce,balance,fee=(quantity(snapshot.get(key)) for key in ('nonce','balance','base_fee'))
        gas=21000 if data=='0x' else 100000
        price=2*fee+2_000_000_000
        require(nonce < 2**64 and balance >= amount+gas*price, 'rollup transaction nonce/balance is invalid')
        before=quantity(snapshot.get('counter')) if data!='0x' else 0
        require(before<1000000,'counter is outside the initial canary range')
        if target=='l1':wallet=['--mnemonic',str(self.state.directory/'validator-mnemonic'),
                               '--mnemonic-derivation-path',"m/44'/60'/0'/0/0"]
        else:
            wallet=['--mnemonic',str(self.state.directory/'rollup-poster-mnemonic'),
                    '--mnemonic-derivation-path',"m/44'/60'/0'/0/0"]
        require(self.cast(tool,'wallet','address',*wallet).lower()==sender, 'rollup funding signer does not match genesis')
        raw=self.cast(tool,'mktx','--legacy','--chain','686868' if target=='l1' else '696969',
                      '--nonce',str(nonce),'--gas-limit',str(gas),'--gas-price',str(price),'--value',str(amount),
                      '--rpc-url','http://127.0.0.1:1','--rpc-timeout','1',*wallet,recipient,*(['increment()'] if data=='0xd09de08a' else []))
        require(bool(re.fullmatch(r'0x[0-9a-f]+',raw)) and len(raw)>130, 'invalid signed rollup transaction')
        tx_hash=self.cast(tool,'keccak',raw)
        require(bool(re.fullmatch(r'0x[0-9a-f]{64}',tx_hash)), 'invalid signed transaction hash')
        result={'sender':sender,'recipient':recipient,'target':target,'nonce':hex(nonce),'value':hex(amount),
                'data':data,'raw':raw,'hash':tx_hash}
        if data!='0x':
            result['expected_counter_after']=str(before+1)
            if 'l1_start' in snapshot:result['l1_start']=snapshot['l1_start']
        self.rollup['transactions'][step]=result;self.state.save()
        return result

    def transfer_rollup(self, step, transaction):
        proof=public_record(self.job_rollup(step,'../common/rollup/transfer.sh',transaction),'LARK_ROLLUP_TRANSFER')
        require(proof.get('hash')==transaction['hash'] and proof.get('target')==transaction['target'], 'wrong rollup transaction receipt')
        self.rollup.setdefault('receipts',{})[step]=proof;self.state.save()
        return proof

    def fund_test_wallets(self, tool):
        require(self.data.get('rollup',{}).get('phase') in ('ready','started'), 'start and qualify Lark before test-wallet funding')
        require(hashlib.sha256(tool.read_bytes()).hexdigest()==CAST_SHA256,'use the pinned Foundry tool')
        self.guard_runtime()
        fixture=json.loads((ROOT.parent/'common/fixtures/ethereum-wallets.json').read_text())
        addresses=[account['address'] for account in fixture['accounts']]
        require(len(addresses)==3 and len(set(addresses))==3, 'expected three distinct public test accounts')
        require(not set(addresses)&({self.data['receipt']['treasury'].lower()}|set(self.rollup['accounts'].values())),
                'public test wallets must be separate from operational roles')
        for account in fixture['accounts']:
            derived=self.cast(tool,'wallet','address','--mnemonic',fixture['mnemonic'],
                              '--mnemonic-derivation-path',fixture['derivation_path']+str(account['index'])).lower()
            require(derived==account['address'],'public test account derivation mismatch')
        amount=10000*10**18
        plan={'fixture_sha256':digest(fixture),'addresses':addresses,'amount_wei':str(amount)}
        if 'test_wallets' in self.rollup:
            require(self.rollup['test_wallets']==plan,'test-wallet funding inputs changed; reconcile before additional funding')
        else:self.rollup['test_wallets']=plan;self.state.save()
        receipts={}
        for target in ('l1','l2'):
            for index,address in enumerate(addresses):
                step=f'test-{target}-{index}'
                transaction=self.signed_rollup_transaction(step,tool,target,address,amount)
                print(f'Confirming shared dev wallet {index} funding on {target}.',flush=True)
                receipts[step]=self.transfer_rollup(step,transaction)
        return {'test_wallets':fixture['accounts'],'amount_per_chain_wei':str(amount),'receipts':receipts}

    def bootstrap_rollup(self, images, manifest, tool):
        require(self.data.get('pbs',{}).get('qualified'), 'qualify PBS first')
        if self.data.get('rollup'):
            require(self.rollup['images']==images and self.rollup['manifest_sha256']==digest(manifest),
                    'rollup inputs changed; no automatic redeployment or key rotation')
            if self.rollup.get('phase') in ('ready','started','stopped'):
                self.guard_runtime();self.collision_check()
                if self.rollup.get('phase') != 'stopped':self.enable_quorum(tool)
                return self.status()
            if self.rollup.get('phase')=='peering':
                self.repair_l1_sync()
                self.rollup['phase']='ready';self.state.save()
                self.enable_quorum(tool)
                return self.status()
        require(hashlib.sha256(tool.read_bytes()).hexdigest()==CAST_SHA256,'use the pinned Foundry tool')
        evidence=verify_images(images,manifest)  # Before private file creation or remote mutation.
        if not self.data.get('rollup'):self.claim_rollup(images,manifest,evidence)
        self.guard_runtime();self.collision_check()
        bundle=self.credentials_rollup(tool)
        for name, definition in bundle['configs'].items():
            self.resource('configs',name,{'configName':name,'data':definition['data']})
        for name in bundle['required_volumes']:
            self.resource('volumes',name,{'volumeName':name,'driver':'local','options':[]})
        for name in bundle['required_secrets']:
            if name==PREFIX+'-engine-jwt':continue
            prefix = L2 if name.startswith(L2+'-') else PREFIX
            require(name.startswith(prefix+'-'),'foreign rollup secret')
            self.secret(name[len(prefix)+1:], prefix)
        for role in ('deployer','poster'):
            amount=int(FUNDING[role+'_target_wei'])
            step='fund-'+role
            transaction=self.signed_rollup_transaction(step,tool,'l1',self.rollup['accounts'][role],amount)
            self.transfer_rollup(step,transaction)
        self.rollup['phase']='deploying';self.state.save()
        deployment=L2+'-deploy'
        self.submit(deployment,bundle['stacks'][deployment])
        identity=self.wait_job(deployment)
        logs=self.api.get('services/'+identity+'/logs?since=1970-01-01T00:00:00Z')
        require(any(item.get('line','').strip()=='LARK_ROLLUP_DEPLOYED l1=686868 l2=696969' for item in logs),
                'deployment has no expected completion marker')
        self.rollup['phase']='runtime';self.state.save()
        self.quorum_credentials(tool)
        for stack in (SIGNERS,L2,EXPLORERS):
            if stack not in self.data['stacks']:
                spec=deepcopy(bundle['stacks'][stack])
                if stack == SIGNERS:
                    spec = signer_stack(spec, {i: L2 + f'-quorum-signer-{i}-env' for i in (2, 3)})
                for service in spec['services'].values():service['deploy']['replicas']=0
                self.initial_stack(stack,spec)
            else:self.verify_stack(stack)
        # Existing L1/PBS roles are already running; only new owned roles change.
        from pbs import SwarmpitRuntime
        from runtime_lifecycle import change
        change(SwarmpitRuntime(self),1)
        self.rollup['phase']='canary';self.state.save()
        transaction=self.signed_rollup_transaction('counter',tool,'l2','0x0000000000000000000000000000000000000800',0,'0xd09de08a')
        proof=self.transfer_rollup('counter',transaction)
        self.job_rollup('settlement','../common/rollup/settlement.sh',{**transaction,**proof},deployment=True)
        self.rollup['phase']='peering';self.state.save()
        self.repair_l1_sync()  # Bind the complete private peer layout before qualifying a fresh network.
        self.rollup['phase']='ready';self.state.save()
        self.enable_quorum(tool)
        return self.status()

    def rollup_check(self):
        require(L2 in self.data['stacks'] and EXPLORERS in self.data['stacks'], 'resume rollup bootstrap before checking it')
        self.guard_runtime()
        self.pbs_check()
        counter=self.rollup.get('check_count',0)+1
        self.rollup['check_count']=counter;self.state.save()
        self.job_rollup('l2-check-'+str(counter),'../common/checks/l2.sh',deployment=True)
        self.job_rollup('explorers-check-'+str(counter),'../common/checks/explorers.sh',explorers=True)
        if self.data.get('access'):
            self.data['access']['qualification']=verify_access(self.data['access']['hosts']);self.state.save()
        return {'phase':'ready','l1_chain_id':686868,'l2_chain_id':696969}

    def all_scale(self, replicas):
        if self.data.get('access'):
            require(self.data['access'].get('phase') in ('ready','started','stopped'), 'resume expose before lifecycle changes')
        if self.data.get('rollup'):
            require(self.rollup.get('phase') in ('ready','started','stopped'), 'resume rollup bootstrap before lifecycle changes')
        result=super().all_scale(replicas)
        if self.data.get('rollup'):
            self.rollup['phase']='started' if replicas else 'stopped';self.state.save()
        if self.data.get('access'):
            self.data['access']['phase']='started' if replicas else 'stopped';self.state.save()
        return self.status() if self.data.get('rollup') else result

    def status(self):
        result=super().status()
        if self.data.get('rollup'):
            result['rollup']={key:self.rollup.get(key) for key in ('phase','accounts','images')}
            for stack in (L2,SIGNERS,PEERS,EXPLORERS):
                if stack in self.data['stacks']:
                    result['services'] += [{'name':s['serviceName'],'state':s.get('state'),
                                           'replicas':s.get('replicas'),'status':s.get('status',{}).get('tasks')}
                                          for s in self.api.get('stacks/'+stack+'/services')]
        if self.data.get('access'):
            result['access']={key:self.data['access'][key] for key in ('phase','hosts')}
            if ACCESS in self.data['stacks']:
                result['services'] += [{'name':s['serviceName'],'state':s.get('state'),'replicas':s.get('replicas'),
                                       'status':s.get('status',{}).get('tasks')} for s in self.api.get('stacks/'+ACCESS+'/services')]
        return result
